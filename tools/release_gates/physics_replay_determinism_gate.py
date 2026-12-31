# 【模块职责】独立物理确定性发布门禁：红灯上报主干构建与清单损坏，并在隔离目录执行 C++/Java 跨语言神谕比特一致校验。
# 【上游入口与下游输出】命令行接收仓库根与可选服务端路径，输出结构化 JSON 报告与退出码，不修改任何仓库源码。
# 【线程模型与不变量】单进程串行编译与校验；所有临时产物落于独立临时目录并自动清理，严禁污染源码树或吞错放行。
# 【安全修改指南】仅通过命令行开关控制隔离探针与已知主干放行；变更后运行 test_l199_physics_replay_determinism_gate.py 复核。
from __future__ import annotations

import argparse
import ast
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKENDS = ("scalar", "sse2", "avx2")
STATE_BYTES = 304
DUEL_STATES_COUNT = 21000
RECORDING_FRAMES_COUNT = 1280
CPP_FLAGS = ("-std=c++20", "-O3", "-Wall", "-Wextra", "-Werror")
STRICT_FP_FLAGS = ("-ffp-contract=off", "-fno-fast-math", "-fno-associative-math")
JAVA_MAIN_CLASSES = ("DuelFrame.java", "DuelMotion.java", "DuelTimeline.java", "PracticeStyle.java")
JAVA_ARENA_SUBPATH = Path("server-source/src/main/java/org/jfzr/pvp/arena")
JAVA_TEST_SUBPATH = Path("server-source/src/test/java/org/jfzr/pvp/arena/DuelReplay.java")
ORACLE_JAVA_SUBPATH = Path("tools/zenith_physics_tests/PracticeRecordingOracle.java")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def strip_cpp_comments_and_strings(source: str) -> str:
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
        re.DOTALL,
    )
    return pattern.sub(lambda m: "\n" * m.group(0).count("\n"), source)


def extract_sweep_function(text: str) -> str:
    start = text.find("inline Sweep sweep(")
    if start < 0:
        return ""
    next_fn = text.find("\ninline ", start + 1)
    return text[start:] if next_fn < 0 else text[start:next_fn]


def probe_sweep_hpp(repo_root: Path) -> dict:
    target = repo_root / "zenith/physics/sweep.hpp"
    rel = "zenith/physics/sweep.hpp"
    if not target.is_file():
        return {"id": "sweep_hpp_breakage", "file": rel, "status": "RED_LIGHT", "issues": ["missing_file"]}
    body = strip_cpp_comments_and_strings(extract_sweep_function(target.read_text(encoding="utf-8")))
    issues: list[str] = []
    for var in ("armA", "armB", "hasSpin"):
        decls = re.findall(rf"\bconst\s+(?:double|bool)\s+{var}\s*=", body)
        if len(decls) > 1:
            issues.append(f"duplicate_declaration:{var}({len(decls)})")
    if re.search(r"\bconst\s+double\s+epsilon\s*=", body):
        uses = re.findall(r"(?<!\.)\bepsilon\b", body)
        if len(uses) <= 1:
            issues.append("unused_variable:epsilon")
    adv_pos = body.find("advanceSweepStep(")
    if adv_pos >= 0 and "result.fraction = std::min(1., result.fraction + dt)" in body[adv_pos:]:
        issues.append("double_step_advance_after_advanceSweepStep")
    status = "RED_LIGHT" if issues else "GREEN"
    return {"id": "sweep_hpp_breakage", "file": rel, "status": status, "issues": issues}


def probe_authored_scene_cpp(repo_root: Path) -> dict:
    target = repo_root / "engine_physics_next/kpu_authored_scene_v1.cpp"
    rel = "engine_physics_next/kpu_authored_scene_v1.cpp"
    if not target.is_file():
        return {"id": "authored_scene_namespace", "file": rel, "status": "RED_LIGHT", "issues": ["missing_file"]}
    cleaned = strip_cpp_comments_and_strings(target.read_text(encoding="utf-8"))
    issues: list[str] = []
    depth = 0
    for lineno, line in enumerate(cleaned.splitlines(), 1):
        if line.lstrip().startswith("#include") and depth > 0:
            issues.append(f"include_inside_open_namespace:line_{lineno}")
        depth += line.count("{") - line.count("}")
    if depth != 0:
        issues.append(f"unbalanced_braces:net_depth_{depth}")
    status = "RED_LIGHT" if issues else "GREEN"
    return {"id": "authored_scene_namespace", "file": rel, "status": status, "issues": issues}


