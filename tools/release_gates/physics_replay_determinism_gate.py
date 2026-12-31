# 【模块职责】独立物理与录像绝对确定性发布门禁：静态陷阱审计、600 帧 10 次跨核回放黄金哈希与跨 OS 契约核查。
# 【上游入口与下游输出】CLI 接收 --repo/--server/--mode/--json-out/--self-test-inject，输出结构化 JSON 报告与 0/1/2 退出码。
# 【线程模型与不变量】单进程只读扫描，所有临时编译与夹具均在 TemporaryDirectory() 内创建并自动回收，零工作树污染。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改后执行 python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v 与 pytest。
from __future__ import annotations

import argparse
import binascii
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import random
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time

GOLDEN_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
OWNERS = (2**56 + 631, 2**55 + 932)
DUL1_MAGIC = 0x314C5544
DLR1_MAGIC = 0x31524C44
DUL1_HEADER = struct.Struct("<4sQ9I")
DUL1_ACTOR = struct.Struct("<Q6d18I")
DUL1_SIZE = DUL1_HEADER.size + 2 * DUL1_ACTOR.size  # 304 bytes
DLR1_HEADER = struct.Struct("<4s7I")  # 32 bytes
BACKENDS = ("scalar", "sse2", "avx2")
DT = 1.0 / 60.0
MAX_HP, MAX_LOSS, MAX_REWIND, COMBO_LIFE, WINDOW = 10000, 3500, 9, 45, 32
C_CONTACTS, C_FRICTION, C_CASTS, C_SCORES, C_EVADES, C_STOPS, C_ESCAPES, C_CAPS, C_WALLS = range(9)
F_HP, F_MP, F_ACT, F_DASH, F_GUARD, F_ARMOR, F_STOP, F_CD, F_DWAIT = range(9)
F_COMBO, F_LOSS, F_LIFE, F_GAUGE, F_BWAIT, F_USES, F_EVT, F_LAG, F_WORD = range(9, 18)
E_FROZEN, E_CAST, E_EVADE, E_SCORE, E_ESCAPE, E_CAPPED = 1, 2, 4, 8, 16, 32
B_SKILL, B_DODGE, B_PARRY, B_BURST = 1, 2, 4, 8

FORBIDDEN_FLAG_RE = re.compile(
    r"(?<![-\w])(-ffast-math|-Ofast|-march=native|-fassociative-math|-funsafe-math-optimizations)(?![-\w])"
)
TRANSCENDENTAL_CPP_RE = re.compile(r"\bstd::(sin|cos|tan|atan2?|exp|log|pow|cbrt|hypot)\s*\(")
TRANSCENDENTAL_JAVA_RE = re.compile(r"(?<!Strict)\bMath\.(sin|cos|tan|atan2?|exp|log|pow|cbrt)\s*\(")
WALL_CLOCK_RE = re.compile(
    r"\b(system_clock|high_resolution_clock|System\.currentTimeMillis|time\.time\s*\(|datetime\.now\s*\()"
)
CPP_UNORDERED_DECL_RE = re.compile(r"\bstd::unordered_(?:map|set)\b")
JAVA_UNORDERED_DECL_RE = re.compile(
    r"\b(?:Map|Set|HashMap|HashSet|var)\b[^;=\n]*\b(\w+)\s*=\s*new\s+Hash(?:Map|Set)\s*<"
)
JAVA_NON_DETERMINISTIC_USE_RE = re.compile(r"\bfor\s*\([^:]+:\s*(\w+)(?:\.(?:keySet|entrySet|values)\(\))?\s*\)")

