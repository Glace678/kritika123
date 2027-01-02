# 【模块职责】Loop L199 统一物理与录像确定性发布门禁：收敛静态 39 项棘轮、多核 600 帧回放、主干探针、DLR1 墙钟规范化与跨 OS 契约审计。
# 【上游入口与下游输出】CLI 接收 --repo/--server-repo/--mode/--json-out/--self-test-injections，按固定顺序执行 5 大子检查并输出 JSON 与统一退出码。
# 【线程模型与不变量】全程只读审计工作树，临时编译与故障注入隔离在 TemporaryDirectory；严守双文件零冲突写锁，不改写任何存量文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅收紧不放宽 39 项基线与红灯判据；修改后运行 unittest 校验 tools/release_gates/test_l199_physics_replay_determinism_gate.py。
from __future__ import annotations

import argparse
import ast
import ctypes
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from typing import Iterable
import zlib

GOLDEN_600_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
OWNERS = (2**56 + 631, 2**55 + 932)
DUL1_MAGIC = 0x314C5544
DLR1_MAGIC = 0x31524C44
DLR1_HEADER_BYTES = 32
DLR1_RECORD_BYTES = 20
FRAME_BYTES = 304
WINDOW = 32
DT = 1.0 / 60.0
BACKEND_NAMES = ("scalar", "sse2", "avx2")

FORBIDDEN_FLAGS = (
    "-ffast-math",
    "-Ofast",
    "-march=native",
    "-fassociative-math",
    "-funsafe-math-optimizations",
)
NON_EXEMPTABLE_RULES = frozenset({"BUILD_FORBIDDEN_FLAG", "CPP_UNORDERED_ITERATION"})