def _collect_string_literals(node: ast.AST) -> set[str]:
    values: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            values.add(child.value)
    return values


def probe_arena_check_py(repo_root: Path) -> dict:
    target = repo_root / "tools/zenith_physics_tests/arena_check.py"
    rel = "tools/zenith_physics_tests/arena_check.py"
    if not target.is_file():
        return {"id": "arena_check_java_manifest", "file": rel, "status": "RED_LIGHT", "issues": ["missing_file"]}
    tree = ast.parse(target.read_text(encoding="utf-8"), filename=str(target))
    java_fn = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "java_files"),
        None,
    )
    if java_fn is None:
        return {"id": "arena_check_java_manifest", "file": rel, "status": "RED_LIGHT", "issues": ["missing_java_files_fn"]}
    literals = _collect_string_literals(java_fn)
    has_style = any("PracticeStyle" in text for text in literals)
    issues = [] if has_style else ["missing_PracticeStyle_java_in_java_files"]
    status = "RED_LIGHT" if issues else "GREEN"
    return {"id": "arena_check_java_manifest", "file": rel, "status": status, "issues": issues}


def run_head_breakage_probes(repo_root: Path) -> list[dict]:
    return [
        probe_sweep_hpp(repo_root),
        probe_authored_scene_cpp(repo_root),
        probe_arena_check_py(repo_root),
    ]


def check_toolchain(which_fn=shutil.which) -> list[str]:
    return [tool for tool in ("g++", "javac", "java") if not which_fn(tool)]


def resolve_server_java_files(
    server_repo: Path, include_practice_style: bool = True
) -> tuple[list[Path], list[str]]:
    names = JAVA_MAIN_CLASSES if include_practice_style else JAVA_MAIN_CLASSES[:-1]
    main_files = [server_repo / JAVA_ARENA_SUBPATH / name for name in names]
    test_file = server_repo / JAVA_TEST_SUBPATH
    candidates = [*main_files, test_file]
    missing = [str(p) for p in candidates if not p.is_file()]
    return candidates, missing


def run_checked_command(cmd: list[str], cwd: Path) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout)[-2000:]
        raise RuntimeError(f"command failed (rc={proc.returncode}): {' '.join(cmd[:4])}: {detail}")
    return proc.stdout


def build_isolated_native(repo_root: Path, work_dir: Path) -> tuple[Path, Path]:
    engine = repo_root / "engine_physics_next"
    tests = repo_root / "tools/zenith_physics_tests"
    library = work_dir / "libkritika_physics_next.so"
    room_bin = work_dir / "room"
    lib_cmd = [
        "g++", *CPP_FLAGS, *STRICT_FP_FLAGS, "-fPIC", "-shared",
        str(engine / "zenith_bridge.cpp"), str(engine / "zenith_arena.cpp"),
        "-o", str(library),
    ]
    run_checked_command(lib_cmd, work_dir)
    room_cmd = [
        "g++", *CPP_FLAGS, *STRICT_FP_FLAGS, "-I", str(engine),
        str(tests / "arena_check.cpp"), "-L", str(work_dir), "-lkritika_physics_next",
        "-Wl,-rpath,$ORIGIN", "-o", str(room_bin),
    ]
    run_checked_command(room_cmd, work_dir)
    return library, room_bin


def build_isolated_java(
    repo_root: Path, server_repo: Path, work_dir: Path, include_practice_style: bool = True
) -> tuple[Path, list[Path]]:
    java_files, missing = resolve_server_java_files(server_repo, include_practice_style)
    if missing:
        raise FileNotFoundError(f"missing server java sources: {', '.join(missing)}")
    oracle = repo_root / ORACLE_JAVA_SUBPATH
    if not oracle.is_file():
        raise FileNotFoundError(f"missing oracle java source: {oracle}")
    classes = work_dir / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    sources = [*java_files, oracle]
    cmd = [
        "javac", "-J-Xmx512m", "--release", "21", "-Xlint:all", "-Werror",
        "-encoding", "UTF-8", "-d", str(classes), *(str(s) for s in sources),
    ]
    run_checked_command(cmd, work_dir)
    return classes, sources


def _load_physics_helpers(repo_root: Path):
    tools_dir = str(repo_root / "tools")
    tests_dir = str(repo_root / "tools/zenith_physics_tests")
    for entry in (tools_dir, tests_dir):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    import arena_inputs
    import zenith_physics
    import zenith_physics_duel
    return arena_inputs, zenith_physics, zenith_physics_duel