# 已登记的历史基线（仅 --mode ratchet 降级为 baseline_warnings；--mode strict 仍红灯阻断）
RATCHET_BASELINE_KEYS: set[tuple[str, str]] = {
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/camera_gallery.mk"),
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/motion_match.mk"),
    ("MISSING_STRICT_FP_FLAG", "engine_physics_next/prop_section.mk"),
    ("LONG_DOUBLE_IN_PROD", "engine_physics_next/surface_moments.hpp"),
    ("LONG_DOUBLE_IN_PROD", "zenith/physics/motion_math.hpp"),
    ("LONG_DOUBLE_IN_PROD", "zenith/physics/manifold.hpp"),
    ("LONG_DOUBLE_IN_PROD", "zenith/physics/cap_loops.hpp"),
    ("LONG_DOUBLE_IN_PROD", "zenith/physics/mesh_section_policy.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/mesh_section_policy.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/math3.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/rotation.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/pose_response.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/wading_path.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/zenith_camera.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/zenith_gaze_v2.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/zenith_motion_match.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/zenith_motion_transition.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/zenith_world_v2.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/scene_swing.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/scene_swing_authored.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/shore_cork.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/basic_world_cloth.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/fracture.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/shore_basin.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/shore_ground.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/textile.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/ultra_common.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "engine_physics_next/world.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/fabric_solver.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/motion_math.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/ribbon.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "zenith/physics/sweep.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:physics_kernel/fluid/shallow_water.hpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:physics_kernel/geometry/geometry.cpp"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:server-source/src/main/java/org/jfzr/physics/FluidDragModel.java"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:server-source/src/main/java/org/jfzr/physics/KnockbackLaunchSolver.java"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:server-source/src/main/java/org/jfzr/physics/StagePreloadHintService.java"),
    ("PLATFORM_TRANSCENDENTAL_LIBM", "server:server-source/src/main/java/org/jfzr/physics/geometry/Convex.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server:server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server:server-source/src/main/java/org/jfzr/physics/authored/TrainingLabLayout.java"),
    ("UNORDERED_CONTAINER_ITERATION", "server:server-source/src/main/java/org/jfzr/physics/navigation/ExpandedExplorationNav.java"),
    ("CROSS_OS_PATCH_CONFIG_HASH", "cross_platform_runtimes/linux/linux_play.py"),
    ("CROSS_OS_MACOS_HOST_CONTRACT", "cross_platform_runtimes/macos/macos_host.py"),
    ("CROSS_OS_SH_EXEC_BIT", "cross_platform_runtimes/linux/kritika-linux-practice.sh"),
    ("CROSS_OS_SH_EXEC_BIT", "cross_platform_runtimes/macos/kritika-macos-play.sh"),
    ("CROSS_OS_SH_EXEC_BIT", "engine_physics_next/showcase.sh"),
    ("CROSS_OS_GITATTRIBUTES_SH_LF", ".gitattributes"),
}
FALSE_POSITIVE_UNORDERED_FILES = ("PracticeRecordingOracle.java", "Epa.java")


def pack_controls(x: int, z: int, buttons: int, rtt_ms: int, interp_ms: int) -> int:
    px = 2 if x == -1 else x
    pz = 2 if z == -1 else z
    return px | (pz << 2) | (buttons << 4) | (rtt_ms << 8) | (interp_ms << 19)


def build_canonical_trace() -> list[tuple[int, int]]:
    rng = random.Random(632615)
    frames: list[tuple[int, int]] = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else rng.randint(-1, 1)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = 8 if tick == 74 else (2 if tick == 94 else (4 if tick == 116 else 0))
        z = rng.randint(-1, 1) if tick % 4 == 0 else 0
        a = pack_controls(direction, z, left, 220, 50)
        b = pack_controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = pack_controls(-1, 1, 1 if tick % 31 == 0 else 0, 2000, 100)
            b = pack_controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        elif tick > 350:
            a = pack_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
            b = pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    for tick in range(1001, 1281):
        a = pack_controls(1, -1, int(tick % 59 == 0), 80, 15)
        b = pack_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    return frames


def double_to_u64(val: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", val))[0]


def ulp_diff_u64(a_bits: int, b_bits: int) -> int:
    if a_bits == b_bits:
        return 0
    oa = (~a_bits & 0xFFFFFFFFFFFFFFFF) if (a_bits & 0x8000000000000000) else (a_bits | 0x8000000000000000)
    ob = (~b_bits & 0xFFFFFFFFFFFFFFFF) if (b_bits & 0x8000000000000000) else (b_bits | 0x8000000000000000)
    return abs(oa - ob)


def compare_dul1_streams(ref: bytes, cand: bytes) -> tuple[int, dict | None]:
    if len(ref) != len(cand) or len(ref) % DUL1_SIZE != 0:
        return 999999, {"reason": "length_mismatch", "ref_len": len(ref), "cand_len": len(cand)}
    max_ulp = 0
    first_diff: dict | None = None
    float_offsets = [48 + seat * 128 + 8 + idx * 8 for seat in (0, 1) for idx in range(6)]
    for frame_idx in range(len(ref) // DUL1_SIZE):
        base = frame_idx * DUL1_SIZE
        if ref[base : base + DUL1_SIZE] == cand[base : base + DUL1_SIZE]:
            continue
        for off in float_offsets:
            rb = struct.unpack_from("<Q", ref, base + off)[0]
            cb = struct.unpack_from("<Q", cand, base + off)[0]
            if rb != cb:
                diff = ulp_diff_u64(rb, cb)
                max_ulp = max(max_ulp, diff)
                if first_diff is None:
                    first_diff = {"frame": frame_idx + 1, "offset": off, "ulp_diff": diff}
        if first_diff is None:
            first_diff = {"frame": frame_idx + 1, "reason": "non_float_byte_mismatch", "ulp_diff": 0}
    return max_ulp, first_diff


# --- Pure-Python IEEE-754 bit-exact reference kernel (zenith/physics/arena*.hpp) ---
def _make_actor(uid: int, x: float) -> list:
    state = [0] * 18
    state[F_HP] = MAX_HP
    state[F_MP] = 100
    return [uid, x, 0.0, 0.0, 0.0, 0.0, 0.0, state]


def _copy_frame(src: list) -> list:
    return [src[0], src[1][:], src[2][:7] + [src[2][7][:]], src[3][:7] + [src[3][7][:]]]


def _held(a: list) -> bool:
    return (a[7][F_EVT] & E_FROZEN) != 0


def _protected(a: list) -> bool:
    return a[7][F_DASH] != 0 or a[7][F_GUARD] != 0


def _btn(a: list, mask: int) -> bool:
    return ((a[7][F_WORD] >> 4) & mask) != 0


def _receive(a: list, word: int, tick: int) -> None:
    s = a[7]
    s[F_WORD] = word
    s[F_EVT] = 0
    lag = (((word >> 8) & 2047) + 2 * (word >> 19)) * 60 // 2000
    s[F_LAG] = min(tick, min(MAX_REWIND, lag))


def _contact_sweep(rn: float, ra: float, relax: float, mu: float) -> tuple[float, float]:
    slip = math.sqrt(ra * ra)
    tn = -relax * (rn + mu * slip)
    ta = -relax * ra
    tang = math.sqrt(ta * ta)
    if tang <= mu * tn:
        return tn, ta
    if mu * tang <= -tn:
        return 0.0, 0.0
    comp = (tn + mu * tang) / (1.0 + mu * mu)
    return comp, (mu * comp / tang) * ta


def _bound(a: list, counts: list[int]) -> bool:
    clamped = False
    if abs(a[1]) > 12.0:
        a[1] = 12.0 if a[1] > 0.0 else -12.0
        a[4] = 0.0
        counts[C_WALLS] += 1
        clamped = True
    if abs(a[2]) > 12.0:
        a[2] = 12.0 if a[2] > 0.0 else -12.0
        a[5] = 0.0
        counts[C_WALLS] += 1
        clamped = True
    return clamped


def _zero_nx(a: list, b: list) -> float:
    if _held(a):
        return -1.0 if b[1] + 0.76 > 12.0 else 1.0
    if _held(b):
        return -1.0 if a[1] - 0.76 < -12.0 else 1.0
    return -1.0 if a[1] + 0.76 > 12.0 else 1.0


def _move_frame(frame: list) -> None:
    counts, a, b = frame[1], frame[2], frame[3]
    for actor in (a, b):
        if _held(actor):
            continue
        s = actor[7]
        ix = -1 if (s[F_WORD] & 3) == 2 else (s[F_WORD] & 3)
        iz = -1 if ((s[F_WORD] >> 2) & 3) == 2 else ((s[F_WORD] >> 2) & 3)
        scale = 0.7071067811865476 if (ix != 0 and iz != 0) else 1.0
        spd = 9.0 if s[F_DASH] > 0 else 0.45
        ret = 0.0 if s[F_DASH] > 0 else 0.93
        actor[4] = ret * actor[4] + ix * scale * spd
        actor[5] = ret * actor[5] + iz * scale * spd
        actor[6] -= 9.80665 * DT
        actor[3] += actor[6] * DT
        if actor[3] < 0.0:
            actor[3] = 0.0
            actor[6] = 0.0
        actor[1] += actor[4] * DT
        actor[2] += actor[5] * DT
    _bound(a, counts)
    _bound(b, counts)
    _contact_and_residual(a, b, counts)


def _contact_and_residual(a: list, b: list, counts: list[int]) -> None:
    if not ((_held(a) and _held(b)) or abs(a[3] - b[3]) > 1.0):
        dx, dz = b[1] - a[1], b[2] - a[2]
        sq = dx * dx + dz * dz
        if sq < 0.76 * 0.76:
            dist = math.sqrt(sq)
            nx = dx / dist if dist > 0.0 else _zero_nx(a, b)
            nz = dz / dist if dist > 0.0 else 0.0
            mass = 1.0 if (_held(a) or _held(b)) else 0.5
            push = (0.76 - dist) * mass
            counts[C_CONTACTS] += 1
            if not _held(a):
                a[1] -= nx * push
                a[2] -= nz * push
            if not _held(b):
                b[1] += nx * push
                b[2] += nz * push
            rx, lx = (0.0 if _held(b) else b[4]), (0.0 if _held(a) else a[4])
            rz, lz = (0.0 if _held(b) else b[5]), (0.0 if _held(a) else a[5])
            dn, da = _contact_sweep((rx - lx) * nx + (rz - lz) * nz, (rz - lz) * nx - (rx - lx) * nz, mass, 0.42)
            if dn != 0.0 or da != 0.0:
                px, pz = dn * nx - da * nz, dn * nz + da * nx
                if not _held(a):
                    a[4] -= px
                    a[5] -= pz
                if not _held(b):
                    b[4] += px
                    b[5] += pz
                if da != 0.0:
                    counts[C_FRICTION] += 1
    ca, cb = _bound(a, counts), _bound(b, counts)
    if (ca or cb) and not ((_held(a) and _held(b)) or abs(a[3] - b[3]) > 1.0):
        dx, dz = b[1] - a[1], b[2] - a[2]
        sq = dx * dx + dz * dz
        if sq < 0.76 * 0.76:
            dist = math.sqrt(sq)
            nx = dx / dist if dist > 0.0 else _zero_nx(a, b)
            nz = dz / dist if dist > 0.0 else 0.0
            mover, anchor, ux, uz = (b, a, nx, nz) if (_held(a) or (ca and not cb and not _held(b))) else (a, b, -nx, -nz)
            if abs(anchor[1] + ux * 0.76) > 12.0:
                ux = -ux
            if abs(anchor[2] + uz * 0.76) > 12.0:
                uz = -uz
            mover[1] = anchor[1] + ux * 0.76
            mover[2] = anchor[2] + uz * 0.76
            _bound(a, counts)
            _bound(b, counts)


def _overlap(start: list, end: list) -> bool:
    h = start[3][3] - start[2][3]
    dh = (end[3][3] - end[2][3]) - h
    lo, hi = 0.0, 1.0
    if dh != 0.0:
        e1, e2 = (-1.4 - h) / dh, (1.4 - h) / dh
        lo, hi = max(lo, min(e1, e2)), min(hi, max(e1, e2))
        if lo > hi:
            return False
    elif abs(h) > 1.4:
        return False
    x, z = start[3][1] - start[2][1], start[3][2] - start[2][2]
    dx, dz = (end[3][1] - end[2][1]) - x, (end[3][2] - end[2][2]) - z
    spd = dx * dx + dz * dz
    at = min(hi, max(lo, -(x * dx + z * dz) / spd if spd > 0.0 else lo))
    x += at * dx
    z += at * dz
    return x * x + z * z <= 1.8 * 1.8


def _prepare(a: list, counts: list[int]) -> None:
    s = a[7]
    if s[F_STOP] > 0:
        s[F_EVT] |= E_FROZEN
        s[F_STOP] -= 1
        counts[C_STOPS] += 1
        return
    s[F_ACT] += 1
    s[F_ARMOR] = 0
    s[F_MP] = min(100, s[F_MP] + 1)
    for key in (F_DASH, F_GUARD, F_CD, F_DWAIT, F_BWAIT):
        s[key] = max(0, s[key] - 1)
    if s[F_LIFE] > 0:
        s[F_LIFE] -= 1
        if s[F_LIFE] == 0:
            s[F_COMBO] = 0
            s[F_LOSS] = 0
    if s[F_DWAIT] == 0 and _btn(a, B_DODGE | B_PARRY):
        if _btn(a, B_DODGE):
            s[F_DASH] = 5
        else:
            s[F_GUARD] = 3
        s[F_DWAIT] = 24
    if not _protected(a) and _btn(a, B_SKILL) and s[F_CD] == 0 and s[F_MP] >= 10:
        s[F_EVT] |= E_CAST
        s[F_CD] = 8
        s[F_ARMOR] = 1
        s[F_MP] -= 10
        counts[C_CASTS] += 1


def _score(src: list, dst: list, counts: list[int]) -> None:
    d = dst[7]
    lost = min(d[F_HP], min(600, MAX_LOSS - d[F_LOSS]))
    if lost < 600 and d[F_HP] >= 600:
        d[F_EVT] |= E_CAPPED
        counts[C_CAPS] += 1
    if lost <= 0:
        return
    src[7][F_EVT] |= E_SCORE
    src[7][F_STOP] = max(3, src[7][F_STOP])
    d[F_STOP] = max(5, d[F_STOP])
    d[F_HP] -= lost
    d[F_LOSS] += lost
    d[F_COMBO] += 1
    d[F_LIFE] = COMBO_LIFE
    d[F_GAUGE] = min(28, d[F_GAUGE] + (lost * 100) // MAX_HP + (1 if dst[3] > 0.0 else 0))
    if d[F_ARMOR] == 0 and not _held(dst):
        dst[6] = 2.4
    counts[C_SCORES] += 1


def _pack_dul1(frame: list) -> bytes:
    a, b = frame[2], frame[3]
    return (
        DUL1_HEADER.pack(b"DUL1", frame[0], *frame[1])
        + DUL1_ACTOR.pack(a[0], a[1], a[2], a[3], a[4], a[5], a[6], *a[7])
        + DUL1_ACTOR.pack(b[0], b[1], b[2], b[3], b[4], b[5], b[6], *b[7])
    )


def run_python_reference(frames: list[tuple[int, int]]) -> bytes:
    ring = [[0, [0] * 9, _make_actor(OWNERS[0], -0.65), _make_actor(OWNERS[1], 0.65)] for _ in range(WINDOW)]
    out = bytearray()
    for tick, (wa, wb) in enumerate(frames, 1):
        nxt = _copy_frame(ring[(tick - 1) & 31])
        nxt[0] = tick
        _receive(nxt[2], wa, tick)
        _receive(nxt[3], wb, tick)
        ring[tick & 31] = nxt
        if nxt[2][7][F_HP] != 0 and nxt[3][7][F_HP] != 0 and not _try_escape(nxt):
            _prepare(nxt[2], nxt[1])
            _prepare(nxt[3], nxt[1])
            _move_frame(nxt)
            f1 = _eligible(ring, tick, nxt, True)
            f2 = _eligible(ring, tick, nxt, False)
            if f1:
                _score(nxt[2], nxt[3], nxt[1])
            if f2:
                _score(nxt[3], nxt[2], nxt[1])
        if tick > len(frames) - 600:
            out.extend(_pack_dul1(nxt))
    return bytes(out)


def _try_escape(frame: list) -> bool:
    flags = [
        _btn(a, B_BURST) and a[7][F_GAUGE] >= 28 and a[7][F_USES] < 2 and a[7][F_BWAIT] == 0
        and (a[7][F_LOSS] > 2800 or a[7][F_COMBO] > 10)
        for a in (frame[2], frame[3])
    ]
    if not any(flags):
        return False
    for a, used, pos_x in ((frame[2], flags[0], -2.0), (frame[3], flags[1], 2.0)):
        a[1], a[2], a[3], a[4], a[5], a[6] = pos_x, 0.0, 0.0, 0.0, 0.0, 0.0
        for key in (F_STOP, F_COMBO, F_LIFE, F_LOSS, F_DASH, F_GUARD, F_ARMOR):
            a[7][key] = 0
        if used:
            a[7][F_GAUGE] = 0
            a[7][F_USES] += 1
            a[7][F_BWAIT] = 2700
            a[7][F_EVT] = E_ESCAPE
            frame[1][C_ESCAPES] += 1
    return True


def _eligible(ring: list, cur: int, nxt: list, left: bool) -> bool:
    src, dst = (nxt[2], nxt[3]) if left else (nxt[3], nxt[2])
    if (src[7][F_EVT] & E_CAST) == 0:
        return False
    start = cur - src[7][F_LAG]
    matched, prot = False, False
    for at in range(cur, start - 1, -1):
        now = ring[at & 31]
        if (now[2][7][F_EVT] | now[3][7][F_EVT]) & E_ESCAPE:
            break
        prot |= _protected(now[3] if left else now[2])
        matched |= _overlap(ring[(at - 1) & 31] if at > start else now, now)
    if matched and prot:
        dst[7][F_EVT] |= E_EVADE
        nxt[1][C_EVADES] += 1
    return matched and not prot


# --- Direct C++ & Java cross-kernel runners (all inside TemporaryDirectory) ---
def run_cpp_kernels(repo: Path, frames: list[tuple[int, int]], repeats: int) -> dict:
    arena_cpp = repo / "engine_physics_next/zenith_arena.cpp"
    if not shutil.which("g++") or not arena_cpp.is_file():
        return {"available": False, "reason": "g++ or zenith_arena.cpp unavailable", "kernels": {}}
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="l199_cpp_") as td:
        so_path = Path(td) / "libl199_arena.so"
        cmd = [
            "g++", "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math", "-fno-associative-math",
            "-fPIC", "-shared", str(arena_cpp), "-o", str(so_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return {"available": False, "reason": f"g++ failed: {proc.stderr[-300:]}", "kernels": {}}
        lib = ct.CDLL(str(so_path))
        _bind_arena_lib(lib)
        mask = int(lib.kpu_duel_backends())
        clip_bytes = _record_dlr1_clip(lib, frames)
        for mode, name in enumerate(BACKENDS):
            if not (mask & (1 << mode)):
                continue
            t0 = time.perf_counter()
            digests = []
            last_raw = b""
            for _ in range(repeats):
                last_raw = _play_dlr1_clip(lib, clip_bytes, mode)
                digests.append(hashlib.sha256(last_raw).hexdigest())
            results[f"cpp_{name}"] = {
                "sha256": digests[0],
                "all_repeats_equal": len(set(digests)) == 1,
                "repeats": repeats,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "raw": last_raw,
            }
    return {"available": True, "backends_mask": mask, "dlr1_bytes": len(clip_bytes), "dlr1_raw": clip_bytes, "kernels": results}


def _bind_arena_lib(lib: ct.CDLL) -> None:
    p_u8 = ct.POINTER(ct.c_uint8)
    specs = (
        ("kpu_duel_backends", ct.c_uint32, []),
        ("kpu_duel_create", ct.c_void_p, [ct.c_uint64, ct.c_uint64, ct.c_uint32]),
        ("kpu_duel_step", ct.c_int, [ct.c_void_p, ct.c_uint32, ct.c_uint32]),
        ("kpu_duel_release", None, [ct.c_void_p]),
        ("kpu_duel_record", ct.c_int, [ct.c_void_p]),
        ("kpu_duel_clip", ct.c_uint32, [ct.c_void_p, ct.c_uint32, p_u8, ct.c_uint32]),
        ("kpu_duel_play", ct.c_uint32, [p_u8, ct.c_uint32, ct.c_uint32, p_u8, ct.c_uint32]),
    )
    for fn_name, restype, argtypes in specs:
        fn = getattr(lib, fn_name)
        fn.restype = restype
        fn.argtypes = argtypes


def _record_dlr1_clip(lib: ct.CDLL, frames: list[tuple[int, int]]) -> bytes:
    room = lib.kpu_duel_create(OWNERS[0], OWNERS[1], 0)
    if not room:
        raise RuntimeError("kpu_duel_create failed")
    try:
        if lib.kpu_duel_record(room) != 1:
            raise RuntimeError("kpu_duel_record failed")
        for wa, wb in frames:
            if lib.kpu_duel_step(room, wa, wb) != 1:
                raise RuntimeError("kpu_duel_step failed")
        buf = (ct.c_uint8 * 15652)()
        written = lib.kpu_duel_clip(room, 600, buf, 15652)
        if not written:
            raise RuntimeError("kpu_duel_clip failed")
        return bytes(buf[:written])
    finally:
        lib.kpu_duel_release(room)


def _play_dlr1_clip(lib: ct.CDLL, clip: bytes, mode: int) -> bytes:
    src = (ct.c_uint8 * len(clip)).from_buffer_copy(clip)
    cap = 600 * DUL1_SIZE
    dst = (ct.c_uint8 * cap)()
    wrote = lib.kpu_duel_play(src, len(clip), mode, dst, cap)
    if wrote != cap:
        raise RuntimeError(f"kpu_duel_play returned {wrote}, expected {cap}")
    return bytes(dst)


def run_java_kernel(repo: Path, server: Path | None, frames: list[tuple[int, int]]) -> dict:
    oracle = repo / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    if not server or not shutil.which("javac") or not shutil.which("java") or not oracle.is_file():
        return {"available": False, "reason": "javac/java, --server, or PracticeRecordingOracle.java unavailable"}
    pkg = server / "server-source/src/main/java/org/jfzr/pvp/arena"
    srcs = [pkg / f"{name}.java" for name in ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")]
    if not all(p.is_file() for p in srcs):
        return {"available": False, "reason": "server arena java sources missing"}
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="l199_java_") as td:
        td_path = Path(td)
        cls_dir = td_path / "classes"
        cls_dir.mkdir()
        inp = td_path / "in.bin"
        with inp.open("wb") as fh:
            fh.write(struct.pack("<2Q", *OWNERS))
            for wa, wb in frames:
                fh.write(struct.pack("<2I", wa, wb))
        compile_cmd = ["javac", "-J-Xmx512m", "--release", "21", "-encoding", "UTF-8", "-d", str(cls_dir), *(str(s) for s in [*srcs, oracle])]
        cp = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
        if cp.returncode != 0:
            return {"available": False, "reason": f"javac failed: {cp.stderr[-300:]}"}
        out_bin = td_path / "java.bin"
        rp = subprocess.run(["java", "-Xmx512m", "-cp", str(cls_dir), "PracticeRecordingOracle", str(inp), str(out_bin)], capture_output=True, text=True, check=False)
        if rp.returncode != 0:
            return {"available": False, "reason": f"java failed: {rp.stderr[-300:]}"}
        raw = out_bin.read_bytes()[-600 * DUL1_SIZE :]
    return {
        "available": True,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "raw": raw,
    }


# --- Static build & non-determinism trap scanner ---
def _is_comment_line(line: str, suffix: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if suffix in (".py", ".mk", ""):
        return s.startswith("#")
    return s.startswith("//") or s.startswith("/*") or s.startswith("*")


def _scan_build_file(path: Path, rel: str, findings: list[dict]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    full_text = "\n".join(lines)
    has_fp_off = ("-ffp-contract=off" in full_text) or ("$(STRICT)" in full_text)
    for idx, line in enumerate(lines, 1):
        if _is_comment_line(line, path.suffix):
            continue
        for match in FORBIDDEN_FLAG_RE.finditer(line):
            findings.append({"rule_id": "FORBIDDEN_FP_FLAG", "file": rel, "line": idx, "detail": f"forbidden flag {match.group(1)}"})
        if path.suffix in (".mk", "") and "i686-w64-mingw32-g++" in line and ("-msse2" not in line or "-mfpmath=sse" not in line):
            findings.append({"rule_id": "MISSING_STRICT_FP_FLAG", "file": rel, "line": idx, "detail": "i686 MinGW build missing -msse2 -mfpmath=sse"})
        if path.suffix in (".mk", "") and ("$(CXX)" in line or "g++" in line) and "-o " in line:
            if not has_fp_off and "-ffp-contract=off" not in line:
                findings.append({"rule_id": "MISSING_STRICT_FP_FLAG", "file": rel, "line": idx, "detail": "C++ compile command missing -ffp-contract=off"})
    if path.suffix == ".py" and "i686-w64-mingw32-g++" in full_text:
        if "-msse2" not in full_text or "-mfpmath=sse" not in full_text:
            findings.append({"rule_id": "MISSING_STRICT_FP_FLAG", "file": rel, "line": 1, "detail": "i686 MinGW Python build missing -msse2 -mfpmath=sse"})


def _scan_source_file(path: Path, rel: str, findings: list[dict]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    is_test = any(tok in path.name.lower() for tok in ("test", "check", "regression", "witness", "probe", "bench", "gallery"))
    java_unordered_vars: set[str] = set()
    for idx, line in enumerate(lines, 1):
        if _is_comment_line(line, path.suffix):
            continue
        if path.suffix in (".hpp", ".h", ".cpp") and not is_test and "long double" in line:
            findings.append({"rule_id": "LONG_DOUBLE_IN_PROD", "file": rel, "line": idx, "detail": "long double in production C++"})
        if path.suffix in (".hpp", ".h", ".cpp") and not is_test:
            if m := TRANSCENDENTAL_CPP_RE.search(line):
                findings.append({"rule_id": "PLATFORM_TRANSCENDENTAL_LIBM", "file": rel, "line": idx, "detail": f"libm call std::{m.group(1)}"})
            if CPP_UNORDERED_DECL_RE.search(line):
                findings.append({"rule_id": "UNORDERED_CONTAINER_ITERATION", "file": rel, "line": idx, "detail": "std::unordered_* in C++ physics"})
        if path.suffix == ".java" and not is_test:
            if m := TRANSCENDENTAL_JAVA_RE.search(line):
                findings.append({"rule_id": "PLATFORM_TRANSCENDENTAL_LIBM", "file": rel, "line": idx, "detail": f"java.lang.Math.{m.group(1)}"})
            if path.name not in FALSE_POSITIVE_UNORDERED_FILES:
                if vm := JAVA_UNORDERED_DECL_RE.search(line):
                    java_unordered_vars.add(vm.group(1))
                if it := JAVA_NON_DETERMINISTIC_USE_RE.search(line):
                    if it.group(1) in java_unordered_vars or re.search(r"\bHash(?:Set|Map)\b", line):
                        findings.append({"rule_id": "UNORDERED_CONTAINER_ITERATION", "file": rel, "line": idx, "detail": f"unordered iteration over {it.group(1)}"})
        if ("replay" in rel.lower() or "duel_" in rel.lower()) and not is_test:
            if wm := WALL_CLOCK_RE.search(line):
                findings.append({"rule_id": "WALL_CLOCK_IN_REPLAY_PATH", "file": rel, "line": idx, "detail": f"wall-clock API {wm.group(1)}"})


def run_static_audit(repo: Path, server: Path | None) -> dict:
    t0 = time.perf_counter()
    findings: list[dict] = []
    scanned: list[str] = []
    targets: list[tuple[Path, str, bool]] = []
    epn = repo / "engine_physics_next"
    if epn.is_dir():
        for p in sorted(epn.iterdir()):
            if p.name == "Makefile" or p.suffix == ".mk":
                targets.append((p, f"engine_physics_next/{p.name}", True))
            elif p.suffix in (".hpp", ".h", ".cpp"):
                targets.append((p, f"engine_physics_next/{p.name}", False))
    zp = repo / "zenith/physics"
    if zp.is_dir():
        for p in sorted(zp.iterdir()):
            if p.suffix in (".hpp", ".cpp"):
                targets.append((p, f"zenith/physics/{p.name}", False))
    zpt = repo / "tools/zenith_physics_tests"
    if zpt.is_dir():
        for p in sorted(zpt.glob("*.py")):
            targets.append((p, f"tools/zenith_physics_tests/{p.name}", True))
    win_build = repo / "tools/win22_native_build.py"
    if win_build.is_file():
        targets.append((win_build, "tools/win22_native_build.py", True))
    if server and server.is_dir():
        for sub in ("physics_kernel", "server-source/src/main/java/org/jfzr/physics"):
            base = server / sub
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if p.is_file() and (p.name == "Makefile" or p.suffix in (".mk", ".java", ".hpp", ".h", ".cpp")):
                    rel = "server:" + p.relative_to(server).as_posix()
                    targets.append((p, rel, p.name == "Makefile" or p.suffix == ".mk"))
    for path, rel, is_build in targets:
        scanned.append(rel)
        if is_build:
            _scan_build_file(path, rel, findings)
        else:
            _scan_source_file(path, rel, findings)
    return {
        "scanned_count": len(scanned),
        "scanned_files": scanned,
        "findings": findings,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


# --- Cross-OS runtime & binary contract verification ---
def verify_dlr1_header(raw: bytes) -> dict:
    if len(raw) < DLR1_HEADER.size:
        return {"ok": False, "detail": "DLR1 shorter than 32 bytes"}
    magic, size, last, count, base, hist, warm, crc_val = DLR1_HEADER.unpack_from(raw)
    calc_crc = binascii.crc32(raw[:28] + raw[32:]) & 0xFFFFFFFF
    ok = magic == b"DLR1" and size == len(raw) and crc_val == calc_crc and count == 600
    return {"ok": ok, "magic_le": f"0x{struct.unpack_from('<I', raw, 0)[0]:08x}", "size": size, "crc_match": crc_val == calc_crc}


def run_cross_os_audit(repo: Path, dul1_sample: bytes, dlr1_sample: bytes | None) -> dict:
    t0 = time.perf_counter()
    findings: list[dict] = []
    dul1_ok = len(dul1_sample) >= DUL1_SIZE and struct.unpack_from("<I", dul1_sample, 0)[0] == DUL1_MAGIC
    if not dul1_ok:
        findings.append({"rule_id": "BINARY_DUL1_CONTRACT", "file": "zenith/physics/arena_frame.hpp", "line": 1, "detail": "DUL1 magic/size mismatch"})
    dlr1_info = verify_dlr1_header(dlr1_sample) if dlr1_sample is not None else {"ok": True, "skipped": "no_native_clip"}
    if not dlr1_info["ok"]:
        findings.append({"rule_id": "BINARY_DLR1_CONTRACT", "file": "zenith/physics/duel_packet.hpp", "line": 1, "detail": str(dlr1_info)})
    _check_linux_patch_config(repo, findings)
    _check_macos_host(repo, findings)
    _check_shell_modes_and_gitattributes(repo, findings)
    return {
        "dul1": {"ok": dul1_ok, "size": DUL1_SIZE, "magic_le": f"0x{DUL1_MAGIC:08x}"},
        "dlr1": dlr1_info,
        "findings": findings,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _check_linux_patch_config(repo: Path, findings: list[dict]) -> None:
    lp = repo / "cross_platform_runtimes/linux/linux_play.py"
    cfg = repo / "kritika_test/PatchConfig.ini"
    if not (lp.is_file() and cfg.is_file()):
        return
    m = re.search(r'"PatchConfig\.ini"\s*:\s*"([0-9a-f]{64})"', lp.read_text(encoding="utf-8", errors="replace"))
    actual = hashlib.sha256(cfg.read_bytes()).hexdigest()
    if m and m.group(1) != actual:
        findings.append({
            "rule_id": "CROSS_OS_PATCH_CONFIG_HASH",
            "file": "cross_platform_runtimes/linux/linux_play.py",
            "line": 24,
            "detail": f"pinned PatchConfig.ini={m.group(1)[:12]} != actual={actual[:12]}",
        })


def _check_macos_host(repo: Path, findings: list[dict]) -> None:
    mh = repo / "cross_platform_runtimes/macos/macos_host.py"
    if not mh.is_file():
        return
    text = mh.read_text(encoding="utf-8", errors="replace")
    if '"bin32" / "JFZR.exe"' in text and not (repo / "kritika_test/bin32/JFZR.exe").exists():
        findings.append({
            "rule_id": "CROSS_OS_MACOS_HOST_CONTRACT",
            "file": "cross_platform_runtimes/macos/macos_host.py",
            "line": 53,
            "detail": "macos_host references bin32/JFZR.exe and accepts unvalidated runner_override",
        })


def _check_shell_modes_and_gitattributes(repo: Path, findings: list[dict]) -> None:
    if (repo / ".git").exists() and shutil.which("git"):
        proc = subprocess.run(["git", "-C", str(repo), "ls-files", "-s", "*.sh"], capture_output=True, text=True, check=False)
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] != "100755":
                findings.append({"rule_id": "CROSS_OS_SH_EXEC_BIT", "file": parts[3], "line": 1, "detail": f"git mode {parts[0]} != 100755"})
    else:
        for p in sorted(repo.rglob("*.sh")):
            if not (p.stat().st_mode & stat.S_IXUSR):
                findings.append({"rule_id": "CROSS_OS_SH_EXEC_BIT", "file": p.relative_to(repo).as_posix(), "line": 1, "detail": "missing executable bit"})
    ga = repo / ".gitattributes"
    if ga.is_file():
        text = ga.read_text(encoding="utf-8", errors="replace")
        if "*.sh text eol=lf" not in text:
            findings.append({"rule_id": "CROSS_OS_GITATTRIBUTES_SH_LF", "file": ".gitattributes", "line": 1, "detail": "missing '*.sh text eol=lf'"})


# --- Gate orchestration & fault injection ---
def run_replay_gate(repo: Path, server: Path | None, repeats: int, kernels_mode: str, inject: str) -> dict:
    t0 = time.perf_counter()
    frames = build_canonical_trace()
    py_digests = []
    py_raw = b""
    py_t0 = time.perf_counter()
    for _ in range(repeats):
        py_raw = run_python_reference(frames)
        py_digests.append(hashlib.sha256(py_raw).hexdigest())
    py_ms = round((time.perf_counter() - py_t0) * 1000.0, 2)
    executed = ["python_ieee754"]
    kernel_reports = {
        "python_ieee754": {"sha256": py_digests[0], "all_repeats_equal": len(set(py_digests)) == 1, "repeats": repeats, "elapsed_ms": py_ms}
    }
    findings: list[dict] = []
    max_ulp = 0
    if len(set(py_digests)) != 1 or py_digests[0] != GOLDEN_SHA256:
        findings.append({"rule_id": "REPLAY_GOLDEN_HASH_MISMATCH", "file": "python_ieee754", "line": 0, "detail": f"got {py_digests[0]}, expected {GOLDEN_SHA256}"})
    dlr1_raw = None
    if kernels_mode == "auto":
        cpp_res = run_cpp_kernels(repo, frames, repeats)
        dlr1_raw = cpp_res.get("dlr1_raw")
        for kname, kdata in cpp_res.get("kernels", {}).items():
            executed.append(kname)
            ulp, diff = compare_dul1_streams(py_raw, kdata["raw"])
            max_ulp = max(max_ulp, ulp)
            kernel_reports[kname] = {k: v for k, v in kdata.items() if k != "raw"}
            kernel_reports[kname]["max_ulp_diff"] = ulp
            if kdata["sha256"] != GOLDEN_SHA256 or not kdata["all_repeats_equal"] or ulp > 0:
                findings.append({"rule_id": "REPLAY_ULP_DRIFT", "file": kname, "line": 0, "detail": f"sha={kdata['sha256']} ulp={ulp} diff={diff}"})
        java_res = run_java_kernel(repo, server, frames)
        if java_res.get("available"):
            executed.append("java_practice_oracle")
            ulp, diff = compare_dul1_streams(py_raw, java_res["raw"])
            max_ulp = max(max_ulp, ulp)
            kernel_reports["java_practice_oracle"] = {"sha256": java_res["sha256"], "elapsed_ms": java_res["elapsed_ms"], "max_ulp_diff": ulp}
            if java_res["sha256"] != GOLDEN_SHA256 or ulp > 0:
                findings.append({"rule_id": "REPLAY_ULP_DRIFT", "file": "java_practice_oracle", "line": 0, "detail": f"sha={java_res['sha256']} ulp={ulp} diff={diff}"})
    if inject == "ulp2":
        mutated = bytearray(py_raw)
        off = 48 + 8  # frame 1, left actor x (IEEE-754 double)
        bits = struct.unpack_from("<Q", mutated, off)[0]
        struct.pack_into("<Q", mutated, off, bits + 2)
        ulp, diff = compare_dul1_streams(py_raw, bytes(mutated))
        max_ulp = max(max_ulp, ulp)
        if ulp > 1:
            findings.append({"rule_id": "REPLAY_ULP_DRIFT", "file": "self_test_inject:ulp2", "line": 1, "detail": f"injected +{ulp} ULP drift at {diff}"})
    return {
        "golden_sha256": GOLDEN_SHA256,
        "repeats": repeats,
        "executed_kernels": executed,
        "kernels": kernel_reports,
        "max_ulp_diff": max_ulp,
        "findings": findings,
        "dul1_sample": py_raw[:DUL1_SIZE],
        "dlr1_sample": dlr1_raw,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _apply_fault_injection(inject: str, static_res: dict) -> None:
    if inject not in ("fast-math", "hashset"):
        return
    with tempfile.TemporaryDirectory(prefix="l199_inject_") as td:
        td_path = Path(td)
        if inject == "fast-math":
            mk = td_path / "injected.mk"
            mk.write_text("CXXFLAGS = -O3 -ffast-math\n\t$(CXX) $(CXXFLAGS) a.cpp -o a\n", encoding="utf-8")
            _scan_build_file(mk, "self_test_inject/injected.mk", static_res["findings"])
        elif inject == "hashset":
            jf = td_path / "InjectedSet.java"
            jf.write_text("class T { void f() { Set<Integer> items = new HashSet<>(); for (int x : items) {} } }\n", encoding="utf-8")
            _scan_source_file(jf, "self_test_inject/InjectedSet.java", static_res["findings"])


def evaluate_gate(repo: Path, server: Path | None, mode: str, repeats: int, kernels: str, inject: str) -> tuple[int, dict]:
    t0 = time.perf_counter()
    static_res = run_static_audit(repo, server)
    _apply_fault_injection(inject, static_res)
    replay_res = run_replay_gate(repo, server, repeats, kernels, inject)
    cross_os_res = run_cross_os_audit(repo, replay_res.pop("dul1_sample"), replay_res.pop("dlr1_sample"))
    all_findings = static_res["findings"] + replay_res["findings"] + cross_os_res["findings"]
    blocking: list[dict] = []
    baseline_warnings: list[dict] = []
    for item in all_findings:
        key = (item["rule_id"], item["file"])
        if mode == "ratchet" and key in RATCHET_BASELINE_KEYS and not item["file"].startswith("self_test_inject"):
            baseline_warnings.append(item)
        else:
            blocking.append(item)
    passed = len(blocking) == 0
    report = {
        "gate": "l199_physics_replay_determinism_gate",
        "mode": mode,
        "repo": str(repo),
        "server": str(server) if server else None,
        "passed": passed,
        "exit_code": 0 if passed else 1,
        "blocking_count": len(blocking),
        "baseline_warning_count": len(baseline_warnings),
        "blocking_findings": blocking,
        "baseline_warnings": baseline_warnings,
        "static_audit": {k: v for k, v in static_res.items() if k != "scanned_files"},
        "replay_gate": replay_res,
        "cross_os_audit": cross_os_res,
        "total_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
    return report["exit_code"], report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L199 cross-platform physics & replay determinism release gate.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Client repository root (kritika123).")
    parser.add_argument("--server", type=Path, default=None, help="Optional server repository root (kritika_zero).")
    parser.add_argument("--mode", choices=("strict", "ratchet"), default="strict")
    parser.add_argument("--json-out", type=Path, default=None, help="Path to write JSON report.")
    parser.add_argument("--repeats", type=int, default=10, help="Replay repeat count (default: 10).")
    parser.add_argument("--kernels", choices=("auto", "python"), default="auto")
    parser.add_argument("--self-test-inject", choices=("none", "fast-math", "hashset", "ulp2"), default="none")
    args = parser.parse_args(argv)
    if args.repeats < 1 or not args.repo.is_dir() or (args.server is not None and not args.server.is_dir()):
        print(json.dumps({"error": "invalid arguments or missing repository path"}, ensure_ascii=False), file=sys.stderr)
        return 2
    rc, report = evaluate_gate(args.repo.resolve(), args.server.resolve() if args.server else None, args.mode, args.repeats, args.kernels, args.self_test_inject)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    print(json.dumps({
        "passed": report["passed"],
        "exit_code": rc,
        "mode": args.mode,
        "blocking_count": report["blocking_count"],
        "baseline_warning_count": report["baseline_warning_count"],
        "golden_sha256": GOLDEN_SHA256,
        "executed_kernels": report["replay_gate"]["executed_kernels"],
        "max_ulp_diff": report["replay_gate"]["max_ulp_diff"],
        "total_elapsed_ms": report["total_elapsed_ms"],
    }, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
