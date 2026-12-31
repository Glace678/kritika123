#!/usr/bin/env python3
# 【模块职责】统一发布门禁：审计跨 OS 启动器哈希/路径/权限/换行契约与 L199 物理回放确定性。
# 【上游入口与下游输出】接收仓库路径与可选严格开关，输出分层 JSON 诊断报告并以退出码阻断违规。
# 【线程模型与不变量】只读扫描仓库与索引，纯内存执行 600 帧 10 次跨核回放，绝不修改工作区文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】改动后运行 test_l199_physics_replay_determinism_gate.py 与 readability 核查。

from __future__ import annotations

import argparse
import ast
import binascii
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import stat
import struct
import subprocess

GOLDEN_REPLAY_600_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
DUL1_MAGIC = 0x314C5544
DLR1_MAGIC = 0x31524C44
DUL1_HEADER = struct.Struct("<4sQ9I")
DUL1_ACTOR = struct.Struct("<Q6d18I")
DUL1_FRAME_BYTES = DUL1_HEADER.size + 2 * DUL1_ACTOR.size
DLR1_HEADER = struct.Struct("<4s7I")
DLR1_RECORD = struct.Struct("<IIIQ")
OWNERS = (2**56 + 631, 2**55 + 932)
DT, MAX_HP, MAX_LOSS, COMBO_LIFETIME, MAX_REWIND, WINDOW = 1.0 / 60.0, 10000, 3500, 45, 9, 32
(HP, MP, ACTION, DASH, GUARD, ARMOR, STOP, COOLDOWN, DASH_WAIT,
 COMBO, LOSS, LIFE, GAUGE, BURST_WAIT, USES, EVENT, LAG, WORD) = range(18)
(C_CONTACTS, C_FRICTION, C_CASTS, C_SCORES, C_EVADES,
 C_STOPS, C_ESCAPES, C_CAPS, C_WALLS) = range(9)
FAST_MATH_RE = re.compile(
    r"(?:^|[\s\"'=])(-ffast-math|-Ofast|-funsafe-math-optimizations"
    r"|-fassociative-math|-freciprocal-math|/fp:fast)(?=$|[\s\"'])"
)
UNORDERED_HASH_RE = re.compile(r"\b(?:std::unordered_(?:set|map)|HashSet|HashMap)\b")
COMMENT_RE = re.compile(r"//.*$")


@dataclass
class Actor:
    uid: int = 0
    x: float = 0.0
    z: float = 0.0
    y: float = 0.0
    vx: float = 0.0
    vz: float = 0.0
    vy: float = 0.0
    state: list[int] = field(default_factory=lambda: [MAX_HP, 100] + [0] * 16)

    def copy(self) -> Actor:
        return Actor(self.uid, self.x, self.z, self.y, self.vx, self.vz, self.vy, self.state.copy())

    def held(self) -> bool:
        return (self.state[EVENT] & 1) != 0

    def protected_now(self) -> bool:
        return self.state[DASH] != 0 or self.state[GUARD] != 0

    def button(self, mask: int) -> bool:
        return ((self.state[WORD] >> 4) & mask) != 0

    def receive(self, word: int, tick: int) -> None:
        self.state[WORD], self.state[EVENT] = word, 0
        lag = (((word >> 8) & 2047) + 2 * (word >> 19)) * 60 // 2000
        self.state[LAG] = min(tick, min(MAX_REWIND, lag))


@dataclass
class Frame:
    tick: int = 0
    counts: list[int] = field(default_factory=lambda: [0] * 9)
    left: Actor = field(default_factory=Actor)
    right: Actor = field(default_factory=Actor)

    def copy(self) -> Frame:
        return Frame(self.tick, self.counts.copy(), self.left.copy(), self.right.copy())

    def pack_dul1(self) -> bytes:
        hdr = DUL1_HEADER.pack(b"DUL1", self.tick, *self.counts)
        a = DUL1_ACTOR.pack(self.left.uid, self.left.x, self.left.z, self.left.y,
                            self.left.vx, self.left.vz, self.left.vy, *self.left.state)
        b = DUL1_ACTOR.pack(self.right.uid, self.right.x, self.right.z, self.right.y,
                            self.right.vx, self.right.vz, self.right.vy, *self.right.state)
        return hdr + a + b