def _build_recording_frames(arena_inputs, zenith_physics_duel) -> list[list[int]]:
    frames = list(arena_inputs.full_trace())
    controls = zenith_physics_duel.controls
    for tick in range(1001, RECORDING_FRAMES_COUNT + 1):
        a = controls(1, -1, int(tick % 59 == 0), 80, 15)
        b = controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append([a, b])
    return frames


def _available_backends(library: Path, zenith_physics, zenith_physics_duel) -> tuple[int, list[str]]:
    native = zenith_physics.bind(library).library
    zenith_physics_duel.configure(native)
    mask = int(native.kpu_duel_backends())
    modes = [name for idx, name in enumerate(BACKENDS) if mask & (1 << idx)]
    return mask, modes


def run_duel_21000_oracle(
    work_dir: Path, room_bin: Path, classes: Path, modes: list[str], arena_inputs
) -> dict:
    source = work_dir / "input.bin"
    arena_inputs.save(source)
    digests: dict[str, str] = {}
    expected_bytes = DUEL_STATES_COUNT * STATE_BYTES
    for mode in modes:
        states = work_dir / f"duel_{mode}.bin"
        timings = work_dir / f"duel_{mode}.ns"
        run_checked_command([str(room_bin), str(source), str(states), str(timings), str(BACKENDS.index(mode))], work_dir)
        if states.stat().st_size != expected_bytes:
            raise RuntimeError(f"duel {mode} state size mismatch: {states.stat().st_size}")
        digests[mode] = sha256_file(states)
    java_states = work_dir / "duel_java.bin"
    java_timings = work_dir / "duel_java.ns"
    java_cmd = [
        "java", "-Xmx512m", "-cp", str(classes),
        "org.jfzr.pvp.arena.DuelReplay", str(source), str(java_states), str(java_timings),
    ]
    run_checked_command(java_cmd, work_dir)
    if java_states.stat().st_size != expected_bytes:
        raise RuntimeError(f"duel java state size mismatch: {java_states.stat().st_size}")
    digests["java"] = sha256_file(java_states)
    unique = set(digests.values())
    return {
        "states": DUEL_STATES_COUNT,
        "sha256_by_backend": digests,
        "bit_exact_match": len(unique) == 1,
        "consensus_sha256": next(iter(unique)) if len(unique) == 1 else None,
    }


def _run_native_recording(native, owners: list[int], frames: list[list[int]], mode_idx: int) -> str:
    room = native.kpu_duel_create(owners[0], owners[1], mode_idx)
    if not room:
        raise RuntimeError(f"kpu_duel_create failed for mode {mode_idx}")
    buf = (ct.c_uint8 * STATE_BYTES)()
    digest = hashlib.sha256()
    try:
        for tick, pair in enumerate(frames, 1):
            if native.kpu_duel_step(room, pair[0], pair[1]) != 1:
                raise RuntimeError(f"kpu_duel_step failed at tick {tick}")
            if native.kpu_duel_history(room, tick, buf, STATE_BYTES) != STATE_BYTES:
                raise RuntimeError(f"kpu_duel_history failed at tick {tick}")
            digest.update(bytes(buf))
    finally:
        native.kpu_duel_release(room)
    return digest.hexdigest()


def run_recording_1280_oracle(
    work_dir: Path, library: Path, classes: Path, modes: list[str], helpers
) -> dict:
    arena_inputs, zenith_physics, zenith_physics_duel = helpers
    frames = _build_recording_frames(arena_inputs, zenith_physics_duel)
    if len(frames) != RECORDING_FRAMES_COUNT:
        raise RuntimeError(f"unexpected recording frame count: {len(frames)}")
    practice_in = work_dir / "practice.bin"
    with practice_in.open("wb") as stream:
        stream.write(struct.pack("<2Q", *arena_inputs.OWNERS))
        for left, right in frames:
            stream.write(struct.pack("<2I", left, right))
    native = zenith_physics.bind(library).library
    zenith_physics_duel.configure(native)
    digests = {
        mode: _run_native_recording(native, arena_inputs.OWNERS, frames, BACKENDS.index(mode))
        for mode in modes
    }
    java_out = work_dir / "recording_java.bin"
    java_cmd = [
        "java", "-Xmx512m", "-cp", str(classes),
        "PracticeRecordingOracle", str(practice_in), str(java_out),
    ]
    printed = int(run_checked_command(java_cmd, work_dir).strip())
    if printed != RECORDING_FRAMES_COUNT or java_out.stat().st_size != RECORDING_FRAMES_COUNT * STATE_BYTES:
        raise RuntimeError(f"Java PracticeRecordingOracle frame/size mismatch: {printed}")
    digests["java"] = sha256_file(java_out)
    unique = set(digests.values())
    return {
        "frames": RECORDING_FRAMES_COUNT,
        "sha256_by_backend": digests,
        "bit_exact_match": len(unique) == 1,
        "consensus_sha256": next(iter(unique)) if len(unique) == 1 else None,
    }


