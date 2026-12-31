# 【模块职责】物理回放确定性统一发布门禁：实施构建旗标与多语言静态陷阱棘轮拦截及 600 帧 10 次跨核回放校验。
# 【上游入口与下游输出】只读扫描客户端仓与可选服务端物理目录，输出严格/棘轮清单、黄金 SHA-256 及跨核 ULP 对账结果。
# 【线程模型与不变量】纯只读静态解析与单进程确定性步进；零修改仓库源码，禁止旗标与新增非确定性违规一律红灯非零退出。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 tools/release_gates/physics_replay_determinism_gate.py --repo . --mode ratchet 验证。
from __future__ import annotations

import argparse
import ctypes as ct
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

GOLDEN_SHA256 = "2e9f1190a26837a6b7f1aa2639a3fca8bc10058aaf570afdcd80261fb0c07784"
OWNERS = (2**56 + 631, 2**55 + 932)
FRAME_BYTES = 304
WINDOW_FRAMES = 600
DT = 1.0 / 60.0
MAX_HP = 10000
MAX_LOSS = MAX_HP * 35 // 100
MAX_REWIND = 9
COMBO_LIFETIME = 45
RING_WINDOW = 32

FORBIDDEN_FLAGS = (
    "-ffast-math",
    "-Ofast",
    "-march=native",
    "-fassociative-math",
    "-funsafe-math-optimizations",
)

NEVER_EXEMPT_RULES = frozenset({
    "BUILD_FORBIDDEN_FLAG",
    "CPP_UNORDERED_CONTAINER_ITER",
    "REPLAY_HASH_MISMATCH",
    "REPLAY_ULP_DRIFT",
    "CROSS_KERNEL_MISMATCH",
})