def _controls(x: int, z: int, buttons: int, rtt_ms: int, interp_ms: int) -> int:
    px = 2 if x == -1 else x
    pz = 2 if z == -1 else z
    return px | (pz << 2) | (buttons << 4) | (rtt_ms << 8) | (interp_ms << 19)


def build_longer_trace() -> list[tuple[int, int]]:
    rng = random.Random(632615)
    frames: list[tuple[int, int]] = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else rng.randint(-1, 1)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = {74: 8, 94: 2, 116: 4}.get(tick, 0)
        z = rng.randint(-1, 1) if tick % 4 == 0 else 0
        a, b = _controls(direction, z, left, 220, 50), _controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = _controls(-1, 1, int(tick % 31 == 0), 2000, 100)
            b = _controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        elif tick > 350:
            a = _controls(1, -1, int(tick % 59 == 0), 80, 15)
            b = _controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    for tick in range(1001, 1281):
        frames.append((_controls(1, -1, int(tick % 59 == 0), 80, 15),
                       _controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)))
    return frames


def _contact_sweep(normal: float, slip: float, relaxation: float, mu: float) -> tuple[float, float]:
    tn = -relaxation * (normal + mu * math.sqrt(slip * slip))
    ta = -relaxation * slip
    tangent = math.sqrt(ta * ta)
    if tangent <= mu * tn:
        return tn, ta
    if mu * tangent <= -tn:
        return 0.0, 0.0
    comp = (tn + mu * tangent) / (1.0 + mu * mu)
    return comp, (mu * comp / tangent) * ta


def _velocity(actor: Actor, ulp_offset: int) -> None:
    s = actor.state
    raw_x, raw_z = s[WORD] & 3, (s[WORD] >> 2) & 3
    ax = -1 if raw_x == 2 else raw_x
    az = -1 if raw_z == 2 else raw_z
    scale = 0.7071067811865476 if (ax != 0 and az != 0) else 1.0
    speed = 9.0 if s[DASH] > 0 else 0.45
    retain = 0.0 if s[DASH] > 0 else 0.93
    actor.vx = retain * actor.vx + ax * scale * speed
    actor.vz = retain * actor.vz + az * scale * speed
    if ulp_offset:
        actor.vx += math.ulp(max(1.0, abs(actor.vx))) * ulp_offset
    actor.vy -= 9.80665 * DT
    actor.y += actor.vy * DT
    if actor.y < 0.0:
        actor.y, actor.vy = 0.0, 0.0


def _bound(actor: Actor, counts: list[int]) -> bool:
    clamped = False
    if abs(actor.x) > 12.0:
        actor.x = 12.0 if actor.x > 0.0 else -12.0
        actor.vx, counts[C_WALLS], clamped = 0.0, counts[C_WALLS] + 1, True
    if abs(actor.z) > 12.0:
        actor.z = 12.0 if actor.z > 0.0 else -12.0
        actor.vz, counts[C_WALLS], clamped = 0.0, counts[C_WALLS] + 1, True
    return clamped


def _zero_normal_x(a: Actor, b: Actor) -> float:
    if a.held():
        return -1.0 if b.x + 0.76 > 12.0 else 1.0
    if b.held():
        return -1.0 if a.x - 0.76 < -12.0 else 1.0
    return -1.0 if a.x + 0.76 > 12.0 else 1.0