def run_isolated_probe(repo_root: Path, server_repo: Path | None, which_fn=shutil.which) -> dict:
    missing_tools = check_toolchain(which_fn)
    if missing_tools:
        return {"status": "BLOCKED_MISSING_TOOLCHAIN", "missing_tools": missing_tools}
    if server_repo is None or not server_repo.is_dir():
        return {"status": "BLOCKED_MISSING_SERVER_REPO", "server_repo": str(server_repo)}
    _, missing_java = resolve_server_java_files(server_repo, include_practice_style=True)
    if missing_java:
        return {"status": "BLOCKED_MISSING_SERVER_REPO", "missing_files": missing_java}
    with tempfile.TemporaryDirectory(prefix="physics_replay_gate_") as tmp:
        work_dir = Path(tmp)
        library, room_bin = build_isolated_native(repo_root, work_dir)
        classes, _ = build_isolated_java(repo_root, server_repo, work_dir, include_practice_style=True)
        helpers = _load_physics_helpers(repo_root)
        mask, modes = _available_backends(library, helpers[1], helpers[2])
        duel_res = run_duel_21000_oracle(work_dir, room_bin, classes, modes, helpers[0])
        rec_res = run_recording_1280_oracle(work_dir, library, classes, modes, helpers)
    ok = duel_res["bit_exact_match"] and rec_res["bit_exact_match"] and len(modes) >= 1
    return {
        "status": "GREEN" if ok else "RED_LIGHT",
        "backend_mask": mask,
        "cpp_backends": modes,
        "duel_21000": duel_res,
        "recording_1280": rec_res,
    }


def _resolve_default_server_repo(repo_root: Path, explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit.resolve()
    env_path = os.environ.get("KRITIKA_ZERO_ROOT")
    if env_path:
        return Path(env_path).resolve()
    sibling = repo_root.parent / "kritika_zero"
    return sibling.resolve() if sibling.is_dir() else None


def _resolve_verdict(
    iso_status: str | None, has_red_items: bool, allow_known_head_breakage: bool
) -> tuple[str, int]:
    if iso_status in ("BLOCKED_MISSING_TOOLCHAIN", "BLOCKED_MISSING_SERVER_REPO"):
        return iso_status, 2
    if iso_status == "RED_LIGHT":
        return "RED_LIGHT", 1
    if has_red_items and not allow_known_head_breakage:
        return "RED_LIGHT", 1
    if has_red_items:
        return "PASS_WITH_KNOWN_HEAD_BREAKAGE", 0
    return "GREEN", 0


def evaluate_gate(
    repo_root: Path,
    server_repo: Path | None = None,
    allow_known_head_breakage: bool = False,
    isolated_probe: bool = False,
    probe_runner=run_isolated_probe,
) -> tuple[dict, int]:
    head_probes = run_head_breakage_probes(repo_root)
    red_items = [item for item in head_probes if item["status"] != "GREEN"]
    iso_result = probe_runner(repo_root, server_repo) if isolated_probe else None
    iso_status = iso_result["status"] if iso_result else None
    verdict, exit_code = _resolve_verdict(iso_status, bool(red_items), allow_known_head_breakage)

    report = {
        "gate": "physics_replay_determinism_gate",
        "verdict": verdict,
        "exit_code": exit_code,
        "allow_known_head_breakage": allow_known_head_breakage,
        "isolated_probe_requested": isolated_probe,
        "head_breakage_count": len(red_items),
        "head_probes": head_probes,
        "isolated_probe": iso_result,
    }
    return report, exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Physics replay determinism release gate")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--server-repo", type=Path, default=None)
    parser.add_argument("--allow-known-head-breakage", action="store_true")
    parser.add_argument("--isolated-probe", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = args.repo_root.resolve()
    server_repo = _resolve_default_server_repo(repo_root, args.server_repo)
    report, exit_code = evaluate_gate(
        repo_root=repo_root,
        server_repo=server_repo,
        allow_known_head_breakage=args.allow_known_head_breakage,
        isolated_probe=args.isolated_probe,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