# 精确登记的 39 项历史遗留静态非确定性基线（file, rule_id），棘轮模式仅允许清零不允许新增。
HISTORICAL_BASELINE: frozenset[tuple[str, str]] = frozenset({
    # 3 处构建文件编译旗标漏设
    ("engine_physics_next/camera_gallery.mk", "BUILD_MISSING_FP_CONTRACT_OFF"),
    ("engine_physics_next/motion_match.mk", "BUILD_MISSING_I686_SSE2"),
    ("engine_physics_next/prop_section.mk", "BUILD_MISSING_I686_SSE2"),
    # 5 份生产 C++ 头文件使用跨端位宽不一致的 long double
    ("engine_physics_next/surface_moments.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/cap_loops.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/manifold.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/mesh_section_policy.hpp", "CPP_LONG_DOUBLE"),
    ("zenith/physics/motion_math.hpp", "CPP_LONG_DOUBLE"),
    # 16 份 kritika123 生产 C++ 物理文件使用平台 libm 超越函数
    ("engine_physics_next/basic_world_cloth.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/fracture.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_basin.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_cork.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/shore_ground.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/textile.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/ultra_common.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/world.cpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/zenith_gaze_v2.cpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("engine_physics_next/zenith_world_v2.cpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/fabric_solver.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/mesh_section_policy.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/motion_math.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/ribbon.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/rotation.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("zenith/physics/sweep.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    # 2 份 kritika_zero/physics_kernel 生产 C++ 物理文件使用平台 libm 超越函数
    ("physics_kernel/fluid/shallow_water.hpp", "CPP_LIBM_TRANSCENDENTAL"),
    ("physics_kernel/geometry/geometry.cpp", "CPP_LIBM_TRANSCENDENTAL"),
    # 11 份 kritika_zero Java 物理文件使用 java.lang.Math 超越函数
    ("server-source/src/main/java/org/jfzr/physics/FluidDragModel.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/KnockbackLaunchSolver.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/ServerPhysicsWorld.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/StagePreloadHintService.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/Vec.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/WaterZoneInteractionService.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/authored/ScenePhysics.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/fluid/LiveWaterPatches.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/fluid/WaterInteraction.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/geometry/Convex.java", "JAVA_MATH_TRANSCENDENTAL"),
    ("server-source/src/main/java/org/jfzr/physics/navigation/Point2.java", "JAVA_MATH_TRANSCENDENTAL"),
    # 1 处 DLR1 墙钟纳秒进入 CRC32 摘要路径
    ("zenith/physics/duel_recorder.hpp", "CPP_WALLCLOCK_IN_DIGEST"),
    # 1 处 Java 无序 HashMap 遍历构造输出列表
    ("server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java", "JAVA_UNORDERED_ITER_OUTPUT"),
})

CPP_SUFFIXES = frozenset({".h", ".hpp", ".c", ".cpp", ".cc"})
CPP_TRANS_RE = re.compile(
    r"\bstd::(?:sin|cos|tan|asin|acos|atan|atan2|sinh|cosh|tanh|"
    r"exp|exp2|expm1|log|log2|log10|log1p|pow|hypot|cbrt|erf|erfc|tgamma|lgamma)\b"
)
JAVA_TRANS_RE = re.compile(
    r"(?<!Strict)\bMath\.(?:sin|cos|tan|asin|acos|atan|atan2|sinh|cosh|tanh|"
    r"exp|expm1|log|log10|log1p|pow|hypot|cbrt|toRadians|toDegrees)\b"
)
TEST_OR_HARNESS_NAME_RE = re.compile(
    r"(?:_test|_tests|_check|_probe|_witness|_regression|_bench|_oracle|^check\.cpp$|"
    r"^ultra_check\.cpp$|^parity\.cpp$|^cases\.cpp$|^camera_gallery\.cpp$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    rule_id: str
    message: str
    remediation: str
    lines: tuple[int, ...] = ()

    @property
    def fingerprint(self) -> tuple[str, str]:
        return (self.file, self.rule_id)


def strip_c_like_comments_and_strings(text: str) -> str:
    """Strip C/C++/Java // comments, /* */ comments, and string/char literals preserving newlines."""
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.DOTALL,
    )

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        newlines = token.count("\n")
        if newlines:
            return "\n" * newlines
        return " " * len(token)

    return pattern.sub(_replace, text)


def strip_python_comments(text: str) -> str:
    """Strip # comments from Python scripts while preserving string literals and line numbers."""
    pattern = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|#[^\n]*')

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("#"):
            return ""
        return token

    return pattern.sub(_replace, text)


def is_test_or_harness_cpp(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(p in ("tests", "test", "zenith_physics_tests") for p in parts):
        return True
    return bool(TEST_OR_HARNESS_NAME_RE.search(Path(rel_path).name))


def _token_flag_present(text: str, flag: str) -> bool:
    return bool(re.search(rf"(?:^|[\s\"'=(,]){re.escape(flag)}(?=$|[\s\"'),;])", text))


def _parse_make_vars(lines: list[str], initial: dict[str, str] | None = None) -> dict[str, str]:
    variables = dict(initial or {})
    assign_re = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(\+=|:=|\?=|=)\s*(.*)$")
    for raw in lines:
        if raw.startswith("\t"):
            continue
        code = raw.split("#", 1)[0].strip()
        match = assign_re.match(code)
        if not match:
            continue
        name, op, val = match.groups()
        if op == "+=":
            variables[name] = f"{variables.get(name, '')} {val}".strip()
        elif op == "?=":
            variables.setdefault(name, val.strip())
        else:
            variables[name] = val.strip()
    return variables


def _expand_make_vars(line: str, variables: dict[str, str]) -> str:
    expanded = line
    for _ in range(5):
        next_val = re.sub(
            r"\$\(([A-Za-z_][A-Za-z0-9_]*)\)|\$\{([A-Za-z_][A-Za-z0-9_]*)\}",
            lambda m: variables.get(m.group(1) or m.group(2), m.group(0)),
            expanded,
        )
        if next_val == expanded:
            break
        expanded = next_val
    return expanded


def _join_make_continuations(text: str) -> list[tuple[int, str]]:
    joined: list[tuple[int, str]] = []
    raw_lines = text.splitlines()
    idx = 0
    while idx < len(raw_lines):
        start_line = idx + 1
        buf = raw_lines[idx]
        while buf.rstrip().endswith("\\") and idx + 1 < len(raw_lines):
            buf = buf.rstrip()[:-1] + " " + raw_lines[idx + 1].lstrip()
            idx += 1
        joined.append((start_line, buf))
        idx += 1
    return joined


def scan_makefile(path: Path, rel_path: str) -> list[Finding]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    sibling_vars: dict[str, str] = {}
    sibling_mk = path.parent / "Makefile"
    if path.name != "Makefile" and sibling_mk.is_file():
        sib_joined = [line for _, line in _join_make_continuations(sibling_mk.read_text(encoding="utf-8", errors="replace"))]
        sibling_vars = _parse_make_vars(sib_joined)

    joined = _join_make_continuations(text)
    variables = _parse_make_vars([line for _, line in joined], sibling_vars)
    missing_fp_lines: list[int] = []
    missing_i686_lines: list[int] = []

    for line_no, raw_line in joined:
        code = raw_line.split("#", 1)[0]
        if not code.strip():
            continue
        for flag in FORBIDDEN_FLAGS:
            if _token_flag_present(code, flag):
                findings.append(Finding(
                    file=rel_path,
                    line=line_no,
                    rule_id="BUILD_FORBIDDEN_FLAG",
                    message=f"Forbidden non-deterministic compiler flag '{flag}' in build file",
                    remediation=f"Remove '{flag}' and enforce '-ffp-contract=off -fno-fast-math -fno-associative-math'.",
                    lines=(line_no,),
                ))
        if not raw_line.startswith("\t"):
            continue
        expanded = _expand_make_vars(code, variables)
        is_compile = bool(re.search(r"(?:\$\(CXX\)|\bg\+\+|\bclang\+\+|mingw32-g\+\+)", code))
        if not is_compile or "-dumpmachine" in expanded or "--version" in expanded:
            continue
        if not _token_flag_present(expanded, "-ffp-contract=off"):
            missing_fp_lines.append(line_no)
        if "i686-w64-mingw32-g++" in expanded:
            has_sse = _token_flag_present(expanded, "-msse2") and _token_flag_present(expanded, "-mfpmath=sse")
            if not has_sse:
                missing_i686_lines.append(line_no)

    if missing_fp_lines:
        findings.append(Finding(
            file=rel_path,
            line=missing_fp_lines[0],
            rule_id="BUILD_MISSING_FP_CONTRACT_OFF",
            message="C++ physics build command omits '-ffp-contract=off' (allows implicit FMA contraction)",
            remediation="Add '-ffp-contract=off -fno-fast-math -fno-associative-math' (or use $(STRICT)).",
            lines=tuple(missing_fp_lines),
        ))
    if missing_i686_lines:
        findings.append(Finding(
            file=rel_path,
            line=missing_i686_lines[0],
            rule_id="BUILD_MISSING_I686_SSE2",
            message="32-bit i686 MinGW compile command omits '-msse2 -mfpmath=sse' (falls back to x87 80-bit)",
            remediation="Add '-msse2 -mfpmath=sse' to all i686-w64-mingw32-g++ commands.",
            lines=tuple(missing_i686_lines),
        ))
    return findings


def scan_python_build_script(path: Path, rel_path: str) -> list[Finding]:
    findings: list[Finding] = []
    text = strip_python_comments(path.read_text(encoding="utf-8", errors="replace"))
    invokes_cxx = bool(re.search(r"""["'](?:g\+\+|clang\+\+|i686-w64-mingw32-g\+\+|x86_64-w64-mingw32-g\+\+)""", text))
    if not invokes_cxx:
        return findings
    for line_no, line in enumerate(text.splitlines(), 1):
        for flag in FORBIDDEN_FLAGS:
            if _token_flag_present(line, flag):
                findings.append(Finding(
                    file=rel_path,
                    line=line_no,
                    rule_id="BUILD_FORBIDDEN_FLAG",
                    message=f"Forbidden non-deterministic compiler flag '{flag}' in Python build script",
                    remediation=f"Remove '{flag}' from compiler arguments and use '-ffp-contract=off -fno-fast-math'.",
                    lines=(line_no,),
                ))
    if "i686-w64-mingw32-g++" in text:
        if not (_token_flag_present(text, "-msse2") and _token_flag_present(text, "-mfpmath=sse")):
            line_no = next((i for i, l in enumerate(text.splitlines(), 1) if "i686-w64-mingw32-g++" in l), 1)
            findings.append(Finding(
                file=rel_path,
                line=line_no,
                rule_id="BUILD_MISSING_I686_SSE2",
                message="Python build script invokes i686-w64-mingw32-g++ without '-msse2 -mfpmath=sse'",
                remediation="Pass '-msse2' and '-mfpmath=sse' for 32-bit i686 builds.",
                lines=(line_no,),
            ))
    return findings


def scan_cpp_file(path: Path, rel_path: str) -> list[Finding]:
    findings: list[Finding] = []
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    code = strip_c_like_comments_and_strings(raw_text)
    lines = code.splitlines()
    is_test = is_test_or_harness_cpp(rel_path)

    if not is_test:
        ld_lines = [i for i, l in enumerate(lines, 1) if re.search(r"\blong\s+double\b", l)]
        if ld_lines:
            findings.append(Finding(
                file=rel_path,
                line=ld_lines[0],
                rule_id="CPP_LONG_DOUBLE",
                message=f"Platform-dependent 'long double' used in production C++ physics file ({len(ld_lines)} lines)",
                remediation="Replace 'long double' with IEEE-754 'double' or explicit double-double arithmetic.",
                lines=tuple(ld_lines),
            ))

        trans_lines = [i for i, l in enumerate(lines, 1) if CPP_TRANS_RE.search(l)]
        if trans_lines:
            funcs = sorted(set(CPP_TRANS_RE.findall(code)))
            findings.append(Finding(
                file=rel_path,
                line=trans_lines[0],
                rule_id="CPP_LIBM_TRANSCENDENTAL",
                message=f"Platform libm transcendental call(s) {', '.join(funcs)} in production C++ physics file",
                remediation="Use portable deterministic polynomial/lookup math or document cross-platform ULP contract.",
                lines=tuple(trans_lines),
            ))

    unordered_vars = set(re.findall(
        r"\bstd::unordered_(?:map|set)\s*<[^>]+>\s*(?:const\s+)?(?:&\s*)?([A-Za-z_][A-Za-z0-9_]*)",
        code,
    ))
    if unordered_vars and not is_test:
        iter_lines: list[int] = []
        for i, line in enumerate(lines, 1):
            for var in unordered_vars:
                if re.search(rf"\bfor\s*\([^:]*:\s*{re.escape(var)}\b|\b{re.escape(var)}\.(?:begin|cbegin)\s*\(", line):
                    iter_lines.append(i)
        if iter_lines:
            findings.append(Finding(
                file=rel_path,
                line=iter_lines[0],
                rule_id="CPP_UNORDERED_CONTAINER_ITER",
                message="Iteration over std::unordered_map/std::unordered_set introduces hash-order non-determinism",
                remediation="Use std::map/std::set or sort keys into a std::vector before iterating.",
                lines=tuple(sorted(set(iter_lines))),
            ))

    has_clock = bool(re.search(r"\b(?:steady_clock|system_clock|QueryPerformanceCounter)\b", code))
    has_elapsed_pack = bool(re.search(r"\bstore\s*\([^;]*elapsed\b", code)) and bool(re.search(r"\bcrc\s*\(", code))
    if has_clock and has_elapsed_pack and not is_test:
        clock_lines = [i for i, l in enumerate(lines, 1) if re.search(r"steady_clock|store\s*\([^;]*elapsed", l)]
        findings.append(Finding(
            file=rel_path,
            line=clock_lines[0] if clock_lines else 1,
            rule_id="CPP_WALLCLOCK_IN_DIGEST",
            message="Host wall-clock / steady_clock elapsed nanoseconds written into serialized record covered by CRC32",
            remediation="Exclude wall-clock telemetry from deterministic CRC32 payload or zero elapsed bytes in canonical mode.",
            lines=tuple(clock_lines),
        ))
    return findings


def _extract_brace_block(lines: list[str], start_idx: int) -> str:
    depth = 0
    started = False
    collected: list[str] = []
    for line in lines[start_idx:min(len(lines), start_idx + 40)]:
        collected.append(line)
        for ch in line:
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
        if started and depth <= 0:
            break
    return "\n".join(collected)


def scan_java_file(path: Path, rel_path: str) -> list[Finding]:
    findings: list[Finding] = []
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    code = strip_c_like_comments_and_strings(raw_text)
    lines = code.splitlines()

    is_physics_prod = "org/jfzr/physics/" in rel_path and "/src/test/" not in rel_path
    if is_physics_prod:
        trans_lines = [i for i, l in enumerate(lines, 1) if JAVA_TRANS_RE.search(l)]
        if trans_lines:
            funcs = sorted(set(JAVA_TRANS_RE.findall(code)))
            findings.append(Finding(
                file=rel_path,
                line=trans_lines[0],
                rule_id="JAVA_MATH_TRANSCENDENTAL",
                message=f"Platform-dependent java.lang.Math transcendental(s) {', '.join(funcs)} in physics package",
                remediation="Replace java.lang.Math.* transcendentals with StrictMath.* for bit-reproducible JVM results.",
                lines=tuple(trans_lines),
            ))

    unordered_vars: set[str] = set()
    decl_re = re.compile(
        r"\b(?:(?:Map|Set|HashMap|HashSet)\s*(?:<[^>]+>)?|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"(?:new\s+Hash(?:Map|Set)\b|Hash(?:Map|Set)\.newHash(?:Map|Set)\b)"
    )
    for match in decl_re.finditer(code):
        unordered_vars.add(match.group(1))

    iter_lines: list[int] = []
    for idx, line in enumerate(lines):
        for var in unordered_vars:
            iter_re = re.compile(
                rf"\bfor\s*\([^:]+:\s*(?:[A-Za-z_][A-Za-z0-9_]*\.)?{re.escape(var)}"
                rf"(?:\.(?:keySet|entrySet|values)\s*\(\s*\))?\s*\)"
            )
            stream_re = re.compile(rf"\b{re.escape(var)}\.(?:forEach|keySet\(\)\.stream|entrySet\(\)\.stream|values\(\)\.stream)\b")
            if not (iter_re.search(line) or (stream_re.search(line) and ".sorted(" not in line)):
                continue
            block = _extract_brace_block(lines, idx)
            # 排除纯拓扑/不变式校验（如 Epa.java / TrainingLabLayout.java / ExpandedExplorationNav.java）
            mutates_output = bool(re.search(r"\.(?:add|addAll|append|write|offer)\s*\(|\breturn\s+List\.|\bout\[|\bresult\[", block))
            is_validation_only = bool(re.search(r"\bthrow\s+new\b|\brequire\s*\(|\breturn\s+(?:false|null)\b", block)) and not mutates_output
            if mutates_output and not is_validation_only:
                iter_lines.append(idx + 1)

    if iter_lines:
        findings.append(Finding(
            file=rel_path,
            line=iter_lines[0],
            rule_id="JAVA_UNORDERED_ITER_OUTPUT",
            message="Unordered HashMap/HashSet iteration affects output collection order",
            remediation="Use LinkedHashMap/TreeMap/LinkedHashSet/TreeSet or sort keys deterministically before iterating.",
            lines=tuple(sorted(set(iter_lines))),
        ))
    return findings


def collect_scan_targets(repo: Path, server: Path | None) -> tuple[list[tuple[Path, str, str]], dict[str, int]]:
    targets: list[tuple[Path, str, str]] = []
    seen: set[Path] = set()
    counts = {"build_files": 0, "cpp_files": 0, "java_files": 0, "py_build_files": 0}

    def _add(p: Path, base: Path, kind: str) -> None:
        rp = p.resolve()
        if rp in seen or not p.is_file():
            return
        seen.add(rp)
        rel = p.relative_to(base).as_posix()
        targets.append((p, rel, kind))
        counts[kind] += 1

    def _walk_dir(root_dir: Path, base: Path) -> None:
        if not root_dir.is_dir():
            return
        for p in sorted(root_dir.rglob("*")):
            if not p.is_file():
                continue
            if p.name == "Makefile" or p.suffix in (".mk", ".sh"):
                _add(p, base, "build_files")
            elif p.suffix in CPP_SUFFIXES:
                _add(p, base, "cpp_files")
            elif p.suffix == ".java":
                _add(p, base, "java_files")
            elif p.suffix == ".py":
                _add(p, base, "py_build_files")

    has_standard_layout = any((repo / d).exists() for d in ("engine_physics_next", "zenith/physics", "tools/zenith_physics_tests"))
    if has_standard_layout:
        for sub in ("engine_physics_next", "zenith/physics", "tools/zenith_physics_tests"):
            _walk_dir(repo / sub, repo)
        win_build = repo / "tools/win22_native_build.py"
        if win_build.is_file():
            _add(win_build, repo, "py_build_files")
    else:
        _walk_dir(repo, repo)

    if server is not None and server.is_dir():
        _walk_dir(server / "physics_kernel", server)
        _walk_dir(server / "server-source/src/main/java/org/jfzr/physics", server)

    return targets, counts


def run_static_audit(repo: Path, server: Path | None) -> tuple[list[Finding], dict[str, int]]:
    targets, counts = collect_scan_targets(repo, server)
    findings: list[Finding] = []
    for path, rel, kind in targets:
        if kind == "build_files":
            findings.extend(scan_makefile(path, rel))
        elif kind == "py_build_files":
            findings.extend(scan_python_build_script(path, rel))
        elif kind == "cpp_files":
            findings.extend(scan_cpp_file(path, rel))
        elif kind == "java_files":
            findings.extend(scan_java_file(path, rel))
    findings.sort(key=lambda f: (f.file, f.line, f.rule_id))
    return findings, counts


# ---------------------------------------------------------------------------
# 600-frame 10x deterministic replay & cross-kernel verifier (pure Python IEEE-754)
# ---------------------------------------------------------------------------

def encode_controls(x: int, z: int, buttons: int, rtt: int, interp: int) -> int:
    ax = 2 if x == -1 else x
    az = 2 if z == -1 else z
    return (ax & 3) | ((az & 3) << 2) | ((buttons & 15) << 4) | ((rtt & 2047) << 8) | ((interp & 127) << 19)


def build_complex_duel_trace() -> list[tuple[int, int]]:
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
        a = encode_controls(direction, z, left, 220, 50)
        b = encode_controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = encode_controls(-1, 1, 1 if tick % 31 == 0 else 0, 2000, 100)
            b = encode_controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        if tick > 350:
            a = encode_controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
            b = encode_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    for tick in range(1001, 1281):
        a = encode_controls(1, -1, int(tick % 59 == 0), 80, 15)
        b = encode_controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append((a, b))
    return frames


def double_to_u64(val: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", val))[0]


def u64_to_double(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits & 0xFFFFFFFFFFFFFFFF))[0]


def ulp_diff(a_bits: int, b_bits: int) -> int:
    if a_bits == b_bits:
        return 0
    oa = (~a_bits) & 0xFFFFFFFFFFFFFFFF if (a_bits & 0x8000000000000000) else (a_bits | 0x8000000000000000)
    ob = (~b_bits) & 0xFFFFFFFFFFFFFFFF if (b_bits & 0x8000000000000000) else (b_bits | 0x8000000000000000)
    return oa - ob if oa >= ob else ob - oa


def perturb_double_ulps(val: float, ulps: int) -> float:
    if ulps == 0:
        return val
    return u64_to_double(double_to_u64(val) + ulps)


def _contact_sweep(normal: float, across: float, relaxation: float, mu: float) -> tuple[float, float]:
    corrected = normal + mu * math.sqrt(across * across)
    tn = -relaxation * corrected
    ta = -relaxation * across
    tangent = math.sqrt(ta * ta)
    if tangent <= mu * tn:
        return tn, ta
    if mu * tangent <= -tn:
        return 0.0, 0.0
    compression = (tn + mu * tangent) / (1.0 + mu * mu)
    scale = mu * compression / tangent
    return compression, scale * ta


class _PyActor:
    __slots__ = ("uid", "x", "z", "y", "vx", "vz", "vy", "s")

    def __init__(self, uid: int = 0, x: float = 0.0) -> None:
        self.uid = uid
        self.x = x
        self.z = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vz = 0.0
        self.vy = 0.0
        self.s = [MAX_HP, 100] + [0] * 16

    def clone(self) -> _PyActor:
        copy = _PyActor(self.uid, self.x)
        copy.z, copy.y = self.z, self.y
        copy.vx, copy.vz, copy.vy = self.vx, self.vz, self.vy
        copy.s = self.s.copy()
        return copy

    def held(self) -> bool:
        return (self.s[15] & 1) != 0

    def protected(self) -> bool:
        return self.s[3] != 0 or self.s[4] != 0

    def button(self, mask: int) -> bool:
        return ((self.s[17] >> 4) & mask) != 0

    def receive(self, word: int, tick: int) -> None:
        self.s[17] = word
        self.s[15] = 0
        rtt = (word >> 8) & 2047
        interp = word >> 19
        lag = ((rtt + 2 * interp) * 60) // 2000
        self.s[16] = min(tick, min(MAX_REWIND, lag))


class _PyFrame:
    __slots__ = ("tick", "counts", "left", "right")

    def __init__(self, uid_l: int = 0, uid_r: int = 0) -> None:
        self.tick = 0
        self.counts = [0] * 9
        self.left = _PyActor(uid_l, -0.65)
        self.right = _PyActor(uid_r, 0.65)

    def copy_from(self, prior: _PyFrame, first: int, second: int) -> None:
        self.tick = prior.tick + 1
        self.counts = prior.counts.copy()
        self.left = prior.left.clone()
        self.right = prior.right.clone()
        self.left.receive(first, self.tick)
        self.right.receive(second, self.tick)

    def pack(self) -> bytes:
        parts = [struct.pack("<IQ9i", 0x314C5544, self.tick, *self.counts)]
        for a in (self.left, self.right):
            parts.append(struct.pack("<Q6d", a.uid, a.x, a.z, a.y, a.vx, a.vz, a.vy))
            parts.append(struct.pack("<18I", *(v & 0xFFFFFFFF for v in a.s)))
        return b"".join(parts)


def _py_prepare(actor: _PyActor, counts: list[int]) -> None:
    s = actor.s
    if s[6] > 0:
        s[15] |= 1
        s[6] -= 1
        counts[5] += 1
        return
    s[2] += 1
    s[5] = 0
    s[1] = min(100, s[1] + 1)
    for k in (3, 4, 7, 8, 13):
        s[k] = max(0, s[k] - 1)
    if s[11] > 0:
        s[11] -= 1
        if s[11] == 0:
            s[9] = 0
            s[10] = 0
    if s[8] == 0 and actor.button(6):
        if actor.button(2):
            s[3] = 5
        else:
            s[4] = 3
        s[8] = 24
    if not actor.protected() and actor.button(1) and s[7] == 0 and s[1] >= 10:
        s[15] |= 2
        s[7] = 8
        s[5] = 1
        s[1] -= 10
        counts[2] += 1


def _py_bound(actor: _PyActor, counts: list[int]) -> bool:
    clamped = False
    if abs(actor.x) > 12.0:
        actor.x = 12.0 if actor.x > 0 else -12.0
        actor.vx = 0.0
        counts[8] += 1
        clamped = True
    if abs(actor.z) > 12.0:
        actor.z = 12.0 if actor.z > 0 else -12.0
        actor.vz = 0.0
        counts[8] += 1
        clamped = True
    return clamped


def _py_zero_normal_x(a: _PyActor, b: _PyActor) -> float:
    if a.held():
        return -1.0 if b.x + 0.76 > 12.0 else 1.0
    if b.held():
        return -1.0 if a.x - 0.76 < -12.0 else 1.0
    return -1.0 if a.x + 0.76 > 12.0 else 1.0


def _py_move(frame: _PyFrame) -> None:
    a, b = frame.left, frame.right
    for actor in (a, b):
        if actor.held():
            continue
        w = actor.s[17]
        ax = -1 if (w & 3) == 2 else (w & 3)
        az = -1 if ((w >> 2) & 3) == 2 else ((w >> 2) & 3)
        scale = 0.7071067811865476 if (ax != 0 and az != 0) else 1.0
        speed = 9.0 if actor.s[3] > 0 else 0.45
        retain = 0.0 if actor.s[3] > 0 else 0.93
        actor.vx = retain * actor.vx + ax * scale * speed
        actor.vz = retain * actor.vz + az * scale * speed
        actor.vy -= 9.80665 * DT
        actor.y += actor.vy * DT
        if actor.y < 0.0:
            actor.y = 0.0
            actor.vy = 0.0
        actor.x += actor.vx * DT
        actor.z += actor.vz * DT
    _py_bound(a, frame.counts)
    _py_bound(b, frame.counts)
    _py_contact(frame)
    ca = _py_bound(a, frame.counts)
    cb = _py_bound(b, frame.counts)
    if ca or cb:
        _py_resolve_residual(frame, ca, cb)
        _py_bound(a, frame.counts)
        _py_bound(b, frame.counts)


def _py_contact(frame: _PyFrame) -> None:
    a, b = frame.left, frame.right
    if (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
        return
    dx, dz = b.x - a.x, b.z - a.z
    sq = dx * dx + dz * dz
    if sq >= 0.76 * 0.76:
        return
    dist = math.sqrt(sq)
    nx = dx / dist if dist > 0.0 else _py_zero_normal_x(a, b)
    nz = dz / dist if dist > 0.0 else 0.0
    mass = 1.0 if (a.held() or b.held()) else 0.5
    push = (0.76 - dist) * mass
    frame.counts[0] += 1
    if not a.held():
        a.x -= nx * push
        a.z -= nz * push
    if not b.held():
        b.x += nx * push
        b.z += nz * push
    rvx = (0.0 if b.held() else b.vx) - (0.0 if a.held() else a.vx)
    rvz = (0.0 if b.held() else b.vz) - (0.0 if a.held() else a.vz)
    dn, da = _contact_sweep(rvx * nx + rvz * nz, rvz * nx - rvx * nz, mass, 0.42)
    if dn == 0.0 and da == 0.0:
        return
    px = dn * nx - da * nz
    pz = dn * nz + da * nx
    if not a.held():
        a.vx -= px
        a.vz -= pz
    if not b.held():
        b.vx += px
        b.vz += pz
    if da != 0.0:
        frame.counts[1] += 1


def _py_resolve_residual(frame: _PyFrame, ca: bool, cb: bool) -> None:
    a, b = frame.left, frame.right
    if (a.held() and b.held()) or abs(a.y - b.y) > 1.0:
        return
    dx, dz = b.x - a.x, b.z - a.z
    sq = dx * dx + dz * dz
    if sq >= 0.76 * 0.76:
        return
    dist = math.sqrt(sq)
    nx = dx / dist if dist > 0.0 else _py_zero_normal_x(a, b)
    nz = dz / dist if dist > 0.0 else 0.0
    if a.held() or (ca and not cb and not b.held()):
        ux = -nx if abs(a.x + nx * 0.76) > 12.0 else nx
        uz = -nz if abs(a.z + nz * 0.76) > 12.0 else nz
        b.x, b.z = a.x + ux * 0.76, a.z + uz * 0.76
    else:
        ux = nx if abs(b.x - nx * 0.76) > 12.0 else -nx
        uz = nz if abs(b.z - nz * 0.76) > 12.0 else -nz
        a.x, a.z = b.x + ux * 0.76, b.z + uz * 0.76


def _py_overlap(start: _PyFrame, end: _PyFrame) -> bool:
    h = start.right.y - start.left.y
    dh = (end.right.y - end.left.y) - h
    lo, hi = 0.0, 1.0
    if dh != 0.0:
        enter = (-1.4 - h) / dh
        leave = (1.4 - h) / dh
        lo = max(lo, min(enter, leave))
        hi = min(hi, max(enter, leave))
        if lo > hi:
            return False
    elif abs(h) > 1.4:
        return False
    x = start.right.x - start.left.x
    z = start.right.z - start.left.z
    dx = (end.right.x - end.left.x) - x
    dz = (end.right.z - end.left.z) - z
    speed = dx * dx + dz * dz
    nearest = -(x * dx + z * dz) / speed if speed > 0.0 else lo
    at = min(hi, max(lo, nearest))
    x += at * dx
    z += at * dz
    return x * x + z * z <= 1.8 * 1.8


def _py_escape(frame: _PyFrame) -> bool:
    def _req(a: _PyActor) -> bool:
        s = a.s
        ready = s[12] >= 28 and s[14] < 2 and s[13] == 0
        return a.button(8) and ready and (s[10] > MAX_HP * 28 // 100 or s[9] > 10)

    left_req, right_req = _req(frame.left), _req(frame.right)
    if not left_req and not right_req:
        return False
    for actor, used, rx in ((frame.left, left_req, -2.0), (frame.right, right_req, 2.0)):
        actor.x, actor.y, actor.z = rx, 0.0, 0.0
        actor.vx, actor.vy, actor.vz = 0.0, 0.0, 0.0
        for k in (6, 9, 11, 10, 3, 4, 5):
            actor.s[k] = 0
        if used:
            actor.s[12] = 0
            actor.s[14] += 1
            actor.s[13] = 45 * 60
            actor.s[15] = 16
            frame.counts[6] += 1
    return True


def _py_score(source: _PyActor, target: _PyActor, counts: list[int]) -> None:
    d = target.s
    lost = min(d[0], min(600, MAX_LOSS - d[10]))
    if lost < 600 and d[0] >= 600:
        d[15] |= 32
        counts[7] += 1
    if lost <= 0:
        return
    source.s[15] |= 8
    source.s[6] = max(3, source.s[6])
    d[6] = max(5, d[6])
    d[0] -= lost
    d[10] += lost
    d[9] += 1
    d[11] = COMBO_LIFETIME
    credit = (lost * 100) // MAX_HP + (1 if target.y > 0.0 else 0)
    d[12] = min(28, d[12] + credit)
    if d[5] == 0 and not target.held():
        target.vy = 2.4
    counts[3] += 1


class PyDuelArena:
    def __init__(self, first: int, second: int, inject_ulp: int = 0) -> None:
        self.ring = [_PyFrame(first, second) for _ in range(RING_WINDOW)]
        self.current = 0
        self.inject_ulp = inject_ulp

    def _slot(self, tick: int) -> _PyFrame:
        return self.ring[tick & (RING_WINDOW - 1)]

    def _eligible(self, nxt: _PyFrame, is_left: bool) -> bool:
        src = nxt.left if is_left else nxt.right
        tgt = nxt.right if is_left else nxt.left
        if (src.s[15] & 2) == 0:
            return False
        start = self.current - src.s[16]
        matched = False
        protected_seat = False
        at = self.current
        while True:
            now = self._slot(at)
            if (now.left.s[15] | now.right.s[15]) & 16:
                break
            opp = now.right if is_left else now.left
            protected_seat = protected_seat or opp.protected()
            prior = self._slot(at - 1) if at > start else now
            matched = matched or _py_overlap(prior, now)
            if at == start:
                break
            at -= 1
        if matched and protected_seat:
            tgt.s[15] |= 4
            nxt.counts[4] += 1
        return matched and not protected_seat

    def step(self, a: int, b: int) -> bytes:
        nxt = self._slot(self.current + 1)
        nxt.copy_from(self._slot(self.current), a, b)
        self.current += 1
        if not (nxt.left.s[0] == 0 or nxt.right.s[0] == 0 or _py_escape(nxt)):
            _py_prepare(nxt.left, nxt.counts)
            _py_prepare(nxt.right, nxt.counts)
            _py_move(nxt)
            if self.inject_ulp and self.current == 700:
                nxt.left.x = perturb_double_ulps(nxt.left.x, self.inject_ulp)
            first = self._eligible(nxt, True)
            second = self._eligible(nxt, False)
            if first:
                _py_score(nxt.left, nxt.right, nxt.counts)
            if second:
                _py_score(nxt.right, nxt.left, nxt.counts)
        return nxt.pack()


def run_python_replay(frames: list[tuple[int, int]], inject_ulp: int = 0) -> bytes:
    arena = PyDuelArena(*OWNERS, inject_ulp=inject_ulp)
    raw = bytearray()
    for a, b in frames:
        raw.extend(arena.step(a, b))
    return bytes(raw[-WINDOW_FRAMES * FRAME_BYTES:])


def max_frame_ulp_diff(ref_bytes: bytes, cand_bytes: bytes) -> int:
    if ref_bytes == cand_bytes:
        return 0
    max_ulp = 0
    double_offsets = (56, 64, 72, 80, 88, 96, 184, 192, 200, 208, 216, 224)
    count = min(len(ref_bytes), len(cand_bytes)) // FRAME_BYTES
    for idx in range(count):
        base = idx * FRAME_BYTES
        for off in double_offsets:
            rb = struct.unpack_from("<Q", ref_bytes, base + off)[0]
            cb = struct.unpack_from("<Q", cand_bytes, base + off)[0]
            diff = ulp_diff(rb, cb)
            if diff > max_ulp:
                max_ulp = diff
    return max_ulp


def run_cpp_replay(repo: Path, frames: list[tuple[int, int]], library_path: Path | None) -> bytes | None:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        lib_file = library_path
        if lib_file is None:
            gpp = shutil.which("g++")
            bridge = repo / "engine_physics_next/zenith_bridge.cpp"
            arena_cpp = repo / "engine_physics_next/zenith_arena.cpp"
            if not (gpp and bridge.is_file() and arena_cpp.is_file()):
                return None
            lib_file = td_path / "libzenith_arena_gate.so"
            subprocess.run(
                [
                    gpp, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math",
                    "-fno-associative-math", "-fPIC", "-shared", str(bridge), str(arena_cpp),
                    "-o", str(lib_file),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        lib = ct.CDLL(str(lib_file.resolve()))
        lib.kpu_duel_create.argtypes = [ct.c_uint64, ct.c_uint64, ct.c_uint32]
        lib.kpu_duel_create.restype = ct.c_void_p
        lib.kpu_duel_step.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_uint32]
        lib.kpu_duel_step.restype = ct.c_int
        lib.kpu_duel_history.argtypes = [ct.c_void_p, ct.c_uint64, ct.c_void_p, ct.c_uint32]
        lib.kpu_duel_history.restype = ct.c_uint32
        lib.kpu_duel_release.argtypes = [ct.c_void_p]
        lib.kpu_duel_release.restype = None
        room = lib.kpu_duel_create(OWNERS[0], OWNERS[1], 0)
        if not room:
            raise RuntimeError("kpu_duel_create returned null")
        buf = (ct.c_ubyte * FRAME_BYTES)()
        raw = bytearray()
        try:
            for tick, (a, b) in enumerate(frames, 1):
                if lib.kpu_duel_step(room, a, b) != 1:
                    raise RuntimeError(f"kpu_duel_step failed at tick {tick}")
                if lib.kpu_duel_history(room, tick, buf, FRAME_BYTES) != FRAME_BYTES:
                    raise RuntimeError(f"kpu_duel_history failed at tick {tick}")
                raw.extend(bytes(buf))
        finally:
            lib.kpu_duel_release(room)
        return bytes(raw[-WINDOW_FRAMES * FRAME_BYTES:])


def run_java_replay(repo: Path, server: Path | None, frames: list[tuple[int, int]]) -> bytes | None:
    if server is None:
        return None
    javac, java = shutil.which("javac"), shutil.which("java")
    oracle = repo / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    arena_dir = server / "server-source/src/main/java/org/jfzr/pvp/arena"
    java_srcs = [arena_dir / f"{n}.java" for n in ("DuelFrame", "DuelMotion", "DuelTimeline")]
    if not (javac and java and oracle.is_file() and all(s.is_file() for s in java_srcs)):
        return None
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        classes = td_path / "classes"
        classes.mkdir()
        src_root = server / "server-source/src/main/java"
        subprocess.run(
            [
                javac, "--release", "21", "-encoding", "UTF-8",
                "-sourcepath", str(src_root), "-d", str(classes),
                *(str(s) for s in java_srcs), str(oracle),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        in_file = td_path / "input.bin"
        out_file = td_path / "output.bin"
        payload = bytearray(struct.pack("<2Q", *OWNERS))
        for a, b in frames:
            payload.extend(struct.pack("<2I", a, b))
        in_file.write_bytes(payload)
        subprocess.run(
            [java, "-Xmx512m", "-cp", str(classes), "PracticeRecordingOracle", str(in_file), str(out_file)],
            check=True,
            capture_output=True,
            text=True,
        )
        return out_file.read_bytes()[-WINDOW_FRAMES * FRAME_BYTES:]


def run_replay_verification(
    repo: Path,
    server: Path | None,
    repeats: int = 10,
    inject_ulp: int = 0,
    cross_kernel: bool = False,
    library_path: Path | None = None,
) -> tuple[dict, list[Finding]]:
    frames = build_complex_duel_trace()
    reference_bytes = run_python_replay(frames, inject_ulp=0)
    ref_sha = hashlib.sha256(reference_bytes).hexdigest()
    digests: list[str] = []
    findings: list[Finding] = []
    max_ulp = 0

    for run_idx in range(repeats):
        cand_bytes = run_python_replay(frames, inject_ulp=inject_ulp)
        digest = hashlib.sha256(cand_bytes).hexdigest()
        digests.append(digest)
        if cand_bytes != reference_bytes:
            max_ulp = max(max_ulp, max_frame_ulp_diff(reference_bytes, cand_bytes))

    if max_ulp > 1:
        findings.append(Finding(
            file="replay/600_frame_window",
            line=700,
            rule_id="REPLAY_ULP_DRIFT",
            message=f"600-frame replay exceeded 1 ULP drift bound (max_ulp_diff={max_ulp})",
            remediation="Inspect floating-point contraction, rounding mode, or step equation divergence.",
        ))
    if any(d != GOLDEN_SHA256 for d in digests) or ref_sha != GOLDEN_SHA256:
        findings.append(Finding(
            file="replay/600_frame_window",
            line=WINDOW_FRAMES,
            rule_id="REPLAY_HASH_MISMATCH",
            message=f"600-frame replay SHA-256 mismatch: observed={digests[0]} expected={GOLDEN_SHA256}",
            remediation="Restore bit-exact IEEE-754 step parity against the frozen golden replay digest.",
        ))

    kernels: dict[str, dict] = {
        "python_ref": {"sha256": digests[0], "repeats": repeats, "consistent": len(set(digests)) == 1},
    }
    if cross_kernel or library_path is not None:
        cpp_bytes = run_cpp_replay(repo, frames, library_path)
        if cpp_bytes is not None:
            cpp_sha = hashlib.sha256(cpp_bytes).hexdigest()
            cpp_ulp = max_frame_ulp_diff(reference_bytes, cpp_bytes)
            kernels["cpp_native"] = {"sha256": cpp_sha, "max_ulp_diff": cpp_ulp, "match": cpp_sha == GOLDEN_SHA256}
            if cpp_sha != GOLDEN_SHA256 or cpp_ulp > 1:
                findings.append(Finding(
                    file="engine_physics_next/zenith_arena.cpp",
                    line=1,
                    rule_id="CROSS_KERNEL_MISMATCH",
                    message=f"C++ native replay mismatch: sha256={cpp_sha}, max_ulp_diff={cpp_ulp}",
                    remediation="Align C++ native build flags (-ffp-contract=off -fno-fast-math) and DuelTimeline equations.",
                ))
    if cross_kernel and server is not None:
        java_bytes = run_java_replay(repo, server, frames)
        if java_bytes is not None:
            java_sha = hashlib.sha256(java_bytes).hexdigest()
            java_ulp = max_frame_ulp_diff(reference_bytes, java_bytes)
            kernels["java_oracle"] = {"sha256": java_sha, "max_ulp_diff": java_ulp, "match": java_sha == GOLDEN_SHA256}
            if java_sha != GOLDEN_SHA256 or java_ulp > 1:
                findings.append(Finding(
                    file="tools/zenith_physics_tests/PracticeRecordingOracle.java",
                    line=1,
                    rule_id="CROSS_KERNEL_MISMATCH",
                    message=f"Java PracticeRecordingOracle mismatch: sha256={java_sha}, max_ulp_diff={java_ulp}",
                    remediation="Align Java DuelTimeline with C++ Arena and Python reference kernel.",
                ))

    report = {
        "golden_sha256": GOLDEN_SHA256,
        "reference_sha256": ref_sha,
        "repeats": repeats,
        "all_equal_golden": all(d == GOLDEN_SHA256 for d in digests),
        "max_ulp_diff": max_ulp,
        "kernels": kernels,
    }
    return report, findings


def evaluate_gate(
    repo: Path,
    server: Path | None = None,
    mode: str = "ratchet",
    repeats: int = 10,
    skip_replay: bool = False,
    skip_static: bool = False,
    inject_ulp: int = 0,
    cross_kernel: bool = False,
    library_path: Path | None = None,
) -> tuple[int, dict]:
    static_findings: list[Finding] = []
    scan_counts: dict[str, int] = {}
    if not skip_static:
        static_findings, scan_counts = run_static_audit(repo, server)

    replay_report: dict | None = None
    replay_findings: list[Finding] = []
    if not skip_replay:
        replay_report, replay_findings = run_replay_verification(
            repo=repo,
            server=server,
            repeats=repeats,
            inject_ulp=inject_ulp,
            cross_kernel=cross_kernel,
            library_path=library_path,
        )

    baseline_warnings: list[Finding] = []
    blocking_violations: list[Finding] = []
    for f in static_findings:
        if mode == "ratchet" and f.rule_id not in NEVER_EXEMPT_RULES and f.fingerprint in HISTORICAL_BASELINE:
            baseline_warnings.append(f)
        else:
            blocking_violations.append(f)
    blocking_violations.extend(replay_findings)

    exit_code = 1 if blocking_violations else 0
    payload = {
        "mode": mode,
        "exit_code": exit_code,
        "scan_counts": scan_counts,
        "static_total": len(static_findings),
        "baseline_warnings_count": len(baseline_warnings),
        "blocking_violations_count": len(blocking_violations),
        "baseline_warnings": [asdict(f) for f in baseline_warnings],
        "blocking_violations": [asdict(f) for f in blocking_violations],
        "replay": replay_report,
    }
    return exit_code, payload


def format_human_report(payload: dict) -> str:
    lines = [
        f"[physics-determinism-gate] mode={payload['mode']} exit={payload['exit_code']}",
        f"  scanned={payload['scan_counts']} static_total={payload['static_total']} "
        f"baseline_warnings={payload['baseline_warnings_count']} blocking={payload['blocking_violations_count']}",
    ]
    if payload["replay"]:
        r = payload["replay"]
        lines.append(
            f"  replay: golden={r['golden_sha256']} repeats={r['repeats']} "
            f"ok={r['all_equal_golden']} max_ulp={r['max_ulp_diff']} kernels={list(r['kernels'].keys())}"
        )
    for item in payload["blocking_violations"]:
        lines.append(f"  [RED] {item['rule_id']} {item['file']}:{item['line']} - {item['message']}")
        lines.append(f"        fix: {item['remediation']}")
    if payload["mode"] == "ratchet" and payload["baseline_warnings"]:
        lines.append(f"  [RATCHET-DEBT] {len(payload['baseline_warnings'])} known historical items tracked (0 new allowed).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Physics replay determinism static ratchet & 600-frame replay gate")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Client repository root (kritika123)")
    parser.add_argument("--server", type=Path, default=None, help="Optional server repository root (kritika_zero)")
    parser.add_argument("--mode", choices=("ratchet", "strict"), default="ratchet")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--skip-replay", action="store_true")
    parser.add_argument("--skip-static", action="store_true")
    parser.add_argument("--cross-kernel", action="store_true", help="Also run C++ native and Java oracle replays")
    parser.add_argument("--library", type=Path, default=None, help="Optional prebuilt C++ arena library path")
    parser.add_argument("--inject-ulp", type=int, default=0, help="Inject N-ULP step offset for red-light testing")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    exit_code, payload = evaluate_gate(
        repo=args.repo.resolve(),
        server=args.server.resolve() if args.server else None,
        mode=args.mode,
        repeats=args.repeats,
        skip_replay=args.skip_replay,
        skip_static=args.skip_static,
        inject_ulp=args.inject_ulp,
        cross_kernel=args.cross_kernel,
        library_path=args.library.resolve() if args.library else None,
    )
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(format_human_report(payload))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