def _apply_contact(frame: Frame) -> None:
    a, b = frame.left, frame.right
    if (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
        return
    dx, dz = b.x - a.x, b.z - a.z
    sq = dx * dx + dz * dz
    if sq >= 0.76 * 0.76:
        return
    dist = math.sqrt(sq)
    nx = dx / dist if dist > 0.0 else _zero_normal_x(a, b)
    nz = dz / dist if dist > 0.0 else 0.0
    mass = 1.0 if (a.held() or b.held()) else 0.5
    push = (0.76 - dist) * mass
    frame.counts[C_CONTACTS] += 1
    if not a.held():
        a.x, a.z = a.x - nx * push, a.z - nz * push
    if not b.held():
        b.x, b.z = b.x + nx * push, b.z + nz * push
    _apply_impulse(frame, nx, nz, mass)


def _apply_impulse(frame: Frame, nx: float, nz: float, mass: float) -> None:
    a, b = frame.left, frame.right
    rx = 0.0 if b.held() else b.vx
    lx = 0.0 if a.held() else a.vx
    rz = 0.0 if b.held() else b.vz
    lz = 0.0 if a.held() else a.vz
    dx, dz = rx - lx, rz - lz
    dn, da = _contact_sweep(dx * nx + dz * nz, dz * nx - dx * nz, mass, 0.42)
    if dn == 0.0 and da == 0.0:
        return
    px, pz = dn * nx - da * nz, dn * nz + da * nx
    if not a.held():
        a.vx, a.vz = a.vx - px, a.vz - pz
    if not b.held():
        b.vx, b.vz = b.vx + px, b.vz + pz
    if da != 0.0:
        frame.counts[C_FRICTION] += 1


def _resolve_residual(frame: Frame, ca: bool, cb: bool) -> None:
    a, b = frame.left, frame.right
    if (not ca and not cb) or (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
        return
    dx, dz = b.x - a.x, b.z - a.z
    sq = dx * dx + dz * dz
    if sq >= 0.76 * 0.76:
        return
    dist = math.sqrt(sq)
    nx = dx / dist if dist > 0.0 else _zero_normal_x(a, b)
    nz = dz / dist if dist > 0.0 else 0.0
    mover, anchor, ux, uz = (b, a, nx, nz) if (a.held() or (ca and not cb and not b.held())) else (a, b, -nx, -nz)
    if abs(anchor.x + ux * 0.76) > 12.0:
        ux = -ux
    if abs(anchor.z + uz * 0.76) > 12.0:
        uz = -uz
    mover.x, mover.z = anchor.x + ux * 0.76, anchor.z + uz * 0.76


def _overlap(start: Frame, end: Frame) -> bool:
    h, dh = start.right.y - start.left.y, (end.right.y - end.left.y) - (start.right.y - start.left.y)
    lo, hi = 0.0, 1.0
    if dh != 0.0:
        enter, leave = (-1.4 - h) / dh, (1.4 - h) / dh
        lo, hi = max(lo, min(enter, leave)), min(hi, max(enter, leave))
        if lo > hi:
            return False
    elif abs(h) > 1.4:
        return False
    x, z = start.right.x - start.left.x, start.right.z - start.left.z
    dx, dz = (end.right.x - end.left.x) - x, (end.right.z - end.left.z) - z
    speed = dx * dx + dz * dz
    at = min(hi, max(lo, -(x * dx + z * dz) / speed if speed > 0.0 else lo))
    x, z = x + at * dx, z + at * dz
    return (x * x + z * z) <= 1.8 * 1.8


def _prepare(actor: Actor, counts: list[int]) -> None:
    s = actor.state
    if s[STOP] > 0:
        s[EVENT], s[STOP], counts[C_STOPS] = s[EVENT] | 1, s[STOP] - 1, counts[C_STOPS] + 1
        return
    s[ACTION], s[ARMOR], s[MP] = s[ACTION] + 1, 0, min(100, s[MP] + 1)
    for key in (DASH, GUARD, COOLDOWN, DASH_WAIT, BURST_WAIT):
        s[key] = max(0, s[key] - 1)
    if s[LIFE] > 0:
        s[LIFE] -= 1
        if s[LIFE] == 0:
            s[COMBO], s[LOSS] = 0, 0
    if s[DASH_WAIT] == 0 and actor.button(6):
        if actor.button(2):
            s[DASH] = 5
        else:
            s[GUARD] = 3
        s[DASH_WAIT] = 24
    if not actor.protected_now() and actor.button(1) and s[COOLDOWN] == 0 and s[MP] >= 10:
        s[EVENT], s[COOLDOWN], s[ARMOR], s[MP] = s[EVENT] | 2, 8, 1, s[MP] - 10
        counts[C_CASTS] += 1


def _score(source: Actor, target: Actor, counts: list[int]) -> None:
    d = target.state
    lost = min(d[HP], min(600, MAX_LOSS - d[LOSS]))
    if lost < 600 and d[HP] >= 600:
        d[EVENT], counts[C_CAPS] = d[EVENT] | 32, counts[C_CAPS] + 1
    if lost <= 0:
        return
    source.state[EVENT], source.state[STOP] = source.state[EVENT] | 8, max(3, source.state[STOP])
    d[STOP], d[HP], d[LOSS], d[COMBO], d[LIFE] = max(5, d[STOP]), d[HP] - lost, d[LOSS] + lost, d[COMBO] + 1, COMBO_LIFETIME
    d[GAUGE] = min(28, d[GAUGE] + (lost * 100) // MAX_HP + int(target.y > 0.0))
    if d[ARMOR] == 0 and not target.held():
        target.vy = 2.4
    counts[C_SCORES] += 1


def _escape(frame: Frame) -> bool:
    def wants(act: Actor) -> bool:
        s = act.state
        return act.button(8) and s[GAUGE] >= 28 and s[USES] < 2 and s[BURST_WAIT] == 0 and (s[LOSS] > 2800 or s[COMBO] > 10)

    left_req, right_req = wants(frame.left), wants(frame.right)
    if not left_req and not right_req:
        return False
    for act, used, pos_x in ((frame.left, left_req, -2.0), (frame.right, right_req, 2.0)):
        act.x, act.y, act.z, act.vx, act.vy, act.vz = pos_x, 0.0, 0.0, 0.0, 0.0, 0.0
        for key in (STOP, COMBO, LIFE, LOSS, DASH, GUARD, ARMOR):
            act.state[key] = 0
        if used:
            act.state[GAUGE], act.state[BURST_WAIT], act.state[EVENT] = 0, 2700, 16
            act.state[USES] += 1
            frame.counts[C_ESCAPES] += 1
    return True


def _eligible(ring: list[Frame], current: int, nxt: Frame, is_left: bool) -> bool:
    src, tgt = (nxt.left, nxt.right) if is_left else (nxt.right, nxt.left)
    if (src.state[EVENT] & 2) == 0:
        return False
    start, matched, protected = current - src.state[LAG], False, False
    for at in range(current, start - 1, -1):
        now = ring[at & (WINDOW - 1)]
        if (now.left.state[EVENT] | now.right.state[EVENT]) & 16:
            break
        opp = now.right if is_left else now.left
        protected |= opp.protected_now()
        prior = ring[(at - 1) & (WINDOW - 1)] if at > start else now
        matched |= _overlap(prior, now)
    if matched and protected:
        tgt.state[EVENT], nxt.counts[C_EVADES] = tgt.state[EVENT] | 4, nxt.counts[C_EVADES] + 1
    return matched and not protected


def _step_frame(ring: list[Frame], current: int, nxt: Frame, ulp_offset: int) -> None:
    if nxt.left.state[HP] == 0 or nxt.right.state[HP] == 0 or _escape(nxt):
        return
    _prepare(nxt.left, nxt.counts)
    _prepare(nxt.right, nxt.counts)
    for act in (nxt.left, nxt.right):
        if not act.held():
            _velocity(act, ulp_offset)
            act.x, act.z = act.x + act.vx * DT, act.z + act.vz * DT
    _bound(nxt.left, nxt.counts)
    _bound(nxt.right, nxt.counts)
    _apply_contact(nxt)
    ca, cb = _bound(nxt.left, nxt.counts), _bound(nxt.right, nxt.counts)
    if ca or cb:
        _resolve_residual(nxt, ca, cb)
        _bound(nxt.left, nxt.counts)
        _bound(nxt.right, nxt.counts)
    first, second = _eligible(ring, current, nxt, True), _eligible(ring, current, nxt, False)
    if first:
        _score(nxt.left, nxt.right, nxt.counts)
    if second:
        _score(nxt.right, nxt.left, nxt.counts)


def simulate_recent_600(frames: list[tuple[int, int]], ulp_offset: int = 0) -> tuple[bytes, bytes]:
    ring = [Frame() for _ in range(WINDOW)]
    ring[0].left.uid, ring[0].right.uid = OWNERS
    ring[0].left.x, ring[0].right.x = -0.65, 0.65
    current, history_raw = 0, []
    for a_word, b_word in frames:
        nxt = ring[current & (WINDOW - 1)].copy()
        nxt.tick += 1
        nxt.left.receive(a_word, nxt.tick)
        nxt.right.receive(b_word, nxt.tick)
        current += 1
        ring[current & (WINDOW - 1)] = nxt
        _step_frame(ring, current, nxt, ulp_offset)
        if nxt.tick > len(frames) - 600:
            history_raw.append(nxt.pack_dul1())
    dlr1 = pack_dlr1_clip(len(frames), 600, history_raw[:10], frames[-600:])
    return b"".join(history_raw), dlr1


def pack_dlr1_clip(last: int, count: int, checkpoints: list[bytes], inputs: list[tuple[int, int]]) -> bytes:
    history = len(checkpoints)
    base = last - count - history + 1
    body = b"".join(checkpoints) + b"".join(DLR1_RECORD.pack(0, a, b, 1) for a, b in inputs)
    prefix = struct.pack("<4s6I", b"DLR1", DLR1_HEADER.size + len(body), last, count, base, history, 0)
    return prefix + struct.pack("<I", binascii.crc32(prefix + body) & 0xFFFFFFFF) + body


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_pinned_files(tree: ast.Module) -> list[tuple[str, str, int]]:
    pinned: list[tuple[str, str, int]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "FILES" for t in node.targets):
            continue
        for k, v in zip(node.value.keys, node.value.values):
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                pinned.append((str(k.value), str(v.value), v.lineno))
    return pinned


def audit_linux_launcher_hashes(repo: Path) -> dict:
    launcher = repo / "cross_platform_runtimes/linux/linux_play.py"
    if not launcher.is_file():
        return {"status": "FAIL", "checked": [], "findings": [{"code": "LINUX_LAUNCHER_MISSING", "file": str(launcher)}]}
    tree = ast.parse(launcher.read_text(encoding="utf-8"), filename=str(launcher))
    checked, findings = [], []
    for name, expected, lineno in _extract_pinned_files(tree):
        target = repo / "kritika_test" / name
        actual = sha256_file(target) if target.is_file() else None
        matched = actual == expected
        checked.append({"file": name, "line": lineno, "expected": expected, "actual": actual, "ok": matched})
        if not matched:
            findings.append({"code": "LINUX_PINNED_HASH_DRIFT", "file": "cross_platform_runtimes/linux/linux_play.py",
                             "line": lineno, "target": f"kritika_test/{name}", "expected": expected, "actual": actual})
    return {"status": "PASS" if not findings else "FAIL", "checked": checked, "findings": findings}


def _find_line(lines: list[str], needle: str) -> int:
    return next((idx for idx, line in enumerate(lines, 1) if needle in line), 1)


def audit_macos_launcher(repo: Path) -> dict:
    host_path = repo / "cross_platform_runtimes/macos/macos_host.py"
    sh_path = repo / "cross_platform_runtimes/macos/kritika-macos-play.sh"
    findings: list[dict] = []
    if host_path.is_file():
        text = host_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        if '"bin32" / "JFZR.exe"' in text or "bin32/JFZR.exe" in text:
            findings.append({"code": "MACOS_INVALID_EXE_PATH", "file": "cross_platform_runtimes/macos/macos_host.py",
                             "line": _find_line(lines, "bin32"), "expected": "game_root / 'JFZR.exe'"})
        if "WhiskyCmd" in text and ("--config" not in text or '"run"' not in text):
            findings.append({"code": "MACOS_WHISKY_MISSING_RUN_OR_CONFIG", "file": "cross_platform_runtimes/macos/macos_host.py",
                             "line": _find_line(lines, "WhiskyCmd"), "expected": "WhiskyCmd run ... --config systemconfig.xml"})
        if '"WINEARCH": "win32"' in text and "macos_major >= 11" in text:
            findings.append({"code": "MACOS_WINEARCH_WIN32_ON_MODERN", "file": "cross_platform_runtimes/macos/macos_host.py",
                             "line": _find_line(lines, "WINEARCH"), "expected": "win64 on macOS >= 11"})
    if sh_path.is_file():
        sh_text = sh_path.read_text(encoding="utf-8")
        sh_lines = sh_text.splitlines()
        if "runner_kind" not in sh_text and "KRITIKA_DRY_RUN" in sh_text:
            findings.append({"code": "MACOS_DRY_RUN_UNGUARDED", "file": "cross_platform_runtimes/macos/kritika-macos-play.sh",
                             "line": _find_line(sh_lines, "subprocess.call"), "expected": "reject dry-run when KRITIKA_DRY_RUN=0"})
        if "python3 -I -B" not in sh_text or "umask 077" not in sh_text:
            findings.append({"code": "MACOS_SHELL_HARDENING_GAP", "file": "cross_platform_runtimes/macos/kritika-macos-play.sh",
                             "line": _find_line(sh_lines, "python3"), "expected": "umask 077 and python3 -I -B"})
    return {"status": "PASS" if not findings else "FAIL", "findings": findings}


def _collect_sh_modes(repo: Path) -> list[tuple[str, str]]:
    if (repo / ".git").exists():
        proc = subprocess.run(["git", "ls-files", "-s", "*.sh"], cwd=repo, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            return sorted((line.split("\t", 1)[1], line.split("\t", 1)[0].split()[0]) for line in proc.stdout.splitlines())
    rows = []
    for path in sorted(repo.rglob("*.sh")):
        if ".git" not in path.parts:
            mode = "100755" if (stat.S_IMODE(path.stat().st_mode) & 0o111) else "100644"
            rows.append((path.relative_to(repo).as_posix(), mode))
    return rows


def audit_shell_scripts_and_gitattributes(repo: Path) -> dict:
    mode_findings, eol_findings = [], []
    scripts = _collect_sh_modes(repo)
    for rel, mode in scripts:
        if mode != "100755":
            mode_findings.append({"code": "SHELL_MISSING_EXEC_BIT", "file": rel, "actual": mode, "expected": "100755"})
        raw = (repo / rel).read_bytes()
        if b"\r\n" in raw:
            eol_findings.append({"code": "SHELL_CRLF_DETECTED", "file": rel})
        if raw.startswith(b"\xef\xbb\xbf"):
            eol_findings.append({"code": "SHELL_UTF8_BOM_DETECTED", "file": rel})
    attr_path = repo / ".gitattributes"
    has_sh_lf = attr_path.is_file() and any(
        line.strip().startswith("*.sh ") and "text" in line and "eol=lf" in line
        for line in attr_path.read_text(encoding="utf-8", errors="replace").splitlines()
    )
    attr_findings = [] if has_sh_lf else [{"code": "GITATTRIBUTES_MISSING_SH_LF", "file": ".gitattributes", "expected": "*.sh text eol=lf"}]
    all_findings = mode_findings + eol_findings + attr_findings
    return {
        "status": "PASS" if not all_findings else "FAIL",
        "eol_status": "PASS" if not eol_findings else "FAIL",
        "scripts_checked": len(scripts),
        "mode_findings": mode_findings,
        "eol_findings": eol_findings,
        "gitattributes_findings": attr_findings,
        "findings": all_findings,
    }


def audit_binary_endianness(repo: Path, dlr1_clip: bytes) -> dict:
    findings: list[dict] = []
    pkt, frm, ora = repo / "zenith/physics/duel_packet.hpp", repo / "zenith/physics/arena_frame.hpp", repo / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    if pkt.is_file() and any(tok not in pkt.read_text(encoding="utf-8") for tok in ("0x31524c44", "0x314c5544", "header = 32")):
        findings.append({"code": "BINARY_CONTRACT_HEADER_MISMATCH", "file": "zenith/physics/duel_packet.hpp"})
    if frm.is_file() and "frameBytes = 304" not in frm.read_text(encoding="utf-8"):
        findings.append({"code": "BINARY_CONTRACT_DUL1_SIZE_MISMATCH", "file": "zenith/physics/arena_frame.hpp"})
    if ora.is_file() and "ByteOrder.LITTLE_ENDIAN" not in ora.read_text(encoding="utf-8"):
        findings.append({"code": "BINARY_CONTRACT_JAVA_ENDIAN_MISMATCH", "file": "tools/zenith_physics_tests/PracticeRecordingOracle.java"})
    magic_raw, size, last, count, _, history, _, crc = DLR1_HEADER.unpack_from(dlr1_clip)
    calc_crc = binascii.crc32(dlr1_clip[:28] + dlr1_clip[32:]) & 0xFFFFFFFF
    dul1_magic, = struct.unpack_from("<I", dlr1_clip, 32)
    dlr1_magic, = struct.unpack_from("<I", dlr1_clip, 0)
    if magic_raw != b"DLR1" or dlr1_magic != DLR1_MAGIC or dul1_magic != DUL1_MAGIC or size != len(dlr1_clip) or crc != calc_crc:
        findings.append({"code": "BINARY_ENDIAN_ROUNDTRIP_FAILED", "file": "in-memory-dlr1"})
    return {
        "status": "PASS" if not findings else "FAIL", "dul1_magic": hex(DUL1_MAGIC), "dul1_bytes": DUL1_FRAME_BYTES,
        "dlr1_magic": hex(DLR1_MAGIC), "dlr1_header_bytes": DLR1_HEADER.size, "crc32_ok": crc == calc_crc,
        "ticks": count, "last_tick": last, "history_frames": history, "findings": findings,
    }


def audit_physics_static_determinism(repo: Path) -> dict:
    findings: list[dict] = []
    eng = repo / "engine_physics_next"
    build_files = sorted([*eng.glob("Makefile"), *eng.glob("*.mk"), *eng.glob("CMakeLists.txt")]) if eng.is_dir() else []
    source_files = [
        p for sub in ("zenith/physics", "engine_physics_next") if (repo / sub).is_dir()
        for p in sorted((repo / sub).iterdir()) if p.suffix in (".hpp", ".cpp", ".h", ".java")
    ]
    for path in build_files:
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip().startswith("#") and FAST_MATH_RE.search(line):
                findings.append({"code": "PHYSICS_FORBIDDEN_FAST_MATH", "file": path.relative_to(repo).as_posix(), "line": lineno})
    for path in source_files:
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            code = COMMENT_RE.sub("", line)
            if FAST_MATH_RE.search(code):
                findings.append({"code": "PHYSICS_FORBIDDEN_FAST_MATH", "file": path.relative_to(repo).as_posix(), "line": lineno})
            if UNORDERED_HASH_RE.search(code):
                findings.append({"code": "PHYSICS_UNORDERED_HASH_ITERATION", "file": path.relative_to(repo).as_posix(), "line": lineno})
    return {"status": "PASS" if not findings else "FAIL", "build_files_scanned": len(build_files),
            "source_files_scanned": len(source_files), "findings": findings}


def audit_replay_determinism(repeats: int = 10, ulp_offset: int = 0) -> tuple[dict, bytes]:
    trace = build_longer_trace()
    stream0, dlr1_clip = simulate_recent_600(trace, ulp_offset=ulp_offset)
    first_hash = hashlib.sha256(stream0).hexdigest()
    workers = min(4, max(1, os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        hashes = list(pool.map(lambda _: hashlib.sha256(simulate_recent_600(trace, ulp_offset)[0]).hexdigest(), range(repeats)))
    findings: list[dict] = []
    if len(set(hashes)) != 1:
        findings.append({"code": "REPLAY_NONDETERMINISTIC_ACROSS_RUNS", "unique_hashes": sorted(set(hashes))})
    if first_hash != GOLDEN_REPLAY_600_SHA256:
        findings.append({"code": "PHYSICS_ULP_DRIFT" if ulp_offset else "REPLAY_GOLDEN_HASH_DRIFT",
                         "expected": GOLDEN_REPLAY_600_SHA256, "actual": first_hash, "ulp_offset": ulp_offset})
    return {
        "status": "PASS" if not findings else "FAIL", "frames": 600, "repeats": repeats, "workers": workers,
        "sha256": first_hash, "golden_sha256": GOLDEN_REPLAY_600_SHA256, "findings": findings,
    }, dlr1_clip


def run_gate(repo: Path, repeats: int = 10, ulp_offset: int = 0) -> dict:
    repo = repo.resolve()
    l199_static = audit_physics_static_determinism(repo)
    l199_replay, dlr1_clip = audit_replay_determinism(repeats=repeats, ulp_offset=ulp_offset)
    endianness = audit_binary_endianness(repo, dlr1_clip)
    linux_hashes = audit_linux_launcher_hashes(repo)
    macos_launcher = audit_macos_launcher(repo)
    shell_and_attrs = audit_shell_scripts_and_gitattributes(repo)
    core_ok = all(s["status"] == "PASS" for s in (l199_static, l199_replay, endianness))
    cross_os_ok = all(s["status"] == "PASS" for s in (linux_hashes, macos_launcher, shell_and_attrs))
    return {
        "repo": str(repo),
        "core_status": "PASS" if core_ok else "FAIL",
        "cross_os_status": "PASS" if cross_os_ok else "FAIL",
        "l199_static": l199_static,
        "l199_replay": l199_replay,
        "binary_endianness": endianness,
        "linux_launcher_hashes": linux_hashes,
        "macos_launcher": macos_launcher,
        "shell_scripts_and_gitattributes": shell_and_attrs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L199 physics replay determinism and cross-OS contract gate")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any cross-OS contract drift is found")
    args = parser.parse_args(argv)
    report = run_gate(args.repo, repeats=args.repeats)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["core_status"] != "PASS":
        return 1
    if args.strict and report["cross_os_status"] != "PASS":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