HISTORICAL_BASELINE_39: frozenset[tuple[str, str]] = frozenset({
    ("engine_physics_next/camera_gallery.mk", "BUILD_MISSING_FP_CONTRACT_OFF"),
    ("engine_physics_next/motion_match.mk", "BUILD_I686_MISSING_SSE2"),
    ("engine_physics_next/prop_section.mk", "BUILD_I686_MISSING_SSE2"),
    ("engine_physics_next/surface_moments.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/cap_loops.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/manifold.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/mesh_section_policy.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/motion_math.hpp", "CPP_LONG_DOUBLE"),
    ("engine_physics_next/basic_world_cloth.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/fracture.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_basin.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_cork.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_ground.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/textile.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/ultra_common.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/world.cpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/zenith_gaze_v2.cpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("engine_physics_next/zenith_world_v2.cpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/fabric_solver.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/mesh_section_policy.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/motion_math.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/ribbon.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/rotation.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/sweep.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("physics_kernel/fluid/shallow_water.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("physics_kernel/geometry/geometry.cpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/FluidDragModel.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/KnockbackLaunchSolver.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/ServerPhysicsWorld.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/StagePreloadHintService.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/Vec.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/WaterZoneInteractionService.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/authored/ScenePhysics.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/fluid/LiveWaterPatches.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/fluid/WaterInteraction.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/geometry/Convex.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/navigation/Point2.java", "JAVA_PLATFORM_TRANSCENDENTAL"),
    ("zenith/physics/duel_recorder.hpp", "CPP_WALLCLOCK_IN_DIGEST"),
    ("server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java", "JAVA_UNORDERED_ITERATION"),
})

CPP_TRANSCENDENTAL_RE = re.compile(
    r"\bstd::(?:sin|cos|tan|asin|acos|atan|atan2|exp|exp2|expm1|log|log2|log10|log1p|pow|hypot|sinh|cosh|tanh|cbrt)\s*\("
)
JAVA_TRANSCENDENTAL_RE = re.compile(
    r"(?<!Strict)\bMath\.(?:sin|cos|tan|asin|acos|atan|atan2|exp|expm1|log|log10|log1p|pow|hypot|sinh|cosh|tanh|cbrt)\s*\("
)
NON_PROD_CPP_NAMES = frozenset({
    "camera_gallery.cpp", "camera_time.cpp", "cases.cpp", "check.cpp",
    "parity.cpp", "spark_layout.cpp", "sweep_room.cpp", "ultra_check.cpp", "wading_layout.cpp",
})
NON_PROD_CPP_TOKENS = ("_test", "_check", "_witness", "_probe", "_bench", "_regression", "_oracle")
FORBIDDEN_FLAG_RES = [(flag, re.compile(rf"(?<![\w-]){re.escape(flag)}(?![\w-])")) for flag in FORBIDDEN_FLAGS]
COMPILE_CMD_RE = re.compile(r"(?:\$\(CXX\)|(?:i686|x86_64)-w64-mingw32-g\+\+|\b(?:g\+\+|clang\+\+)\b)")
ASSIGN_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*([:?+]?=)\s*(.*)$")


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    rule_id: str
    message: str
    remediation: str

    @property
    def fingerprint(self) -> tuple[str, str]:
        return (self.file, self.rule_id)


def strip_c_like_comments_and_strings(text: str) -> str:
    pattern = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*', flags=re.DOTALL)
    return pattern.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def strip_hash_comments(text: str) -> str:
    return "\n".join(re.sub(r"#.*$", "", line) for line in text.splitlines())


def is_production_cpp(path: Path) -> bool:
    name = path.name.lower()
    if name in NON_PROD_CPP_NAMES:
        return False
    return not any(tok in name for tok in NON_PROD_CPP_TOKENS)


def _expand_make_vars(text: str, shared_vars: dict[str, str]) -> tuple[dict[str, str], list[tuple[int, str]]]:
    local_vars = dict(shared_vars)
    lines = text.splitlines()
    logical: list[tuple[int, str]] = []
    idx = 0
    while idx < len(lines):
        start_line = idx + 1
        chunk = re.sub(r"#.*$", "", lines[idx])
        while chunk.rstrip().endswith("\\") and idx + 1 < len(lines):
            idx += 1
            chunk = chunk.rstrip()[:-1] + " " + re.sub(r"#.*$", "", lines[idx]).strip()
        logical.append((start_line, chunk))
        assign = ASSIGN_RE.match(chunk)
        if assign:
            var_name, op, val = assign.groups()
            prev = local_vars.get(var_name, "")
            local_vars[var_name] = f"{prev} {val}".strip() if op == "+=" else val.strip()
        idx += 1
    return local_vars, logical


def _resolve_make_line(line: str, vars_map: dict[str, str]) -> str:
    resolved = line
    for _ in range(4):
        updated = re.sub(r"\$\(([A-Za-z_][A-Za-z0-9_]*)\)", lambda m: vars_map.get(m.group(1), m.group(0)), resolved)
        if updated == resolved:
            break
        resolved = updated
    return resolved


def scan_make_file(path: Path, rel: str, shared_vars: dict[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="ignore")
    local_vars, logical = _expand_make_vars(text, shared_vars)
    missing_fp: list[int] = []
    missing_sse2: list[int] = []
    for line_no, raw_line in logical:
        resolved = _resolve_make_line(raw_line, local_vars)
        _check_forbidden_flags(rel, line_no, raw_line, resolved, findings)
        if not COMPILE_CMD_RE.search(raw_line) or ASSIGN_RE.match(raw_line):
            continue
        if "-dumpmachine" in resolved or "--version" in resolved:
            continue
        if "-ffp-contract=off" not in resolved:
            missing_fp.append(line_no)
        if "i686-w64-mingw32-g++" in resolved and ("-msse2" not in resolved or "-mfpmath=sse" not in resolved):
            missing_sse2.append(line_no)
    if missing_fp:
        findings.append(Finding(rel, missing_fp[0], "BUILD_MISSING_FP_CONTRACT_OFF",
                                f"C++ physics compile command missing -ffp-contract=off (lines {missing_fp})",
                                "Add -ffp-contract=off -fno-fast-math -fno-associative-math."))
    if missing_sse2:
        findings.append(Finding(rel, missing_sse2[0], "BUILD_I686_MISSING_SSE2",
                                f"i686-w64-mingw32-g++ target missing -msse2 -mfpmath=sse (lines {missing_sse2})",
                                "Add -msse2 -mfpmath=sse to prevent x87 80-bit rounding drift."))
    return findings


def _check_forbidden_flags(rel: str, line_no: int, raw: str, resolved: str, out: list[Finding]) -> None:
    for flag, regex in FORBIDDEN_FLAG_RES:
        if regex.search(raw) or regex.search(resolved):
            out.append(Finding(rel, line_no, "BUILD_FORBIDDEN_FLAG",
                               f"Forbidden non-deterministic compiler flag '{flag}'",
                               f"Remove '{flag}' and enforce -ffp-contract=off -fno-fast-math."))


def scan_python_build_file(path: Path, rel: str) -> list[Finding]:
    findings: list[Finding] = []
    clean = strip_hash_comments(path.read_text(encoding="utf-8", errors="ignore"))
    for idx, line in enumerate(clean.splitlines(), 1):
        _check_forbidden_flags(rel, idx, line, line, findings)
    if re.search(r"\b(?:g\+\+|clang\+\+|mingw32-g\+\+)\b", clean) and "-ffp-contract=off" not in clean:
        findings.append(Finding(rel, 1, "BUILD_MISSING_FP_CONTRACT_OFF",
                                "Python C++ build script invokes compiler without -ffp-contract=off",
                                "Include '-ffp-contract=off' in compiler flags."))
    return findings


def scan_cpp_file(path: Path, rel: str) -> list[Finding]:
    findings: list[Finding] = []
    clean = strip_c_like_comments_and_strings(path.read_text(encoding="utf-8", errors="ignore"))
    lines = clean.splitlines()
    unordered_vars = set(re.findall(
        r"\bstd::unordered_(?:map|set)\s*<[^>]+>\s*(?:const\s+)?(?:&\s*)?([A-Za-z_]\w*)", clean
    ))
    _scan_cpp_unordered(rel, lines, unordered_vars, findings)
    if not is_production_cpp(path):
        return findings
    ld_lines = [i for i, l in enumerate(lines, 1) if re.search(r"\blong\s+double\b", l)]
    if ld_lines:
        findings.append(Finding(rel, ld_lines[0], "CPP_LONG_DOUBLE",
                                f"Platform-dependent 'long double' in production C++ (lines {ld_lines[:8]})",
                                "Replace 'long double' with IEEE-754 'double'."))
    tr_lines = [i for i, l in enumerate(lines, 1) if CPP_TRANSCENDENTAL_RE.search(l)]
    if tr_lines:
        findings.append(Finding(rel, tr_lines[0], "CPP_PLATFORM_TRANSCENDENTAL",
                                f"Platform libm transcendental call in production C++ (lines {tr_lines[:8]})",
                                "Replace std:: transcendental calls with deterministic math."))
    if (re.search(r"\b(?:steady_clock|system_clock|high_resolution_clock)\b", clean)
            and re.search(r"\bcrc(?:32)?\s*\(", clean)
            and re.search(r"\bstore\s*\([^\n;]*elapsed", clean)):
        line_no = next((i for i, l in enumerate(lines, 1) if "elapsed" in l and "store(" in l), 1)
        findings.append(Finding(rel, line_no, "CPP_WALLCLOCK_IN_DIGEST",
                                "Host wall-clock elapsed bytes written into CRC32-sealed packet record",
                                "Exclude host wall-clock timing bytes from deterministic replay CRC32."))
    return findings


def _scan_cpp_unordered(rel: str, lines: list[str], unordered_vars: set[str], out: list[Finding]) -> None:
    for idx, line in enumerate(lines, 1):
        for var in sorted(unordered_vars):
            pat = rf"\bfor\s*\([^:]*:\s*{re.escape(var)}\b|\b{re.escape(var)}\.(?:begin|cbegin)\s*\("
            if re.search(pat, line):
                out.append(Finding(rel, idx, "CPP_UNORDERED_ITERATION",
                                   f"Unordered hash container '{var}' iterated in C++ physics source",
                                   "Use std::map/set or sort keys deterministically before iteration."))
                return


def _extract_brace_block(text: str, start_pos: int) -> str:
    open_idx = text.find("{", start_pos)
    if open_idx == -1:
        end_semi = text.find(";", start_pos)
        return text[start_pos : end_semi + 1] if end_semi != -1 else ""
    depth = 0
    for pos in range(open_idx, len(text)):
        ch = text[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if depth == 0:
            return text[open_idx : pos + 1]
    return text[open_idx:]


def _is_order_independent_java_loop(body: str, hash_vars: set[str]) -> bool:
    if re.search(r"\.(?:add|addAll|append|write|set|offer|push)\s*\(|[+\-*]=", body):
        return False
    put_targets = re.findall(r"\b([A-Za-z_]\w*)\.put\s*\(", body)
    if put_targets and all(t in hash_vars for t in put_targets):
        return True
    if re.search(r"\.put\s*\(", body):
        return False
    return bool(re.search(r"\.contains\s*\(|\brequire\s*\(|\breturn\s+(?:null|false|true)\b|\bthrow\b", body))


def scan_java_file(path: Path, rel: str, check_transcendental: bool) -> list[Finding]:
    findings: list[Finding] = []
    clean = strip_c_like_comments_and_strings(path.read_text(encoding="utf-8", errors="ignore"))
    lines = clean.splitlines()
    hash_vars = set(re.findall(
        r"\b([A-Za-z_]\w*)\s*=\s*(?:new\s+Hash(?:Map|Set)\b|Hash(?:Map|Set)\.newHash(?:Map|Set)\b)", clean
    ))
    hit_line = _find_java_unordered_line(clean, hash_vars)
    if hit_line is not None:
        findings.append(Finding(rel, hit_line, "JAVA_UNORDERED_ITERATION",
                                "Iteration over unordered HashMap/HashSet affects output or accumulation order",
                                "Use LinkedHashMap/LinkedHashSet or sort keys deterministically."))
    if check_transcendental:
        tr_lines = [i for i, l in enumerate(lines, 1) if JAVA_TRANSCENDENTAL_RE.search(l)]
        if tr_lines:
            findings.append(Finding(rel, tr_lines[0], "JAVA_PLATFORM_TRANSCENDENTAL",
                                    f"Platform java.lang.Math transcendental call (lines {tr_lines[:8]})",
                                    "Use java.lang.StrictMath instead of java.lang.Math."))
    return findings


def _find_java_unordered_line(clean: str, hash_vars: set[str]) -> int | None:
    hit_line: int | None = None
    for var in sorted(hash_vars):
        loop_re = re.compile(
            rf"\bfor\s*\([^)]*:\s*(?:[A-Za-z_]\w*\.)*{re.escape(var)}(?:\.(?:keySet|entrySet|values)\s*\(\s*\))?\s*\)"
            rf"|\b(?:[A-Za-z_]\w*\.)*{re.escape(var)}(?:\.(?:keySet|entrySet|values)\s*\(\s*\))?\.(?:forEach|iterator)\s*\("
        )
        for match in loop_re.finditer(clean):
            body = _java_loop_body(clean, match)
            if _is_order_independent_java_loop(body, hash_vars):
                continue
            line_no = clean[: match.start()].count("\n") + 1
            if hit_line is None or line_no < hit_line:
                hit_line = line_no
    return hit_line


def _java_loop_body(clean: str, match: re.Match[str]) -> str:
    if ".forEach" in match.group(0):
        end_semi = clean.find(";", match.end())
        return clean[match.end() : end_semi + 1] if end_semi != -1 else ""
    return _extract_brace_block(clean, match.end())


def _scan_repo_build_files(repo: Path, findings: list[Finding]) -> int:
    scanned = 0
    epn = repo / "engine_physics_next"
    shared_vars: dict[str, str] = {}
    if epn.is_dir():
        makefile = epn / "Makefile"
        if makefile.is_file():
            shared_vars, _ = _expand_make_vars(makefile.read_text(encoding="utf-8", errors="ignore"), {})
            findings.extend(scan_make_file(makefile, "engine_physics_next/Makefile", {}))
            scanned += 1
        for mk in sorted(epn.glob("*.mk")):
            findings.extend(scan_make_file(mk, mk.relative_to(repo).as_posix(), shared_vars))
            scanned += 1
        for sh in sorted(epn.glob("*.sh")):
            findings.extend(scan_make_file(sh, sh.relative_to(repo).as_posix(), {}))
            scanned += 1
    win_build = repo / "tools" / "win22_native_build.py"
    if win_build.is_file():
        findings.extend(scan_python_build_file(win_build, "tools/win22_native_build.py"))
        scanned += 1
    return scanned


def run_static_audit(
    repo: Path,
    server_repo: Path | None = None,
    mode: str = "ratchet",
    baseline: Iterable[tuple[str, str]] = HISTORICAL_BASELINE_39,
) -> dict:
    findings: list[Finding] = []
    repo = repo.resolve()
    scanned = _scan_repo_build_files(repo, findings)
    for sub in ("engine_physics_next", "zenith/physics"):
        scanned += _scan_cpp_tree(repo / sub, repo, findings)
    for sub in ("tools/zenith_physics_tests", "engine_physics_next"):
        scanned += _scan_java_dir(repo / sub, repo, findings, check_transcendental=False, recursive=False)
    if server_repo is not None:
        srv = server_repo.resolve()
        scanned += _scan_cpp_tree(srv / "physics_kernel", srv, findings)
        scanned += _scan_java_dir(srv / "server-source/src/main/java/org/jfzr/physics", srv, findings, True, True)
    findings.sort(key=lambda f: (f.file, f.line, f.rule_id))
    return _classify_static_findings(findings, scanned, mode, set(baseline))


def _scan_cpp_tree(directory: Path, root: Path, findings: list[Finding]) -> int:
    if not directory.is_dir():
        return 0
    count = 0
    for p in sorted(directory.rglob("*")):
        if p.is_file() and p.suffix in (".hpp", ".h", ".cpp"):
            findings.extend(scan_cpp_file(p, p.relative_to(root).as_posix()))
            count += 1
    return count


def _scan_java_dir(directory: Path, root: Path, findings: list[Finding], check_transcendental: bool, recursive: bool) -> int:
    if not directory.is_dir():
        return 0
    count = 0
    paths = sorted(directory.rglob("*.java")) if recursive else sorted(directory.glob("*.java"))
    for p in paths:
        if p.is_file():
            findings.extend(scan_java_file(p, p.relative_to(root).as_posix(), check_transcendental))
            count += 1
    return count


def _classify_static_findings(
    findings: list[Finding], scanned: int, mode: str, baseline_set: set[tuple[str, str]]
) -> dict:
    blocking: list[Finding] = []
    warnings: list[Finding] = []
    for item in findings:
        if mode == "strict" or item.rule_id in NON_EXEMPTABLE_RULES or item.fingerprint not in baseline_set:
            blocking.append(item)
        else:
            warnings.append(item)
    ok = len(blocking) == 0
    return {
        "ok": ok,
        "status": "PASS" if ok else "RED_LIGHT",
        "mode": mode,
        "scanned_files": scanned,
        "total_findings": len(findings),
        "blocking_count": len(blocking),
        "baseline_warning_count": len(warnings),
        "baseline_total": len(baseline_set),
        "blocking": [asdict(f) for f in blocking],
        "warnings": [asdict(f) for f in warnings],
    }


# ---------------- Module 2: 600-Frame 10-Run Cross-Kernel Replay ----------------

def pack_controls(x: int, z: int, buttons: int, rtt_ms: int, interp_ms: int) -> int:
    px = 2 if x == -1 else x
    pz = 2 if z == -1 else z
    return px | (pz << 2) | (buttons << 4) | (rtt_ms << 8) | (interp_ms << 19)


def canonical_longer_frames() -> list[tuple[int, int]]:
    rng = random.Random(632615)
    frames: list[tuple[int, int]] = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else rng.randint(-1, 1)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = 8 if tick == 74 else 0
        if tick == 94:
            right = 2
        elif tick == 116:
            right = 4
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


def _nudge_ulp(value: float, ulps: int) -> float:
    if ulps == 0:
        return value
    target = math.inf if ulps > 0 else -math.inf
    out = value
    for _ in range(abs(ulps)):
        out = math.nextafter(out, target)
    return out


def ulp_distance(a: float, b: float) -> int:
    if math.isnan(a) or math.isnan(b):
        return 1 << 62
    if a == b:
        return 0
    ia = struct.unpack("<q", struct.pack("<d", a))[0]
    ib = struct.unpack("<q", struct.pack("<d", b))[0]
    ia = (1 << 63) - ia if ia < 0 else ia
    ib = (1 << 63) - ib if ib < 0 else ib
    return abs(ia - ib)


def max_stream_ulp_diff(raw_a: bytes, raw_b: bytes) -> int:
    if len(raw_a) != len(raw_b) or len(raw_a) % FRAME_BYTES != 0:
        return 1 << 62
    worst = 0
    for off in range(0, len(raw_a), FRAME_BYTES):
        for seat_off in (48, 176):
            fa = struct.unpack_from("<6d", raw_a, off + seat_off + 8)
            fb = struct.unpack_from("<6d", raw_b, off + seat_off + 8)
            for va, vb in zip(fa, fb, strict=True):
                worst = max(worst, ulp_distance(va, vb))
    return worst


class _Actor:
    __slots__ = ("uid", "x", "z", "y", "vx", "vz", "vy", "s")

    def __init__(self, uid: int = 0, x: float = 0.0) -> None:
        self.uid = uid
        self.x, self.z, self.y = x, 0.0, 0.0
        self.vx, self.vz, self.vy = 0.0, 0.0, 0.0
        self.s = [10000, 100] + [0] * 16

    def clone(self) -> "_Actor":
        c = _Actor.__new__(_Actor)
        c.uid, c.x, c.z, c.y = self.uid, self.x, self.z, self.y
        c.vx, c.vz, c.vy = self.vx, self.vz, self.vy
        c.s = self.s.copy()
        return c


def _contact_sweep(rn: float, ra: float, relax: float, mu: float) -> tuple[float, float]:
    slip = math.sqrt(ra * ra)
    tn = -(relax * (rn + mu * slip))
    ta = -(relax * ra)
    tang = math.sqrt(ta * ta)
    if tang <= mu * tn:
        return tn, ta
    if mu * tang <= -tn:
        return 0.0, 0.0
    comp = (tn + mu * tang) / (1.0 + mu * mu)
    return comp, (mu * comp / tang) * ta


def _overlap(s_l: _Actor, s_r: _Actor, e_l: _Actor, e_r: _Actor) -> bool:
    h = s_r.y - s_l.y
    dh = (e_r.y - e_l.y) - h
    lo, hi = 0.0, 1.0
    if dh != 0.0:
        ent, lv = (-1.4 - h) / dh, (1.4 - h) / dh
        lo, hi = max(lo, min(ent, lv)), min(hi, max(ent, lv))
        if lo > hi:
            return False
    elif abs(h) > 1.4:
        return False
    x, z = s_r.x - s_l.x, s_r.z - s_l.z
    dx, dz = (e_r.x - e_l.x) - x, (e_r.z - e_l.z) - z
    spd = dx * dx + dz * dz
    at = min(hi, max(lo, -(x * dx + z * dz) / spd if spd > 0.0 else lo))
    x += at * dx
    z += at * dz
    return x * x + z * z <= 1.8 * 1.8


def _can_escape(act: _Actor) -> bool:
    s = act.s
    return bool(((s[17] >> 4) & 8) and s[12] >= 28 and s[14] < 2 and s[13] == 0 and (s[10] > 2800 or s[9] > 10))


def _apply_escape(left: _Actor, right: _Actor, esc_l: bool, esc_r: bool, cnt: list[int]) -> None:
    for act, used, rx in ((left, esc_l, -2.0), (right, esc_r, 2.0)):
        act.x, act.y, act.z, act.vx, act.vy, act.vz = rx, 0.0, 0.0, 0.0, 0.0, 0.0
        for k in (6, 9, 11, 10, 3, 4, 5):
            act.s[k] = 0
        if used:
            act.s[12], act.s[14], act.s[13], act.s[15] = 0, act.s[14] + 1, 2700, 16
            cnt[6] += 1


def _tick_actor_actions(act: _Actor, cnt: list[int]) -> None:
    s = act.s
    if s[6] > 0:
        s[15] |= 1
        s[6] -= 1
        cnt[5] += 1
        return
    s[2] += 1
    s[5] = 0
    s[1] = min(100, s[1] + 1)
    for k in (3, 4, 7, 8, 13):
        s[k] = max(0, s[k] - 1)
    if s[11] > 0:
        s[11] -= 1
        if s[11] == 0:
            s[9] = s[10] = 0
    btn = s[17] >> 4
    if s[8] == 0 and (btn & 6):
        s[3 if (btn & 2) else 4] = 5 if (btn & 2) else 3
        s[8] = 24
    if s[3] == 0 and s[4] == 0 and (btn & 1) and s[7] == 0 and s[1] >= 10:
        s[15] |= 2
        s[7], s[5], s[1] = 8, 1, s[1] - 10
        cnt[2] += 1


def _move_actor(act: _Actor) -> None:
    if act.s[15] & 1:
        return
    w = act.s[17]
    ax = -1 if (w & 3) == 2 else (w & 3)
    az = -1 if ((w >> 2) & 3) == 2 else ((w >> 2) & 3)
    sc = 0.7071067811865476 if (ax != 0 and az != 0) else 1.0
    sp = 9.0 if act.s[3] > 0 else 0.45
    rt = 0.0 if act.s[3] > 0 else 0.93
    act.vx = rt * act.vx + ax * sc * sp
    act.vz = rt * act.vz + az * sc * sp
    act.vy -= 9.80665 * DT
    act.y += act.vy * DT
    if act.y < 0.0:
        act.y = act.vy = 0.0
    act.x += act.vx * DT
    act.z += act.vz * DT


def _bound_actor(a: _Actor, cnt: list[int]) -> bool:
    cl = False
    if abs(a.x) > 12.0:
        a.x, a.vx = (12.0 if a.x > 0.0 else -12.0), 0.0
        cnt[8] += 1
        cl = True
    if abs(a.z) > 12.0:
        a.z, a.vz = (12.0 if a.z > 0.0 else -12.0), 0.0
        cnt[8] += 1
        cl = True
    return cl


def _fallback_normal_x(left: _Actor, right: _Actor, hl: bool, hr: bool) -> float:
    if hl:
        return -1.0 if right.x + 0.76 > 12.0 else 1.0
    if hr:
        return -1.0 if left.x - 0.76 < -12.0 else 1.0
    return -1.0 if left.x + 0.76 > 12.0 else 1.0


def _resolve_contact(left: _Actor, right: _Actor, cnt: list[int]) -> None:
    hl, hr = bool(left.s[15] & 1), bool(right.s[15] & 1)
    if (hl and hr) or abs(left.y - right.y) > 1.0:
        return
    dx, dz = right.x - left.x, right.z - left.z
    sq = dx * dx + dz * dz
    if sq >= 0.76 * 0.76:
        return
    dist = math.sqrt(sq)
    nx = dx / dist if dist > 0.0 else _fallback_normal_x(left, right, hl, hr)
    nz = dz / dist if dist > 0.0 else 0.0
    mass = 1.0 if (hl or hr) else 0.5
    push = (0.76 - dist) * mass
    cnt[0] += 1
    if not hl:
        left.x -= nx * push
        left.z -= nz * push
    if not hr:
        right.x += nx * push
        right.z += nz * push
    dvx = (0.0 if hr else right.vx) - (0.0 if hl else left.vx)
    dvz = (0.0 if hr else right.vz) - (0.0 if hl else left.vz)
    dn, da = _contact_sweep(dvx * nx + dvz * nz, dvz * nx - dvx * nz, mass, 0.42)
    if dn != 0.0 or da != 0.0:
        px, pz = dn * nx - da * nz, dn * nz + da * nx
        if not hl:
            left.vx -= px
            left.vz -= pz
        if not hr:
            right.vx += px
            right.vz += pz
        if da != 0.0:
            cnt[1] += 1


def _resolve_wall_pin(left: _Actor, right: _Actor, ca: bool, cb: bool, cnt: list[int]) -> None:
    hl, hr = bool(left.s[15] & 1), bool(right.s[15] & 1)
    if not (ca or cb) or (hl and hr) or abs(left.y - right.y) > 1.0:
        return
    dx, dz = right.x - left.x, right.z - left.z
    sq = dx * dx + dz * dz
    if sq < 0.76 * 0.76:
        dist = math.sqrt(sq)
        nx = dx / dist if dist > 0.0 else _fallback_normal_x(left, right, hl, hr)
        nz = dz / dist if dist > 0.0 else 0.0
        move_right = hl or (ca and not cb and not hr)
        mover, anchor, ux, uz = (right, left, nx, nz) if move_right else (left, right, -nx, -nz)
        ux = -ux if abs(anchor.x + ux * 0.76) > 12.0 else ux
        uz = -uz if abs(anchor.z + uz * 0.76) > 12.0 else uz
        mover.x, mover.z = anchor.x + ux * 0.76, anchor.z + uz * 0.76
    _bound_actor(left, cnt)
    _bound_actor(right, cnt)


def _score_hits(
    ring: list[tuple[int, list[int], _Actor, _Actor]],
    cur: int, left: _Actor, right: _Actor, cnt: list[int],
) -> None:
    hits: list[bool] = []
    for is_left in (True, False):
        src, tgt = (left, right) if is_left else (right, left)
        if not (src.s[15] & 2):
            hits.append(False)
            continue
        matched, prot = _trace_strike(ring, cur, cur - src.s[16], is_left, cnt)
        if matched and prot:
            tgt.s[15] |= 4
            cnt[4] += 1
        hits.append(matched and not prot)
    for hit, src, tgt in ((hits[0], left, right), (hits[1], right, left)):
        if hit:
            _apply_damage(src, tgt, cnt)


def _trace_strike(
    ring: list[tuple[int, list[int], _Actor, _Actor]],
    cur: int, start: int, is_left: bool, cnt: list[int],
) -> tuple[bool, bool]:
    matched = prot = False
    at = cur
    while True:
        _, _, nl, nr = ring[at & 31]
        if (nl.s[15] | nr.s[15]) & 16:
            break
        opp = nr if is_left else nl
        prot |= (opp.s[3] != 0 or opp.s[4] != 0)
        _, _, prl, prr = ring[(at - 1) & 31] if at > start else (0, cnt, nl, nr)
        matched |= _overlap(prl, prr, nl, nr)
        if at == start:
            break
        at -= 1
    return matched, prot


def _apply_damage(src: _Actor, tgt: _Actor, cnt: list[int]) -> None:
    d = tgt.s
    lost = min(d[0], min(600, 3500 - d[10]))
    if lost < 600 and d[0] >= 600:
        d[15] |= 32
        cnt[7] += 1
    if lost <= 0:
        return
    src.s[15] |= 8
    src.s[6] = max(3, src.s[6])
    d[6] = max(5, d[6])
    d[0] -= lost
    d[10] += lost
    d[9] += 1
    d[11] = 45
    d[12] = min(28, d[12] + (lost * 100) // 10000 + (1 if tgt.y > 0.0 else 0))
    if d[5] == 0 and not (d[15] & 1):
        tgt.vy = 2.4
    cnt[3] += 1


def run_python_duel(frames: list[tuple[int, int]], step_ulp_offset: int = 0) -> bytes:
    ring: list[tuple[int, list[int], _Actor, _Actor]] = [
        (0, [0] * 9, _Actor(OWNERS[0], -0.65), _Actor(OWNERS[1], 0.65)) for _ in range(WINDOW)
    ]
    cur = 0
    out = bytearray(len(frames) * FRAME_BYTES)
    pack_hdr = struct.Struct("<IQ9I").pack_into
    pack_act = struct.Struct("<Q6d18I").pack_into
    for idx, (wa, wb) in enumerate(frames):
        _, pc, pl, pr = ring[cur & 31]
        cur += 1
        cnt, left, right = pc.copy(), pl.clone(), pr.clone()
        for act, word in ((left, wa), (right, wb)):
            act.s[17], act.s[15] = word, 0
            lag = (((word >> 8) & 2047) + 2 * (word >> 19)) * 60 // 2000
            act.s[16] = min(cur, min(9, lag))
        ring[cur & 31] = (cur, cnt, left, right)
        if left.s[0] != 0 and right.s[0] != 0:
            _step_duel_tick(ring, cur, left, right, cnt, step_ulp_offset)
        off = idx * FRAME_BYTES
        pack_hdr(out, off, DUL1_MAGIC, cur, *cnt)
        pack_act(out, off + 48, left.uid, left.x, left.z, left.y, left.vx, left.vz, left.vy, *(v & 0xFFFFFFFF for v in left.s))
        pack_act(out, off + 176, right.uid, right.x, right.z, right.y, right.vx, right.vz, right.vy, *(v & 0xFFFFFFFF for v in right.s))
    return bytes(out)


def _step_duel_tick(
    ring: list[tuple[int, list[int], _Actor, _Actor]],
    cur: int, left: _Actor, right: _Actor, cnt: list[int], step_ulp_offset: int,
) -> None:
    esc_l, esc_r = _can_escape(left), _can_escape(right)
    if esc_l or esc_r:
        _apply_escape(left, right, esc_l, esc_r, cnt)
        return
    _tick_actor_actions(left, cnt)
    _tick_actor_actions(right, cnt)
    _move_actor(left)
    _move_actor(right)
    if step_ulp_offset:
        left.x = _nudge_ulp(left.x, step_ulp_offset)
    _bound_actor(left, cnt)
    _bound_actor(right, cnt)
    _resolve_contact(left, right, cnt)
    ca, cb = _bound_actor(left, cnt), _bound_actor(right, cnt)
    _resolve_wall_pin(left, right, ca, cb, cnt)
    _score_hits(ring, cur, left, right, cnt)


def _compile_isolated_duel_lib(repo: Path, work_dir: Path) -> tuple[ctypes.CDLL | None, dict]:
    gpp = shutil.which("g++")
    bridge = repo / "engine_physics_next/zenith_bridge.cpp"
    arena = repo / "engine_physics_next/zenith_arena.cpp"
    if not gpp:
        return None, {"compiled": False, "reason": "g++ not found"}
    if not (bridge.is_file() and arena.is_file()):
        return None, {"compiled": False, "reason": "zenith_bridge.cpp or zenith_arena.cpp missing"}
    lib_path = work_dir / "libkpu_duel_isolated.so"
    cmd = [
        gpp, "-std=c++20", "-O2", "-shared", "-fPIC",
        "-ffp-contract=off", "-fno-fast-math", "-fno-associative-math",
        str(bridge), str(arena), "-o", str(lib_path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        return None, {"compiled": False, "reason": proc.stderr.strip()[:400]}
    lib = ctypes.CDLL(str(lib_path))
    _bind_duel_lib(lib)
    return lib, {"compiled": True, "compiler": gpp, "sources": ["zenith_bridge.cpp", "zenith_arena.cpp"]}


def _bind_duel_lib(lib: ctypes.CDLL) -> None:
    lib.kpu_duel_backends.restype = ctypes.c_uint32
    lib.kpu_duel_create.argtypes = [ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32]
    lib.kpu_duel_create.restype = ctypes.c_void_p
    lib.kpu_duel_step.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    lib.kpu_duel_step.restype = ctypes.c_int
    lib.kpu_duel_history.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_uint32]
    lib.kpu_duel_history.restype = ctypes.c_uint32
    lib.kpu_duel_record.argtypes = [ctypes.c_void_p]
    lib.kpu_duel_record.restype = ctypes.c_int
    lib.kpu_duel_clip.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    lib.kpu_duel_clip.restype = ctypes.c_uint32
    lib.kpu_duel_play.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    lib.kpu_duel_play.restype = ctypes.c_uint32
    lib.kpu_duel_release.argtypes = [ctypes.c_void_p]


def _run_native_duel_window(lib: ctypes.CDLL, mode: int, frames: list[tuple[int, int]], record: bool = False) -> tuple[bytes, bytes]:
    handle = lib.kpu_duel_create(OWNERS[0], OWNERS[1], mode)
    if not handle:
        raise RuntimeError(f"kpu_duel_create failed for mode={mode}")
    try:
        return _step_native_duel(lib, handle, frames, record)
    finally:
        lib.kpu_duel_release(handle)


def _step_native_duel(lib: ctypes.CDLL, handle: int, frames: list[tuple[int, int]], record: bool) -> tuple[bytes, bytes]:
    if record and not lib.kpu_duel_record(handle):
        raise RuntimeError("kpu_duel_record failed")
    start_tick = len(frames) - 600 + 1
    win = bytearray(600 * FRAME_BYTES)
    buf = (ctypes.c_uint8 * FRAME_BYTES)()
    for tick, (wa, wb) in enumerate(frames, 1):
        if not lib.kpu_duel_step(handle, wa, wb):
            raise RuntimeError(f"kpu_duel_step failed at tick {tick}")
        if tick < start_tick:
            continue
        if lib.kpu_duel_history(handle, tick, buf, FRAME_BYTES) != FRAME_BYTES:
            raise RuntimeError(f"kpu_duel_history failed at tick {tick}")
        off = (tick - start_tick) * FRAME_BYTES
        win[off : off + FRAME_BYTES] = bytes(buf)
    clip_bytes = b""
    if record:
        cbuf = (ctypes.c_uint8 * 262144)()
        got = lib.kpu_duel_clip(handle, 600, cbuf, 262144)
        clip_bytes = bytes(cbuf[:got])
    return bytes(win), clip_bytes


def _run_java_kernel(repo: Path, server_repo: Path | None, input_blob: bytes, work_dir: Path) -> bytes | None:
    if server_repo is None or not shutil.which("javac") or not shutil.which("java"):
        return None
    oracle = repo / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    pkg = server_repo / "server-source/src/main/java/org/jfzr/pvp/arena"
    sources = [pkg / f"{n}.java" for n in ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")] + [oracle]
    if not all(p.is_file() for p in sources):
        return None
    classes = work_dir / "java_classes"
    classes.mkdir(exist_ok=True)
    inp_file = work_dir / "duel_in.bin"
    out_file = work_dir / "duel_out.bin"
    inp_file.write_bytes(input_blob)
    subprocess.run(
        ["javac", "-J-Xmx512m", "-encoding", "UTF-8", "-d", str(classes), *(str(s) for s in sources)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["java", "-Xmx512m", "-cp", str(classes), "PracticeRecordingOracle", str(inp_file), str(out_file)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return out_file.read_bytes()[-600 * FRAME_BYTES :]


def run_replay_verification(
    repo: Path,
    server_repo: Path | None,
    runs: int,
    step_ulp_offset: int,
    native_lib: ctypes.CDLL | None,
    work_dir: Path,
) -> dict:
    frames = canonical_longer_frames()
    py_ref = run_python_duel(frames, step_ulp_offset=0)[-600 * FRAME_BYTES :]
    py_digests: list[str] = []
    py_run = py_ref
    for _ in range(runs):
        py_run = run_python_duel(frames, step_ulp_offset)[-600 * FRAME_BYTES :]
        py_digests.append(hashlib.sha256(py_run).hexdigest())
    py_sha = py_digests[0]
    ulp_vs_ref = max_stream_ulp_diff(py_ref, py_run)
    kernels: dict[str, dict] = {
        "python_ieee754": {
            "sha256": py_sha, "runs": len(py_digests), "unique_digests": len(set(py_digests)),
            "max_ulp_vs_ref": ulp_vs_ref, "golden_match": all(d == GOLDEN_600_SHA256 for d in py_digests),
        },
    }
    if native_lib is not None:
        _run_cpp_backends(native_lib, frames, runs, py_run, kernels)
    input_blob = struct.pack("<2Q", *OWNERS) + b"".join(struct.pack("<2I", a, b) for a, b in frames)
    java_win = _run_java_kernel(repo, server_repo, input_blob, work_dir)
    if java_win is not None:
        j_sha = hashlib.sha256(java_win).hexdigest()
        kernels["java_oracle"] = {
            "sha256": j_sha, "runs": 1, "unique_digests": 1,
            "max_ulp_vs_ref": max_stream_ulp_diff(py_run, java_win),
            "golden_match": j_sha == GOLDEN_600_SHA256,
        }
    return _summarize_replay(kernels, runs, ulp_vs_ref, py_sha)


def _run_cpp_backends(
    lib: ctypes.CDLL, frames: list[tuple[int, int]], runs: int, py_run: bytes, kernels: dict[str, dict]
) -> None:
    mask = lib.kpu_duel_backends()
    for mode, name in enumerate(BACKEND_NAMES):
        if not (mask & (1 << mode)):
            continue
        digests: list[str] = []
        last_win = b""
        for _ in range(runs):
            last_win, _ = _run_native_duel_window(lib, mode, frames, record=False)
            digests.append(hashlib.sha256(last_win).hexdigest())
        kernels[f"cpp_{name}"] = {
            "sha256": digests[0], "runs": len(digests), "unique_digests": len(set(digests)),
            "max_ulp_vs_ref": max_stream_ulp_diff(py_run, last_win),
            "golden_match": all(d == GOLDEN_600_SHA256 for d in digests),
        }


def _summarize_replay(kernels: dict[str, dict], runs: int, ulp_vs_ref: int, py_sha: str) -> dict:
    failures: list[dict] = []
    if ulp_vs_ref > 1:
        failures.append({"rule_id": "REPLAY_ULP_DRIFT", "message": f"Step drift exceeded 1 ULP: max_ulp={ulp_vs_ref}"})
    for name, info in kernels.items():
        if info["unique_digests"] != 1:
            failures.append({"rule_id": "REPLAY_NONDETERMINISTIC_RUNS", "message": f"Kernel '{name}' varied across runs"})
        if not info["golden_match"]:
            failures.append({"rule_id": "REPLAY_HASH_MISMATCH",
                             "message": f"Kernel '{name}' SHA-256={info['sha256']} != golden {GOLDEN_600_SHA256}"})
    ok = not failures
    return {
        "ok": ok, "status": "PASS" if ok else "RED_LIGHT",
        "runs": runs, "golden_sha256": GOLDEN_600_SHA256,
        "python_sha256": py_sha, "kernels": kernels, "failures": failures,
    }


# ---------------- Module 3: Trunk Build & Java Oracle Breakage Probe ----------------

def run_trunk_health_probe(repo: Path, isolated_build: dict) -> dict:
    issues: list[dict] = []
    _probe_sweep_hpp(repo, issues)
    _probe_authored_scene(repo, issues)
    _probe_java_oracle_lists(repo, issues)
    ok = len(issues) == 0
    return {
        "ok": ok,
        "status": "PASS" if ok else "RED_LIGHT",
        "issue_count": len(issues),
        "issues": issues,
        "isolated_native_build": isolated_build,
    }


def _probe_sweep_hpp(repo: Path, issues: list[dict]) -> None:
    path = repo / "zenith/physics/sweep.hpp"
    if not path.is_file():
        return
    clean = strip_c_like_comments_and_strings(path.read_text(encoding="utf-8", errors="ignore"))
    redecl = len(re.findall(r"\bconst\s+double\s+armA\s*=\s*spinArm\s*\(", clean)) >= 2
    unused_eps = bool(re.search(r"\bconst\s+double\s+epsilon\s*=\s*sweepEpsilon\s*\(", clean))
    double_step = "advanceSweepStep(" in clean and "normalClosure(" in clean
    if redecl or unused_eps or double_step:
        details = [k for k, v in (("redeclared armA/armB/hasSpin", redecl),
                                  ("unused epsilon", unused_eps), ("double-step after advanceSweepStep", double_step)) if v]
        issues.append({
            "rule_id": "TRUNK_SWEEP_HPP_BROKEN", "file": "zenith/physics/sweep.hpp",
            "message": f"Trunk build breakage in sweep.hpp: {', '.join(details)}",
        })


def _probe_authored_scene(repo: Path, issues: list[dict]) -> None:
    path = repo / "engine_physics_next/kpu_authored_scene_v1.cpp"
    if not path.is_file():
        return
    clean = strip_c_like_comments_and_strings(path.read_text(encoding="utf-8", errors="ignore"))
    imbalanced = clean.count("{") != clean.count("}")
    nested_include = False
    depth = 0
    for line in clean.splitlines():
        if re.match(r"^\s*#\s*include\s+<type_traits>", line) and depth > 0:
            nested_include = True
        depth += line.count("{") - line.count("}")
    if imbalanced or nested_include:
        issues.append({
            "rule_id": "TRUNK_AUTHORED_SCENE_BROKEN", "file": "engine_physics_next/kpu_authored_scene_v1.cpp",
            "message": f"Broken namespace/braces in kpu_authored_scene_v1.cpp (nested_include={nested_include}, imbalanced={imbalanced})",
        })


def _probe_java_oracle_lists(repo: Path, issues: list[dict]) -> None:
    arena_py = repo / "tools/zenith_physics_tests/arena_check.py"
    if arena_py.is_file():
        text = arena_py.read_text(encoding="utf-8", errors="ignore")
        if "DuelTimeline" in text and "PracticeStyle" not in text:
            issues.append({
                "rule_id": "TRUNK_JAVA_ORACLE_MISSING_PRACTICE_STYLE",
                "file": "tools/zenith_physics_tests/arena_check.py",
                "message": "java_files() in arena_check.py (shared by replay_check.py) omits PracticeStyle.java",
            })
    replay_py = repo / "tools/zenith_physics_tests/replay_check.py"
    if replay_py.is_file():
        text = replay_py.read_text(encoding="utf-8", errors="ignore")
        if "DuelTimeline" in text and "PracticeStyle" not in text and "from arena_check import java_files" not in text:
            issues.append({
                "rule_id": "TRUNK_REPLAY_CHECK_MISSING_PRACTICE_STYLE",
                "file": "tools/zenith_physics_tests/replay_check.py",
                "message": "replay_check.py Java source list omits PracticeStyle.java",
            })


# ---------------- Module 4: DLR1 Little-Endian & Wall-Clock Canonicalization ----------------

def canonicalize_dlr1(raw: bytes) -> dict:
    if len(raw) < DLR1_HEADER_BYTES:
        raise ValueError("DLR1 payload shorter than 32-byte header")
    magic, total_bytes, last, count, base, history, warm, raw_crc = struct.unpack_from("<8I", raw, 0)
    if magic != DLR1_MAGIC:
        raise ValueError(f"Invalid DLR1 magic: 0x{magic:08x}")
    expected_bytes = DLR1_HEADER_BYTES + history * FRAME_BYTES + (count + warm) * DLR1_RECORD_BYTES
    if total_bytes != len(raw) or expected_bytes != len(raw):
        raise ValueError(f"DLR1 size mismatch: header={total_bytes}, expected={expected_bytes}, actual={len(raw)}")
    computed_raw_crc = zlib.crc32(raw[DLR1_HEADER_BYTES:], zlib.crc32(raw[:28])) & 0xFFFFFFFF
    if raw_crc != computed_raw_crc:
        raise ValueError(f"DLR1 raw CRC32 mismatch: header=0x{raw_crc:08x}, computed=0x{computed_raw_crc:08x}")
    masked = bytearray(raw)
    rec_start = DLR1_HEADER_BYTES + history * FRAME_BYTES
    nonzero_wallclock_records = 0
    for idx in range(count + warm):
        wc_off = rec_start + idx * DLR1_RECORD_BYTES + 12
        if any(masked[wc_off : wc_off + 8]):
            nonzero_wallclock_records += 1
            masked[wc_off : wc_off + 8] = b"\x00" * 8
    canonical_crc = zlib.crc32(masked[DLR1_HEADER_BYTES:], zlib.crc32(masked[:28])) & 0xFFFFFFFF
    struct.pack_into("<I", masked, 28, canonical_crc)
    return {
        "bytes": total_bytes, "last": last, "count": count, "base": base,
        "history": history, "warm": warm,
        "raw_crc32": f"0x{raw_crc:08x}",
        "canonical_crc32": f"0x{canonical_crc:08x}",
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "canonical_sha256": hashlib.sha256(masked).hexdigest(),
        "nonzero_wallclock_records": nonzero_wallclock_records,
        "wallclock_contaminated": nonzero_wallclock_records > 0,
    }


def compare_dlr1_recordings(clip_a: bytes, clip_b: bytes) -> dict:
    info_a = canonicalize_dlr1(clip_a)
    info_b = canonicalize_dlr1(clip_b)
    canonical_equal = (
        info_a["canonical_sha256"] == info_b["canonical_sha256"]
        and info_a["canonical_crc32"] == info_b["canonical_crc32"]
    )
    raw_equal = clip_a == clip_b
    wallclock_red_light = (
        info_a["wallclock_contaminated"] or info_b["wallclock_contaminated"] or not raw_equal
    )
    return {
        "canonical_equal": canonical_equal,
        "raw_equal": raw_equal,
        "wallclock_red_light": wallclock_red_light,
        "clip_a": info_a,
        "clip_b": info_b,
    }


def run_dlr1_wallclock_audit(repo: Path, native_lib: ctypes.CDLL | None) -> dict:
    diagnostics: list[str] = []
    static_info = _audit_dlr1_headers(repo, diagnostics)
    dynamic_info: dict = {"executed": False}
    if native_lib is not None:
        dynamic_info = _run_dlr1_dual_recording(native_lib, diagnostics)
    ok = len(diagnostics) == 0
    return {
        "ok": ok,
        "status": "PASS" if ok else "RED_LIGHT",
        "diagnostics": diagnostics,
        "static_audit": static_info,
        "dynamic_dual_recording": dynamic_info,
    }


def _audit_dlr1_headers(repo: Path, diagnostics: list[str]) -> dict:
    files = ("portable_bits.hpp", "duel_recorder.hpp", "duel_packet.hpp", "duel_playback.hpp")
    present: dict[str, bool] = {}
    texts: dict[str, str] = {}
    for name in files:
        p = repo / "zenith/physics" / name
        present[name] = p.is_file()
        texts[name] = p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else ""
    little_endian_ok = (
        ("0x31524c44" in texts["duel_packet.hpp"].lower())
        and ("0x314c5544" in texts["duel_packet.hpp"].lower())
        and ("store(" in texts["duel_packet.hpp"] or not present["duel_packet.hpp"])
    )
    if present["duel_packet.hpp"] and not little_endian_ok:
        diagnostics.append("DLR1_ENDIANNESS_CONTRACT_FAILED")
    rec_clean = strip_c_like_comments_and_strings(texts["duel_recorder.hpp"])
    wallclock_src = bool(
        re.search(r"\b(?:steady_clock|QueryPerformanceCounter)\b", rec_clean)
        and re.search(r"\bstore\s*\([^\n;]*\+\s*12[^\n;]*elapsed", rec_clean)
    )
    if wallclock_src:
        diagnostics.append("RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32")
    return {
        "headers_present": present,
        "little_endian_contract_ok": little_endian_ok or not present["duel_packet.hpp"],
        "static_wallclock_leak_detected": wallclock_src,
    }


def _run_dlr1_dual_recording(lib: ctypes.CDLL, diagnostics: list[str]) -> dict:
    frames = canonical_longer_frames()
    _, clip_a = _run_native_duel_window(lib, 0, frames, record=True)
    _, clip_b = _run_native_duel_window(lib, 0, frames, record=True)
    cmp_res = compare_dlr1_recordings(clip_a, clip_b)
    if not cmp_res["canonical_equal"]:
        diagnostics.append("DLR1_CANONICAL_MISMATCH")
    if cmp_res["wallclock_red_light"] and "RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32" not in diagnostics:
        diagnostics.append("RED_LIGHT_WALLCLOCK_IN_DLR1_CRC32")
    expected_bytes = 600 * FRAME_BYTES
    out_buf = (ctypes.c_uint8 * expected_bytes)()
    src_buf = (ctypes.c_uint8 * len(clip_a)).from_buffer_copy(clip_a)
    decoded_bytes = lib.kpu_duel_play(src_buf, len(clip_a), 0, out_buf, expected_bytes)
    decoded_sha = hashlib.sha256(bytes(out_buf)).hexdigest() if decoded_bytes == expected_bytes else ""
    if decoded_sha != GOLDEN_600_SHA256:
        diagnostics.append("DLR1_PLAYBACK_GOLDEN_MISMATCH")
    return {
        "executed": True,
        "canonical_equal": cmp_res["canonical_equal"],
        "raw_equal": cmp_res["raw_equal"],
        "wallclock_red_light": cmp_res["wallclock_red_light"],
        "canonical_sha256": cmp_res["clip_a"]["canonical_sha256"],
        "canonical_crc32": cmp_res["clip_a"]["canonical_crc32"],
        "raw_crc32_a": cmp_res["clip_a"]["raw_crc32"],
        "raw_crc32_b": cmp_res["clip_b"]["raw_crc32"],
        "decoded_dul1_sha256": decoded_sha,
        "playback_golden_match": decoded_sha == GOLDEN_600_SHA256,
    }


# ---------------- Module 5: Cross-OS Launcher, Permissions & EOL Contracts ----------------

def run_cross_os_audit(repo: Path) -> dict:
    issues: list[dict] = []
    _audit_linux_launcher(repo, issues)
    _audit_macos_launcher(repo, issues)
    shell_summary = _audit_shell_scripts(repo, issues)
    _audit_gitattributes(repo, issues)
    ok = len(issues) == 0
    return {
        "ok": ok,
        "status": "PASS" if ok else "RED_LIGHT",
        "issue_count": len(issues),
        "issues": issues,
        "shell_scripts": shell_summary,
    }


def _extract_linux_files_map(lp: Path) -> dict[str, tuple[str, int]]:
    tree = ast.parse(lp.read_text(encoding="utf-8", errors="ignore"))
    files_map: dict[str, tuple[str, int]] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "FILES" for t in node.targets):
            continue
        for k, v in zip(node.value.keys, node.value.values):
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                files_map[str(k.value)] = (str(v.value), getattr(v, "lineno", node.lineno))
    return files_map


def _audit_linux_launcher(repo: Path, issues: list[dict]) -> None:
    lp = repo / "cross_platform_runtimes/linux/linux_play.py"
    if not lp.is_file():
        return
    for name, (expected_sha, line_no) in sorted(_extract_linux_files_map(lp).items()):
        target = repo / "kritika_test" / name
        if not target.is_file():
            issues.append({"rule_id": "LINUX_CONFIG_MISSING", "file": f"kritika_test/{name}",
                           "line": line_no, "message": f"Pinned config file missing: kritika_test/{name}"})
            continue
        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            issues.append({
                "rule_id": "LINUX_CONFIG_HASH_DRIFT",
                "file": "cross_platform_runtimes/linux/linux_play.py", "line": line_no,
                "message": f"{name} hash drift: pinned={expected_sha[:12]}.. vs actual={actual_sha[:12]}..",
            })


def _audit_macos_launcher(repo: Path, issues: list[dict]) -> None:
    mh = repo / "cross_platform_runtimes/macos/macos_host.py"
    if mh.is_file():
        text = mh.read_text(encoding="utf-8", errors="ignore")
        if '"bin32"' in text and '"JFZR.exe"' in text:
            issues.append({"rule_id": "MACOS_INVALID_EXE_PATH", "file": "cross_platform_runtimes/macos/macos_host.py",
                           "message": "macos_host.py references non-existent bin32/JFZR.exe path"})
        if "WhiskyCmd" in text and '"run"' not in text:
            issues.append({"rule_id": "MACOS_WHISKY_MISSING_RUN_OR_CONFIG", "file": "cross_platform_runtimes/macos/macos_host.py",
                           "message": "WhiskyCmd invocation missing 'run' subcommand or --config systemconfig.xml"})
        if '"WINEARCH": "win32"' in text:
            issues.append({"rule_id": "MACOS_WINEARCH_WIN32_ON_MODERN", "file": "cross_platform_runtimes/macos/macos_host.py",
                           "message": "Hardcoded WINEARCH=win32 breaks modern macOS >= 11 Wine64/CrossOver/Whisky"})
    sh = repo / "cross_platform_runtimes/macos/kritika-macos-play.sh"
    if sh.is_file():
        stext = sh.read_text(encoding="utf-8", errors="ignore")
        if "runner_kind" not in stext and "DRY_RUN" in stext:
            issues.append({"rule_id": "MACOS_DRY_RUN_UNGUARDED", "file": "cross_platform_runtimes/macos/kritika-macos-play.sh",
                           "message": "kritika-macos-play.sh executes plan['command'] without guarding runner_kind=='dry-run'"})


def _audit_shell_scripts(repo: Path, issues: list[dict]) -> dict:
    entries = _list_shell_entries(repo)
    eol_ok = True
    for rel, mode in entries:
        p = repo / rel
        if mode != "100755":
            issues.append({"rule_id": "SHELL_MISSING_EXEC_BIT", "file": rel,
                           "message": f"Shell script mode is {mode}, expected 100755"})
        if p.is_file():
            raw = p.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf") or b"\r\n" in raw:
                eol_ok = False
                issues.append({"rule_id": "SHELL_BAD_EOL_OR_BOM", "file": rel,
                               "message": "Shell script must be pure LF without UTF-8 BOM"})
    return {"checked": len(entries), "eol_lf_no_bom_ok": eol_ok}


def _git_shell_entries(repo: Path) -> list[tuple[str, str]] | None:
    if not (repo / ".git").exists() or not shutil.which("git"):
        return None
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-s", "*.sh"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if proc.returncode != 0:
        return None
    out = [(parts[3], parts[0]) for line in proc.stdout.splitlines() if len(parts := line.split()) >= 4]
    return sorted(out)


def _list_shell_entries(repo: Path) -> list[tuple[str, str]]:
    git_entries = _git_shell_entries(repo)
    if git_entries is not None:
        return git_entries
    entries: list[tuple[str, str]] = []
    for p in sorted(repo.rglob("*.sh")):
        if ".git" in p.parts:
            continue
        is_exec = bool(p.stat().st_mode & stat.S_IXUSR)
        entries.append((p.relative_to(repo).as_posix(), "100755" if is_exec else "100644"))
    return entries


def _audit_gitattributes(repo: Path, issues: list[dict]) -> None:
    ga = repo / ".gitattributes"
    if not ga.is_file():
        issues.append({"rule_id": "GITATTRIBUTES_MISSING_SH_LF", "file": ".gitattributes",
                       "message": ".gitattributes missing '*.sh text eol=lf' rule"})
        return
    text = ga.read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"^\s*\*\.sh\s+.*\beol=lf\b", text, flags=re.MULTILINE):
        issues.append({"rule_id": "GITATTRIBUTES_MISSING_SH_LF", "file": ".gitattributes",
                       "message": ".gitattributes lacks '*.sh text eol=lf' rule"})


# ---------------- Self-Test Fault Injections (3/3 Red-Light Proof) ----------------

def run_self_test_injections() -> dict:
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="l199_inject_") as td:
        base = Path(td)
        # 1. -ffast-math injection
        r1 = base / "fast_math_repo"
        (r1 / "engine_physics_next").mkdir(parents=True)
        (r1 / "engine_physics_next/Makefile").write_text("all:\n\tg++ -O3 -ffast-math -ffp-contract=off a.cpp\n", encoding="utf-8")
        rep1 = run_static_audit(r1, mode="ratchet")
        results["fast_math"] = {
            "blocked": not rep1["ok"],
            "rules": [b["rule_id"] for b in rep1["blocking"]],
        }
        # 2. Unordered HashSet/HashMap iteration injection
        r2 = base / "hashset_repo"
        (r2 / "tools/zenith_physics_tests").mkdir(parents=True)
        (r2 / "tools/zenith_physics_tests/BadOrder.java").write_text(
            "import java.util.*; class BadOrder { void f(List<String> out) { "
            "Set<String> s = new HashSet<>(); for (String x : s) { out.add(x); } } }\n",
            encoding="utf-8",
        )
        rep2 = run_static_audit(r2, mode="ratchet")
        results["hashset_iter"] = {
            "blocked": not rep2["ok"],
            "rules": [b["rule_id"] for b in rep2["blocking"]],
        }
        # 3. > 1 ULP step drift injection (+2 ULP)
        rep3 = run_replay_verification(r1, None, runs=1, step_ulp_offset=2, native_lib=None, work_dir=base)
        results["ulp_drift"] = {
            "blocked": not rep3["ok"],
            "rules": [f["rule_id"] for f in rep3["failures"]],
        }
    blocked_count = sum(1 for item in results.values() if item["blocked"])
    ok = blocked_count == 3
    return {
        "ok": ok,
        "status": "PASS" if ok else "RED_LIGHT",
        "blocked_count": blocked_count,
        "total_injections": 3,
        "injections": results,
    }


# ---------------- Unified Orchestrator & CLI ----------------

def evaluate_gate(
    repo: Path,
    server_repo: Path | None = None,
    mode: str = "ratchet",
    runs: int = 10,
    skip_replay: bool = False,
    step_ulp_offset: int = 0,
) -> dict:
    repo = repo.resolve()
    srv = server_repo.resolve() if server_repo is not None else None
    with tempfile.TemporaryDirectory(prefix="l199_gate_") as td:
        work_dir = Path(td)
        native_lib, isolated_build = (
            (None, {"compiled": False, "reason": "skipped"})
            if skip_replay
            else _compile_isolated_duel_lib(repo, work_dir)
        )
        static_res = run_static_audit(repo, server_repo=srv, mode=mode)
        replay_res = (
            {"ok": True, "status": "SKIPPED", "skipped": True}
            if skip_replay
            else run_replay_verification(repo, srv, runs, step_ulp_offset, native_lib, work_dir)
        )
        trunk_res = run_trunk_health_probe(repo, isolated_build)
        dlr1_res = run_dlr1_wallclock_audit(repo, native_lib)
        cross_os_res = run_cross_os_audit(repo)
    subchecks = {
        "static_audit": static_res,
        "replay_determinism": replay_res,
        "trunk_health_probe": trunk_res,
        "dlr1_wallclock_audit": dlr1_res,
        "cross_os_contracts": cross_os_res,
    }
    ok = all(bool(sc["ok"]) for sc in subchecks.values())
    return {
        "schema": "l199-unified-physics-replay-determinism-gate-v1",
        "ok": ok,
        "verdict": "PASS" if ok else "RED_LIGHT",
        "mode": mode,
        "repo": str(repo),
        "server_repo": str(srv) if srv is not None else None,
        "subchecks": subchecks,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Loop L199 unified physics & replay determinism release gate.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Path to kritika123 repository root.")
    parser.add_argument("--server-repo", "--server", dest="server_repo", type=Path, default=None,
                        help="Optional path to kritika_zero server repository.")
    parser.add_argument("--mode", choices=("ratchet", "strict"), default="ratchet", help="Static gate mode.")
    parser.add_argument("--json-out", type=Path, default=None, help="Write structured JSON report to this path.")
    parser.add_argument("--self-test-injections", action="store_true", help="Run 3 fault-injection red-light self-tests.")
    parser.add_argument("--runs", type=int, default=10, help="Number of 600-frame replay repetitions.")
    parser.add_argument("--skip-replay", action="store_true", help="Skip native/replay execution for fast static checks.")
    parser.add_argument("--inject-ulp-offset", type=int, default=0, help="Inject N-ULP step drift for negative testing.")
    return parser


def _print_summary(report: dict) -> None:
    if "injections" in report:
        print(f"[SELF-TEST] {report['status']} blocked={report['blocked_count']}/{report['total_injections']}")
        return
    sc = report["subchecks"]
    st = sc["static_audit"]
    rp = sc["replay_determinism"]
    print(
        f"[{report['verdict']}] mode={report['mode']} "
        f"static={st['status']}({st['total_findings']},block={st['blocking_count']}) "
        f"replay={rp['status']} trunk={sc['trunk_health_probe']['status']} "
        f"dlr1={sc['dlr1_wallclock_audit']['status']} cross_os={sc['cross_os_contracts']['status']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.self_test_injections:
        report = run_self_test_injections()
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _print_summary(report)
        return 0 if report["ok"] else 1
    if not args.repo.is_dir():
        print(f"ERROR: --repo does not exist or is not a directory: {args.repo}", file=sys.stderr)
        return 2
    if args.server_repo is not None and not args.server_repo.is_dir():
        print(f"ERROR: --server-repo does not exist or is not a directory: {args.server_repo}", file=sys.stderr)
        return 2
    if args.runs < 1:
        print("ERROR: --runs must be >= 1", file=sys.stderr)
        return 2
    report = evaluate_gate(
        repo=args.repo, server_repo=args.server_repo, mode=args.mode,
        runs=args.runs, skip_replay=args.skip_replay, step_ulp_offset=args.inject_ulp_offset,
    )
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_summary(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
