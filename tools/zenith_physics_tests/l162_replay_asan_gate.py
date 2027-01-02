# 【模块职责】L162 独立 ASan/UBSan 回放畸形封包边界与位拷贝编排门禁。
# 【上游入口与下游输出】接收外置空输出目录，编译并运行 ASan/UBSan 边界靶场、portable_bits_check 双路径及 replay_controls 深层拒绝向量，落盘 l162_replay_asan_receipt.json。
# 【线程模型与不变量】严格与 replay_check.cpp 并发 seqlock 压测隔离；绝不修改 zenith/physics/ 或 engine_physics_next/，只读审计告警如实记录不伪装修复。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 tools/zenith_physics_tests/l162_replay_asan_gate.py --output <外置空目录>；任意 Sanitizer 报错或断言失败均非零退出。
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
ENGINE = ROOT / "engine_physics_next"

ASAN_FLAGS = [
    "-std=c++20",
    "-fsanitize=address,undefined",
    "-fno-omit-frame-pointer",
    "-O1",
    "-g",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-ffp-contract=off",
    "-fno-fast-math",
    "-fno-associative-math",
]

PLAIN_FLAGS = [
    "-std=c++20",
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-ffp-contract=off",
    "-fno-fast-math",
    "-fno-associative-math",
]

SANITIZER_ENV = {
    "ASAN_OPTIONS": "detect_leaks=1:abort_on_error=1:halt_on_error=1",
    "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
}

SANITIZER_ERROR_RE = re.compile(
    r"AddressSanitizer|LeakSanitizer|UndefinedBehaviorSanitizer|runtime error:"
)

