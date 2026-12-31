# 【模块职责】独立只读物理确定性发布门禁：静态审计编译旗标与多语言陷阱，并执行 600 帧 10 次跨核回放校验。
# 【上游入口与下游输出】CLI 接收 --repo、可选 --server 与 --mode strict|ratchet，输出 JSON/文本审计报告与红绿灯退出码。
# 【线程模型与不变量】全程只读扫描源码，临时编译与回放隔离于系统临时目录；严格遵守零冲突写锁，不改写任何仓库文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅收紧不放宽棘轮基线；变更后运行 test_l199_physics_replay_determinism_gate.py。
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Iterable

GOLDEN_600_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
OWNERS = (2**56 + 631, 2**55 + 932)
FRAME_BYTES = 304
WINDOW = 32
DT = 1.0 / 60.0

FORBIDDEN_FLAGS = (
    "-ffast-math",
    "-Ofast",
    "-march=native",
    "-fassociative-math",
    "-funsafe-math-optimizations",
)
NON_EXEMPTABLE_RULES = frozenset({"BUILD_FORBIDDEN_FLAG", "CPP_UNORDERED_ITERATION"})

HISTORICAL_BASELINE_39: frozenset[tuple[str, str]] = frozenset({
    # 3 build files missing strict FP / i686 SSE2 flags
    ("engine_physics_next/camera_gallery.mk", "BUILD_MISSING_FP_CONTRACT_OFF"),
    ("engine_physics_next/motion_match.mk", "BUILD_I686_MISSING_SSE2"),
    ("engine_physics_next/prop_section.mk", "BUILD_I686_MISSING_SSE2"),
    # 5 production C++ headers using platform-dependent long double
    ("engine_physics_next/surface_moments.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/cap_loops.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/manifold.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/mesh_section_policy.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/motion_math.hpp", "CPP_LONG_DOUBLE"),
    # 16 kritika123 production C++ files using platform std:: transcendentals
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
    # 2 kritika_zero/physics_kernel C++ files using platform std:: transcendentals
    ("physics_kernel/fluid/shallow_water.hpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    ("physics_kernel/geometry/geometry.cpp", "CPP_PLATFORM_TRANSCENDENTAL"),
    # 11 kritika_zero Java physics files using java.lang.Math transcendentals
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
    # 1 DLR1 wall-clock into CRC32 path
    ("zenith/physics/duel_recorder.hpp", "CPP_WALLCLOCK_IN_DIGEST"),
    # 1 Java unordered HashMap iteration affecting output order
    ("server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java", "JAVA_UNORDERED_ITERATION"),
})

CPP_TRANSCENDENTAL_RE = re.compile(
    r"\bstd::(?:sin|cos|tan|asin|acos|atan|atan2|exp|exp2|expm1|log|log2|log10|log1p|pow|hypot|sinh|cosh|tanh|cbrt)\s*\("
)
JAVA_TRANSCENDENTAL_RE = re.compile(
    r"(?<!Strict)\bMath\.(?:sin|cos|tan|asin|acos|atan|atan2|exp|expm1|log|log10|log1p|pow|hypot|sinh|cosh|tanh|cbrt)\s*\("
)
NON_PROD_CPP_NAMES = frozenset({
    "camera_gallery.cpp",
    "camera_time.cpp",
    "cases.cpp",
    "check.cpp",
    "parity.cpp",
    "spark_layout.cpp",
    "sweep_room.cpp",
    "ultra_check.cpp",
    "wading_layout.cpp",
})
NON_PROD_CPP_TOKENS = ("_test", "_check", "_witness", "_probe", "_bench", "_regression", "_oracle")
FORBIDDEN_FLAG_RES = [(flag, re.compile(rf"(?<![\w-]){re.escape(flag)}(?![\w-])")) for flag in FORBIDDEN_FLAGS]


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
    """Strip //, /*...*/, and string/char literals while preserving exact line count."""
    pattern = re.compile(
        r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*',
        flags=re.DOTALL,
    )
    return pattern.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def strip_hash_comments(text: str) -> str:
    """Strip # comments for Makefiles/shell scripts while keeping line count."""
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
        assign = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*([:?+]?=)\s*(.*)$", chunk)
        if assign:
            var_name, op, val = assign.groups()
            if op == "+=":
                local_vars[var_name] = (local_vars.get(var_name, "") + " " + val).strip()
            else:
                local_vars[var_name] = val.strip()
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
    missing_fp_lines: list[int] = []
    missing_sse2_lines: list[int] = []
    for line_no, raw_line in logical:
        resolved = _resolve_make_line(raw_line, local_vars)
        for flag, regex in FORBIDDEN_FLAG_RES:
            if regex.search(raw_line) or regex.search(resolved):
                findings.append(Finding(
                    rel, line_no, "BUILD_FORBIDDEN_FLAG",
                    f"Forbidden non-deterministic compiler flag '{flag}'",
                    f"Remove '{flag}' and use strict IEEE flags (-ffp-contract=off -fno-fast-math -fno-associative-math).",
                ))
        is_compile = bool(re.search(r"(?:\$\(CXX\)|(?:i686|x86_64)-w64-mingw32-g\+\+|\b(?:g\+\+|clang\+\+)\b)", raw_line))
        if not is_compile or re.match(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*[:?+]?=", raw_line):
            continue
        if "-dumpmachine" in resolved or "--version" in resolved:
            continue
        if "-ffp-contract=off" not in resolved:
            missing_fp_lines.append(line_no)
        if "i686-w64-mingw32-g++" in resolved and ("-msse2" not in resolved or "-mfpmath=sse" not in resolved):
            missing_sse2_lines.append(line_no)
    if missing_fp_lines:
        findings.append(Finding(
            rel, missing_fp_lines[0], "BUILD_MISSING_FP_CONTRACT_OFF",
            f"C++ physics compile command missing -ffp-contract=off (lines {missing_fp_lines})",
            "Add -ffp-contract=off -fno-fast-math -fno-associative-math (or reuse $(STRICT)).",
        ))
    if missing_sse2_lines:
        findings.append(Finding(
            rel, missing_sse2_lines[0], "BUILD_I686_MISSING_SSE2",
            f"i686-w64-mingw32-g++ target missing -msse2 -mfpmath=sse (lines {missing_sse2_lines})",
            "Add -msse2 -mfpmath=sse to prevent x87 80-bit double-rounding drift on 32-bit Windows builds.",
        ))
    return findings


def scan_python_build_file(path: Path, rel: str) -> list[Finding]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="ignore")
    clean = strip_hash_comments(text)
    for idx, line in enumerate(clean.splitlines(), 1):
        for flag, regex in FORBIDDEN_FLAG_RES:
            if regex.search(line):
                findings.append(Finding(
                    rel, idx, "BUILD_FORBIDDEN_FLAG",
                    f"Forbidden compiler flag '{flag}' in Python build script",
                    f"Remove '{flag}' and enforce -ffp-contract=off -fno-fast-math.",
                ))
    if re.search(r'\b(?:g\+\+|clang\+\+|mingw32-g\+\+)\b', clean) and "-ffp-contract=off" not in clean:
        findings.append(Finding(
            rel, 1, "BUILD_MISSING_FP_CONTRACT_OFF",
            "Python C++ build script invokes compiler without -ffp-contract=off",
            "Include '-ffp-contract=off' in compiler flags.",
        ))
    return findings


def scan_cpp_file(path: Path, rel: str) -> list[Finding]:
    findings: list[Finding] = []
    raw = path.read_text(encoding="utf-8", errors="ignore")
    clean = strip_c_like_comments_and_strings(raw)
    lines = clean.splitlines()
    prod = is_production_cpp(path)

    # Non-exemptable: unordered_map / unordered_set iteration
    unordered_vars = set(re.findall(
        r"\bstd::unordered_(?:map|set)\s*<[^>]+>\s*(?:const\s+)?(?:&\s*)?([A-Za-z_]\w*)", clean
    ))
    for idx, line in enumerate(lines, 1):
        for var in unordered_vars:
            if re.search(rf"\bfor\s*\([^:]*:\s*{re.escape(var)}\b|\b{re.escape(var)}\.(?:begin|cbegin)\s*\(", line):
                findings.append(Finding(
                    rel, idx, "CPP_UNORDERED_ITERATION",
                    f"Unordered hash container '{var}' iterated in C++ physics source",
                    "Replace std::unordered_map/set with std::map/set or sort keys deterministically before iteration.",
                ))
                break

    if not prod:
        return findings

    ld_lines = [i for i, l in enumerate(lines, 1) if re.search(r"\blong\s+double\b", l)]
    if ld_lines:
        findings.append(Finding(
            rel, ld_lines[0], "CPP_LONG_DOUBLE",
            f"Platform-dependent 'long double' used in production C++ file (lines {ld_lines[:8]})",
            "Replace 'long double' with IEEE-754 'double' (or fixed-width deterministic arithmetic).",
        ))

    trans_lines = [i for i, l in enumerate(lines, 1) if CPP_TRANSCENDENTAL_RE.search(l)]
    if trans_lines:
        findings.append(Finding(
            rel, trans_lines[0], "CPP_PLATFORM_TRANSCENDENTAL",
            f"Platform libm transcendental call in production C++ file (lines {trans_lines[:8]})",
            "Replace platform std:: transcendental calls with a cross-platform deterministic math implementation.",
        ))

    if (
        re.search(r"\b(?:steady_clock|system_clock|high_resolution_clock)\b", clean)
        and re.search(r"\bcrc(?:32)?\s*\(", clean)
        and re.search(r"\bstore\s*\([^\n;]*elapsed", clean)
    ):
        line_no = next((i for i, l in enumerate(lines, 1) if "elapsed" in l and "store(" in l), 1)
        findings.append(Finding(
            rel, line_no, "CPP_WALLCLOCK_IN_DIGEST",
            "Host wall-clock elapsed bytes written into CRC32-sealed packet record",
            "Exclude host wall-clock timing bytes from deterministic replay packet CRC32/digest calculation.",
        ))
    return findings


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
    """True when loop body only performs order-independent membership checks or unordered map-to-map copies."""
    ordered_sink = re.search(
        r"\.(?:add|addAll|append|write|set|offer|push)\s*\(|[+\-*]=", body
    )
    if ordered_sink:
        return False
    put_targets = re.findall(r"\b([A-Za-z_]\w*)\.put\s*\(", body)
    if put_targets and all(t in hash_vars for t in put_targets):
        return True
    if re.search(r"\.put\s*\(", body):
        return False
    return bool(re.search(r"\.contains\s*\(|\brequire\s*\(|\breturn\s+(?:null|false|true)\b|\bthrow\b", body))


def scan_java_file(path: Path, rel: str, check_transcendental: bool) -> list[Finding]:
    findings: list[Finding] = []
    raw = path.read_text(encoding="utf-8", errors="ignore")
    clean = strip_c_like_comments_and_strings(raw)
    lines = clean.splitlines()

    hash_vars = set(re.findall(
        r"\b([A-Za-z_]\w*)\s*=\s*(?:new\s+Hash(?:Map|Set)\b|Hash(?:Map|Set)\.newHash(?:Map|Set)\b)", clean
    ))
    unordered_hit_line: int | None = None
    for var in sorted(hash_vars):
        loop_re = re.compile(
            rf"\bfor\s*\([^)]*:\s*(?:[A-Za-z_]\w*\.)*{re.escape(var)}(?:\.(?:keySet|entrySet|values)\s*\(\s*\))?\s*\)"
            rf"|\b(?:[A-Za-z_]\w*\.)*{re.escape(var)}(?:\.(?:keySet|entrySet|values)\s*\(\s*\))?\.(?:forEach|iterator)\s*\("
        )
        for match in loop_re.finditer(clean):
            if ".forEach" in match.group(0):
                end_semi = clean.find(";", match.end())
                body = clean[match.end() : end_semi + 1] if end_semi != -1 else ""
                if _is_order_independent_java_loop(body, hash_vars):
                    continue
            else:
                body = _extract_brace_block(clean, match.end())
                if _is_order_independent_java_loop(body, hash_vars):
                    continue
            line_no = clean[: match.start()].count("\n") + 1
            if unordered_hit_line is None or line_no < unordered_hit_line:
                unordered_hit_line = line_no
    if unordered_hit_line is not None:
        findings.append(Finding(
            rel, unordered_hit_line, "JAVA_UNORDERED_ITERATION",
            "Iteration over unordered HashMap/HashSet affects output or accumulation order",
            "Use LinkedHashMap/LinkedHashSet or sort keys with an explicit deterministic Comparator before iterating.",
        ))

    if check_transcendental:
        trans_lines = [i for i, l in enumerate(lines, 1) if JAVA_TRANSCENDENTAL_RE.search(l)]
        if trans_lines:
            findings.append(Finding(
                rel, trans_lines[0], "JAVA_PLATFORM_TRANSCENDENTAL",
                f"Platform java.lang.Math transcendental call in physics package (lines {trans_lines[:8]})",
                "Use java.lang.StrictMath instead of java.lang.Math for cross-JVM determinism.",
            ))
    return findings


def run_static_audit(repo: Path, server: Path | None = None) -> tuple[list[Finding], int]:
    findings: list[Finding] = []
    scanned_files = 0
    repo = repo.resolve()

    # 1. Build files in engine_physics_next/ and tools/win22_native_build.py
    epn = repo / "engine_physics_next"
    shared_vars: dict[str, str] = {}
    if epn.is_dir():
        makefile = epn / "Makefile"
        if makefile.is_file():
            shared_vars, _ = _expand_make_vars(makefile.read_text(encoding="utf-8", errors="ignore"), {})
            findings.extend(scan_make_file(makefile, "engine_physics_next/Makefile", {}))
            scanned_files += 1
        for mk in sorted(epn.glob("*.mk")):
            rel = mk.relative_to(repo).as_posix()
            findings.extend(scan_make_file(mk, rel, shared_vars))
            scanned_files += 1
        for sh in sorted(epn.glob("*.sh")):
            rel = sh.relative_to(repo).as_posix()
            findings.extend(scan_make_file(sh, rel, {}))
            scanned_files += 1

    win_build = repo / "tools" / "win22_native_build.py"
    if win_build.is_file():
        findings.extend(scan_python_build_file(win_build, "tools/win22_native_build.py"))
        scanned_files += 1

    # 2. C++ sources in engine_physics_next/ and zenith/physics/
    for sub in ("engine_physics_next", "zenith/physics"):
        d = repo / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.suffix in (".hpp", ".h", ".cpp"):
                findings.extend(scan_cpp_file(p, p.relative_to(repo).as_posix()))
                scanned_files += 1

    # 3. Java files in tools/zenith_physics_tests/ and engine_physics_next/ (unordered check only)
    for sub in ("tools/zenith_physics_tests", "engine_physics_next"):
        d = repo / sub
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.java")):
            findings.extend(scan_java_file(p, p.relative_to(repo).as_posix(), check_transcendental=False))
            scanned_files += 1

    # 4. Optional server repository (kritika_zero)
    if server is not None:
        server = server.resolve()
        pk = server / "physics_kernel"
        if pk.is_dir():
            for p in sorted(pk.rglob("*")):
                if p.is_file() and p.suffix in (".hpp", ".h", ".cpp"):
                    findings.extend(scan_cpp_file(p, p.relative_to(server).as_posix()))
                    scanned_files += 1
        jphys = server / "server-source/src/main/java/org/jfzr/physics"
        if jphys.is_dir():
            for p in sorted(jphys.rglob("*.java")):
                findings.extend(scan_java_file(p, p.relative_to(server).as_posix(), check_transcendental=True))
                scanned_files += 1

    findings.sort(key=lambda f: (f.file, f.line, f.rule_id))
    return findings, scanned_files


# ---------------- 600-Frame Duel Replay & Cross-Kernel Verifier ----------------

def pack_controls(x: int, z: int, buttons: int, rtt_ms: int, interp_ms: int) -> int:
    px = 2 if x == -1 else x
    pz = 2 if z == -1 else z
    return px | (pz << 2) | (buttons << 4) | (rtt_ms << 8) | (interp_ms << 19)


def canonical_longer_frames() -> list[tuple[int, int]]:
    """Exact 1280-frame canonical duel sequence (arena_inputs.full_trace + replay_controls.longer)."""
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
    if ia < 0:
        ia = (1 << 63) - ia
    if ib < 0:
        ib = (1 << 63) - ib
    return abs(ia - ib)


def max_stream_ulp_diff(raw_a: bytes, raw_b: bytes) -> int:
    if len(raw_a) != len(raw_b) or len(raw_a) % FRAME_BYTES != 0:
        return 1 << 62
    worst = 0
    for off in range(0, len(raw_a), FRAME_BYTES):
        for seat_off in (48, 48 + 128):
            fa = struct.unpack_from("<6d", raw_a, off + seat_off + 8)
            fb = struct.unpack_from("<6d", raw_b, off + seat_off + 8)
            for va, vb in zip(fa, fb, strict=True):
                d = ulp_distance(va, vb)
                if d > worst:
                    worst = d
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
    scale = mu * comp / tang
    return comp, scale * ta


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


def run_python_duel(frames: list[tuple[int, int]], step_ulp_offset: int = 0) -> bytes:
    """Pure Python IEEE-754 reference implementation of zenith/physics/arena.hpp."""
    ring: list[tuple[int, list[int], _Actor, _Actor]] = [
        (0, [0] * 9, _Actor(OWNERS[0], -0.65), _Actor(OWNERS[1], 0.65)) for _ in range(WINDOW)
    ]
    cur = 0
    out = bytearray(len(frames) * FRAME_BYTES)
    pack_hdr = struct.Struct("<IQ9I").pack_into
    pack_act = struct.Struct("<Q6d18I").pack_into

    for idx, (wa, wb) in enumerate(frames):
        pt, pc, pl, pr = ring[cur & 31]
        cur += 1
        cnt = pc.copy()
        left, right = pl.clone(), pr.clone()
        for act, word in ((left, wa), (right, wb)):
            act.s[17] = word
            act.s[15] = 0
            lag = (((word >> 8) & 2047) + 2 * (word >> 19)) * 60 // 2000
            act.s[16] = min(cur, min(9, lag))
        ring[cur & 31] = (cur, cnt, left, right)

        if left.s[0] != 0 and right.s[0] != 0:
            esc_l = bool(((left.s[17] >> 4) & 8) and left.s[12] >= 28 and left.s[14] < 2 and left.s[13] == 0 and (left.s[10] > 2800 or left.s[9] > 10))
            esc_r = bool(((right.s[17] >> 4) & 8) and right.s[12] >= 28 and right.s[14] < 2 and right.s[13] == 0 and (right.s[10] > 2800 or right.s[9] > 10))
            if esc_l or esc_r:
                for act, used, rx in ((left, esc_l, -2.0), (right, esc_r, 2.0)):
                    act.x, act.y, act.z, act.vx, act.vy, act.vz = rx, 0.0, 0.0, 0.0, 0.0, 0.0
                    for k in (6, 9, 11, 10, 3, 4, 5):
                        act.s[k] = 0
                    if used:
                        act.s[12], act.s[14], act.s[13], act.s[15] = 0, act.s[14] + 1, 2700, 16
                        cnt[6] += 1
            else:
                for act in (left, right):
                    s = act.s
                    if s[6] > 0:
                        s[15] |= 1
                        s[6] -= 1
                        cnt[5] += 1
                        continue
                    s[2] += 1
                    s[5] = 0
                    s[1] = min(100, s[1] + 1)
                    for k in (3, 4, 7, 8, 13):
                        s[k] = max(0, s[k] - 1)
                    if s[11] > 0:
                        s[11] -= 1
                        if s[11] == 0:
                            s[9] = s[10] = 0
                    btn = (s[17] >> 4)
                    if s[8] == 0 and (btn & 6):
                        if btn & 2:
                            s[3] = 5
                        else:
                            s[4] = 3
                        s[8] = 24
                    if s[3] == 0 and s[4] == 0 and (btn & 1) and s[7] == 0 and s[1] >= 10:
                        s[15] |= 2
                        s[7], s[5], s[1] = 8, 1, s[1] - 10
                        cnt[2] += 1

                # move()
                for act in (left, right):
                    if act.s[15] & 1:
                        continue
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
                if step_ulp_offset:
                    left.x = _nudge_ulp(left.x, step_ulp_offset)

                def _bound(a: _Actor) -> bool:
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

                _bound(left)
                _bound(right)
                hl, hr = bool(left.s[15] & 1), bool(right.s[15] & 1)
                if not (hl and hr) and abs(left.y - right.y) <= 1.0:
                    dx, dz = right.x - left.x, right.z - left.z
                    sq = dx * dx + dz * dz
                    if sq < 0.76 * 0.76:
                        dist = math.sqrt(sq)
                        if dist > 0.0:
                            nx, nz = dx / dist, dz / dist
                        else:
                            if hl:
                                nx = -1.0 if right.x + 0.76 > 12.0 else 1.0
                            elif hr:
                                nx = -1.0 if left.x - 0.76 < -12.0 else 1.0
                            else:
                                nx = -1.0 if left.x + 0.76 > 12.0 else 1.0
                            nz = 0.0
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

                ca, cb = _bound(left), _bound(right)
                if ca or cb:
                    if not (hl and hr) and abs(left.y - right.y) <= 1.0:
                        dx, dz = right.x - left.x, right.z - left.z
                        sq = dx * dx + dz * dz
                        if sq < 0.76 * 0.76:
                            dist = math.sqrt(sq)
                            nx = dx / dist if dist > 0.0 else (-1.0 if (right.x + 0.76 > 12.0 if hl else (left.x - 0.76 < -12.0 if hr else left.x + 0.76 > 12.0)) else 1.0)
                            nz = dz / dist if dist > 0.0 else 0.0
                            mover, anchor, ux, uz = (right, left, nx, nz) if (hl or (ca and not cb and not hr)) else (left, right, -nx, -nz)
                            if abs(anchor.x + ux * 0.76) > 12.0:
                                ux = -ux
                            if abs(anchor.z + uz * 0.76) > 12.0:
                                uz = -uz
                            mover.x, mover.z = anchor.x + ux * 0.76, anchor.z + uz * 0.76
                    _bound(left)
                    _bound(right)

                # eligible & score
                hits: list[bool] = []
                for is_left in (True, False):
                    src, tgt = (left, right) if is_left else (right, left)
                    if not (src.s[15] & 2):
                        hits.append(False)
                        continue
                    start = cur - src.s[16]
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
                    if matched and prot:
                        tgt.s[15] |= 4
                        cnt[4] += 1
                    hits.append(matched and not prot)

                for hit, src, tgt in ((hits[0], left, right), (hits[1], right, left)):
                    if not hit:
                        continue
                    d = tgt.s
                    lost = min(d[0], min(600, 3500 - d[10]))
                    if lost < 600 and d[0] >= 600:
                        d[15] |= 32
                        cnt[7] += 1
                    if lost <= 0:
                        continue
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

        off = idx * FRAME_BYTES
        pack_hdr(out, off, 0x314C5544, cur, *cnt)
        pack_act(out, off + 48, left.uid, left.x, left.z, left.y, left.vx, left.vz, left.vy, *(v & 0xFFFFFFFF for v in left.s))
        pack_act(out, off + 176, right.uid, right.x, right.z, right.y, right.vx, right.vz, right.vy, *(v & 0xFFFFFFFF for v in right.s))

    return bytes(out)


def _run_cpp_kernel(repo: Path, input_blob: bytes, runs: int) -> tuple[bytes, list[str]] | None:
    gpp = shutil.which("g++")
    arena_hdr = repo / "zenith/physics/arena.hpp"
    if not gpp or not arena_hdr.is_file():
        return None
    cpp_src = (
        '#include "arena.hpp"\n#include <cstdio>\n#include <cstdint>\n'
        "int main(){uint64_t a,b;if(fread(&a,8,1,stdin)!=1||fread(&b,8,1,stdin)!=1)return 1;"
        "zenith::duel::Arena r(a,b,0);uint32_t w[2];uint8_t buf[zenith::duel::frameBytes];uint64_t t=0;"
        "while(fread(w,4,2,stdin)==2){if(!r.advance(w[0],w[1]))return 2;++t;"
        "if(r.history(t,buf,sizeof(buf))!=sizeof(buf))return 3;fwrite(buf,1,sizeof(buf),stdout);}return 0;}\n"
    )
    with tempfile.TemporaryDirectory(prefix="kpu_gate_cpp_") as td:
        src = Path(td) / "probe.cpp"
        exe = Path(td) / "probe"
        src.write_text(cpp_src, encoding="utf-8")
        subprocess.run(
            [gpp, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math", "-fno-associative-math",
             "-I", str(repo / "zenith/physics"), str(src), "-o", str(exe)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        digests: list[str] = []
        last_window = b""
        for _ in range(runs):
            raw = subprocess.run([str(exe)], input=input_blob, stdout=subprocess.PIPE, check=True).stdout
            last_window = raw[-600 * FRAME_BYTES :]
            digests.append(hashlib.sha256(last_window).hexdigest())
        return last_window, digests


def _run_java_kernel(repo: Path, server: Path | None, input_blob: bytes) -> bytes | None:
    if server is None or not shutil.which("javac") or not shutil.which("java"):
        return None
    oracle = repo / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    pkg = server / "server-source/src/main/java/org/jfzr/pvp/arena"
    sources = [pkg / f"{n}.java" for n in ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")] + [oracle]
    if not all(p.is_file() for p in sources):
        return None
    with tempfile.TemporaryDirectory(prefix="kpu_gate_java_") as td:
        td_path = Path(td)
        classes = td_path / "classes"
        classes.mkdir()
        inp_file = td_path / "in.bin"
        out_file = td_path / "out.bin"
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
    server: Path | None = None,
    runs: int = 10,
    step_ulp_offset: int = 0,
) -> dict:
    frames = canonical_longer_frames()
    input_blob = struct.pack("<2Q", *OWNERS) + b"".join(struct.pack("<2I", a, b) for a, b in frames)
    py_ref_window = run_python_duel(frames, step_ulp_offset=0)[-600 * FRAME_BYTES :]
    py_run_window = (
        py_ref_window if step_ulp_offset == 0 else run_python_duel(frames, step_ulp_offset=step_ulp_offset)[-600 * FRAME_BYTES :]
    )
    py_sha = hashlib.sha256(py_run_window).hexdigest()
    ulp_vs_ref = max_stream_ulp_diff(py_ref_window, py_run_window)

    kernels: dict[str, dict] = {
        "python": {"sha256": py_sha, "max_ulp_vs_ref": ulp_vs_ref, "golden_match": py_sha == GOLDEN_600_SHA256},
    }
    failures: list[dict] = []

    cpp_res = _run_cpp_kernel(repo, input_blob, runs)
    if cpp_res is not None:
        cpp_window, run_digests = cpp_res
        cpp_ulp = max_stream_ulp_diff(py_run_window, cpp_window)
        kernels["cpp"] = {
            "sha256": run_digests[0],
            "runs": len(run_digests),
            "unique_digests": len(set(run_digests)),
            "max_ulp_vs_python": cpp_ulp,
            "golden_match": all(d == GOLDEN_600_SHA256 for d in run_digests),
        }
    else:
        run_digests = [hashlib.sha256(run_python_duel(frames, step_ulp_offset)[-600 * FRAME_BYTES :]).hexdigest() for _ in range(runs)]

    java_window = _run_java_kernel(repo, server, input_blob)
    if java_window is not None:
        java_sha = hashlib.sha256(java_window).hexdigest()
        java_ulp = max_stream_ulp_diff(py_run_window, java_window)
        kernels["java"] = {
            "sha256": java_sha,
            "max_ulp_vs_python": java_ulp,
            "golden_match": java_sha == GOLDEN_600_SHA256,
        }

    if ulp_vs_ref > 1:
        failures.append({
            "rule_id": "REPLAY_ULP_DRIFT",
            "message": f"Step drift exceeded 1 ULP tolerance: max_ulp={ulp_vs_ref}",
        })
    if any(d != GOLDEN_600_SHA256 for d in run_digests) or py_sha != GOLDEN_600_SHA256:
        failures.append({
            "rule_id": "REPLAY_HASH_MISMATCH",
            "message": f"600-frame SHA-256 mismatch: got python={py_sha}, runs[0]={run_digests[0]}, expected={GOLDEN_600_SHA256}",
        })
    for kname, kinfo in kernels.items():
        if not kinfo["golden_match"]:
            failures.append({
                "rule_id": "REPLAY_CROSS_KERNEL_DRIFT",
                "message": f"Kernel '{kname}' diverged from frozen golden SHA-256 ({kinfo['sha256']})",
            })

    return {
        "ok": not failures,
        "runs": runs,
        "golden_sha256": GOLDEN_600_SHA256,
        "run_digests_consistent": len(set(run_digests)) == 1,
        "kernels": kernels,
        "failures": failures,
    }


def evaluate_gate(
    repo: Path,
    server: Path | None = None,
    mode: str = "ratchet",
    runs: int = 10,
    skip_replay: bool = False,
    step_ulp_offset: int = 0,
    baseline: Iterable[tuple[str, str]] = HISTORICAL_BASELINE_39,
) -> dict:
    findings, scanned_files = run_static_audit(repo, server)
    baseline_set = set(baseline)

    blocking: list[Finding] = []
    warnings: list[Finding] = []
    for item in findings:
        if mode == "strict":
            blocking.append(item)
        elif item.rule_id in NON_EXEMPTABLE_RULES or item.fingerprint not in baseline_set:
            blocking.append(item)
        else:
            warnings.append(item)

    replay_report = (
        {"ok": True, "skipped": True}
        if skip_replay
        else run_replay_verification(repo, server=server, runs=runs, step_ulp_offset=step_ulp_offset)
    )
    ok = (len(blocking) == 0) and bool(replay_report["ok"])
    return {
        "ok": ok,
        "mode": mode,
        "scanned_files": scanned_files,
        "total_findings": len(findings),
        "blocking_count": len(blocking),
        "baseline_warning_count": len(warnings),
        "baseline_total": len(baseline_set),
        "blocking": [asdict(f) for f in blocking],
        "warnings": [asdict(f) for f in warnings],
        "replay": replay_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Physics replay determinism static & cross-kernel release gate.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Path to kritika123 repository root.")
    parser.add_argument("--server", type=Path, default=None, help="Optional path to kritika_zero server repository.")
    parser.add_argument("--mode", choices=("ratchet", "strict"), default="ratchet", help="Gate enforcement mode.")
    parser.add_argument("--runs", type=int, default=10, help="Number of 600-frame replay runs.")
    parser.add_argument("--skip-replay", action="store_true", help="Run static audit only without replay execution.")
    parser.add_argument("--inject-ulp-offset", type=int, default=0, help="Inject N-ULP step drift for negative control.")
    parser.add_argument("--json", action="store_true", help="Emit full machine-readable JSON report.")
    args = parser.parse_args(argv)

    report = evaluate_gate(
        repo=args.repo,
        server=args.server,
        mode=args.mode,
        runs=args.runs,
        skip_replay=args.skip_replay,
        step_ulp_offset=args.inject_ulp_offset,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report["ok"] else "FAIL"
        print(
            f"[{status}] mode={report['mode']} scanned={report['scanned_files']} "
            f"total={report['total_findings']} blocking={report['blocking_count']} "
            f"warnings={report['baseline_warning_count']}/{report['baseline_total']}"
        )
        for item in report["blocking"]:
            print(f"  BLOCK {item['rule_id']} {item['file']}:{item['line']} - {item['message']} | Fix: {item['remediation']}")
        for item in report["warnings"]:
            print(f"  WARN  {item['rule_id']} {item['file']}:{item['line']} - {item['message']}")
        replay = report["replay"]
        if not replay.get("skipped"):
            print(
                f"  REPLAY ok={replay['ok']} runs={replay['runs']} "
                f"kernels={sorted(replay['kernels'].keys())} golden={replay['golden_sha256']}"
            )
            for fail in replay["failures"]:
                print(f"  BLOCK {fail['rule_id']} - {fail['message']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