EXPECTED_BOUNDARY_BASE_CASES = 262
EXPECTED_CASES_PER_EXTRA_BACKEND = 10
EXPECTED_CPP_BIT_FLIPS = 1000
EXPECTED_CONTROLS_REJECTION = {
    "bit_flips": 10000,
    "resealed_invalid_fields": 16,
    "invalid_lengths_or_modes": 4,
    "truncated_header_sizes": 33,
    "trailing_garbage": 2,
    "resealed_invalid_floats": 48,
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_step(output: Path, command: list, label: str, extra_env: dict | None = None) -> tuple[int, str, str]:
    args = [str(x) for x in command]
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        args,
        cwd=output,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    (output / f"{label}.stdout").write_text(proc.stdout, encoding="utf-8")
    (output / f"{label}.stderr").write_text(proc.stderr, encoding="utf-8")
    (output / f"{label}.command.json").write_text(
        json.dumps({"command": args, "exit": proc.returncode}, indent=2) + "\n",
        encoding="utf-8",
    )
    return proc.returncode, proc.stdout, proc.stderr


def build_and_run_boundary_asan(output: Path) -> dict:
    asan_lib = output / "libkritika_physics_asan.so"
    rc, _, err = run_step(
        output,
        [
            "g++",
            *ASAN_FLAGS,
            "-fPIC",
            "-shared",
            ENGINE / "zenith_bridge.cpp",
            ENGINE / "zenith_arena.cpp",
            "-o",
            asan_lib,
        ],
        "build-asan-lib",
    )
    if rc != 0:
        raise RuntimeError(f"build-asan-lib failed (exit {rc}): {err[-2000:]}")

    boundary_bin = output / "l162_replay_boundary_asan_check"
    rc, _, err = run_step(
        output,
        [
            "g++",
            *ASAN_FLAGS,
            "-I",
            ENGINE,
            TESTS / "l162_replay_boundary_asan_check.cpp",
            "-L",
            output,
            "-lkritika_physics_asan",
            "-Wl,-rpath,$ORIGIN",
            "-o",
            boundary_bin,
        ],
        "build-boundary-asan",
    )
    if rc != 0:
        raise RuntimeError(f"build-boundary-asan failed (exit {rc}): {err[-2000:]}")

    rc, out, err = run_step(output, [boundary_bin], "run-boundary-asan", extra_env=SANITIZER_ENV)
    sanitizer_clean = not bool(SANITIZER_ERROR_RE.search(err))
    if rc != 0 or not sanitizer_clean:
        raise RuntimeError(
            f"run-boundary-asan failed (exit {rc}, sanitizer_clean={sanitizer_clean}): {err[-2000:]}"
        )
    summary = json.loads(out)
    summary["exit"] = rc
    summary["sanitizer_clean"] = sanitizer_clean
    summary["library_sha256"] = sha256_file(asan_lib)
    summary["binary_sha256"] = sha256_file(boundary_bin)
    return summary


def build_and_run_portable_bits_asan(output: Path) -> dict:
    # 1. Standard C++20 std::bit_cast path
    std_bin = output / "portable_bits_check_standard"
    rc, _, err = run_step(
        output,
        ["g++", *ASAN_FLAGS, TESTS / "portable_bits_check.cpp", "-o", std_bin],
        "build-portable-bits-standard",
    )
    if rc != 0:
        raise RuntimeError(f"build-portable-bits-standard failed (exit {rc}): {err[-2000:]}")
    rc_std, out_std, err_std = run_step(
        output, [std_bin], "run-portable-bits-standard", extra_env=SANITIZER_ENV
    )
    std_clean = not bool(SANITIZER_ERROR_RE.search(err_std))
    if rc_std != 0 or not std_clean or "portable_bits=standard vectors=24" not in out_std:
        raise RuntimeError(
            f"run-portable-bits-standard failed (exit {rc_std}, out={out_std!r}, err={err_std[-1000:]})"
        )

    # 2. Fallback memcpy path via include-dir override that undefines __cpp_lib_bit_cast after <bit>
    fallback_inc = output / "portable_bits_fallback_inc"
    fallback_inc.mkdir(exist_ok=True)
    (fallback_inc / "bit").write_text(
        "#pragma once\n#include_next <bit>\n#undef __cpp_lib_bit_cast\n",
        encoding="utf-8",
    )
    fb_bin = output / "portable_bits_check_fallback"
    rc, _, err = run_step(
        output,
        ["g++", *ASAN_FLAGS, "-I", fallback_inc, TESTS / "portable_bits_check.cpp", "-o", fb_bin],
        "build-portable-bits-fallback",
    )
    if rc != 0:
        raise RuntimeError(f"build-portable-bits-fallback failed (exit {rc}): {err[-2000:]}")
    rc_fb, out_fb, err_fb = run_step(
        output, [fb_bin], "run-portable-bits-fallback", extra_env=SANITIZER_ENV
    )
    fb_clean = not bool(SANITIZER_ERROR_RE.search(err_fb))
    if rc_fb != 0 or not fb_clean or "portable_bits=memcpy vectors=24" not in out_fb:
        raise RuntimeError(
            f"run-portable-bits-fallback failed (exit {rc_fb}, out={out_fb!r}, err={err_fb[-1000:]})"
        )

    return {
        "vectors": 24,
        "exit": 0,
        "standard": {
            "output": out_std.strip(),
            "exit": rc_std,
            "sanitizer_clean": std_clean,
            "binary_sha256": sha256_file(std_bin),
        },
        "fallback": {
            "output": out_fb.strip(),
            "exit": rc_fb,
            "sanitizer_clean": fb_clean,
            "binary_sha256": sha256_file(fb_bin),
        },
    }


def run_replay_controls_rejection(output: Path) -> dict:
    py_lib = output / "libkritika_physics_controls.so"
    rc, _, err = run_step(
        output,
        [
            "g++",
            *PLAIN_FLAGS,
            "-fPIC",
            "-shared",
            ENGINE / "zenith_bridge.cpp",
            ENGINE / "zenith_arena.cpp",
            "-o",
            py_lib,
        ],
        "build-controls-lib",
    )
    if rc != 0:
        raise RuntimeError(f"build-controls-lib failed (exit {rc}): {err[-2000:]}")

    sys.path.insert(0, str(TESTS))
    sys.path.insert(0, str(ROOT / "tools"))
    if "zenith_physics_capture" not in sys.modules:
        try:
            import zenith_physics_capture  # noqa: F401
        except ModuleNotFoundError:
            import types

            shim = types.ModuleType("zenith_physics_capture")

            def _require(condition, reason):
                if not condition:
                    raise ValueError(reason)

            shim.require = _require
            sys.modules["zenith_physics_capture"] = shim

    from arena_inputs import OWNERS, full_trace
    import replay_controls as controls
    from zenith_physics_duel import configure
    from zenith_physics_replay import arm, setup

    native = ct.CDLL(str(py_lib.resolve(strict=True)))
    configure(native)
    setup(native)

    room = native.kpu_duel_create(*OWNERS, 0)
    if not room:
        raise RuntimeError("kpu_duel_create failed for replay_controls verification")
    try:
        arm(native, room)
        for pair in full_trace()[:650]:
            if not native.kpu_duel_step(room, *pair):
                raise RuntimeError("kpu_duel_step failed while generating 600-frame clip")
        recent = controls.raw_clip(native, room, 600)
        if not recent:
            raise RuntimeError("failed to extract 600-frame clip for replay_controls.rejection")
    finally:
        native.kpu_duel_release(room)

    result = controls.rejection(native, recent)
    result["library_sha256"] = sha256_file(py_lib)
    return result


def build_readonly_header_audit_warnings(boundary_summary: dict) -> list[dict]:
    obs = boundary_summary.get("readonly_observations", {})
    return [
        {
            "id": "READONLY-DUEL-RECORDER-STORAGE-END-0",
            "file": "zenith/physics/duel_recorder.hpp",
            "lines": "L188-L196",
            "related_file": "zenith/physics/duel_packet.hpp",
            "related_lines": "L98-L101",
            "severity": "warning_readonly_deferred",
            "summary": (
                "Storage::end(0) calls plan.seal(buffer.data()) without checking pack() == 0, "
                "causing Layout::checksum() to compute 0U - 32U = 0xFFFFFFE0U and trigger "
                "stack-buffer-overflow under ASan."
            ),
            "c_abi_protection": (
                "C ABI 已受调用约束保护（FlightRecorder::publish 仅在 1 <= tick <= day 时调用 tape.end(tick)），"
                "C++ 内部接口待核心物理 Loop 在 zenith/physics/ 修复。"
            ),
            "in_process_probe_skipped": bool(obs.get("storage_end_0_in_process_skipped", True)),
            "cross_loop_fix_required": True,
        },
        {
            "id": "READONLY-DUEL-PACKET-CAPACITY-WRAP",
            "file": "zenith/physics/duel_packet.hpp",
            "lines": "L25-L28",
            "severity": "warning_readonly_deferred",
            "summary": (
                "clip::capacity(0xFFFFFFFFU) wraps in 32-bit unsigned arithmetic and evaluates to 3632."
            ),
            "observed_value": obs.get("clip_capacity_0xFFFFFFFF"),
            "wraparound_confirmed": bool(obs.get("clip_capacity_wraparound_detected", False)),
            "c_abi_protection": (
                "C ABI 已受调用约束保护（Layout::open / Layout::set 限制 ticks <= maximum），"
                "C++ 内部辅助函数待核心物理 Loop 在 zenith/physics/ 修复。"
            ),
            "cross_loop_fix_required": True,
        },
    ]


def query_host_backends_mask(lib_path: Path) -> int:
    native = ct.CDLL(str(lib_path.resolve(strict=True)))
    native.kpu_duel_backends.argtypes = []
    native.kpu_duel_backends.restype = ct.c_uint32
    return int(native.kpu_duel_backends())


def main() -> int:
    parser = argparse.ArgumentParser(
        description="L162 standalone C++ ASan/LSan/UBSan malformed packet boundary & portable_bits gate."
    )
    parser.add_argument("--output", required=True, type=Path, help="Fresh external output directory.")
    args = parser.parse_args()

    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        raise ValueError(f"--output must be outside repository root: {output}")
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"--output directory must be empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

    boundary = build_and_run_boundary_asan(output)
    portable_bits = build_and_run_portable_bits_asan(output)
    controls_rejection = run_replay_controls_rejection(output)
    host_backends_mask = query_host_backends_mask(output / "libkritika_physics_controls.so")
    warnings = build_readonly_header_audit_warnings(boundary)

    backends_mask = boundary.get("backends_mask", 0)
    backends_ok = (
        isinstance(backends_mask, int)
        and (backends_mask & 1) == 1
        and (backends_mask & ~7) == 0
        and backends_mask == host_backends_mask
    )
    extra_backends = ((backends_mask >> 1) & 1) + ((backends_mask >> 2) & 1) if backends_ok else 0
    expected_boundary_passed = EXPECTED_BOUNDARY_BASE_CASES + extra_backends * EXPECTED_CASES_PER_EXTRA_BACKEND
    controls_ok = all(
        controls_rejection.get(key) == expected
        for key, expected in EXPECTED_CONTROLS_REJECTION.items()
    )

    ok = (
        backends_ok
        and boundary.get("passed", 0) == expected_boundary_passed
        and boundary.get("failed", 1) == 0
        and boundary.get("cpp_bit_flips") == EXPECTED_CPP_BIT_FLIPS
        and boundary.get("sanitizer_clean", False) is True
        and portable_bits.get("vectors") == 24
        and portable_bits.get("exit") == 0
        and controls_ok
    )

    receipt = {
        "gate": "l162_replay_asan_boundary_gate",
        "exit": 0 if ok else 1,
        "output_dir": str(output),
        "asan_flags": ASAN_FLAGS,
        "sanitizer_env": SANITIZER_ENV,
        "backends_mask": backends_mask,
        "boundary_asan": boundary,
        "portable_bits_asan": portable_bits,
        "replay_controls_rejection": controls_rejection,
        "readonly_header_audit_warnings": warnings,
    }

    receipt_path = output / "l162_replay_asan_receipt.json"
    receipt_path.write_text(
        json.dumps(receipt, allow_nan=False, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "exit": receipt["exit"],
                "backends_mask": backends_mask,
                "boundary_passed": boundary["passed"],
                "boundary_failed": boundary["failed"],
                "portable_bits_vectors": portable_bits["vectors"],
                "controls_rejection": controls_rejection,
                "readonly_warnings": len(warnings),
                "receipt": str(receipt_path),
                "receipt_sha256": sha256_file(receipt_path),
            },
            ensure_ascii=False,
        )
    )
    return receipt["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
