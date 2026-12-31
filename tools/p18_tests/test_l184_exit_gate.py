# 【模块职责】验证 stage_stream_witness 退出码契约，并为 shore_witness 提供严格 proof.json 退出码门禁包装。
# 【上游入口与下游输出】上游 CI/单测调用 run_shore_witness_strict 或 unittest → 严格校验 proof.json 并输出非零退出码。
# 【线程模型与不变量】所有测试在临时目录隔离运行，不修改原版资源或 shore_witness.py，不吞咽子步骤异常。
# 【安全修改指南】新增见证步骤时同步更新 SHORE_REQUIRED_STEPS，并保留失败注入与全绿回归用例。

import argparse
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGE_STREAM_SCRIPT = HERE / "stage_stream_witness.py"
SHORE_WITNESS_SCRIPT = HERE / "shore_witness.py"
SHORE_REQUIRED_STEPS = ("native", "independent", "ffm", "cli", "browser")
STAGE_EXPECTED_KEYS = frozenset({"cache", "hints", "native_chd", "texture", "seconds"})


class ShoreWitnessGateError(RuntimeError):
    """Raised when shore_witness fails execution or proof.json reports a failure."""


def validate_shore_proof(proof, required_steps=SHORE_REQUIRED_STEPS):
    if not isinstance(proof, dict):
        raise ShoreWitnessGateError("shore proof.json root must be a JSON object")
    missing = [step for step in required_steps if step not in proof]
    if missing:
        raise ShoreWitnessGateError(
            "shore proof.json missing required steps: " + ", ".join(missing)
        )
    failed = {}
    for key, value in proof.items():
        if key in required_steps and not isinstance(value, dict):
            failed[key] = {"failure": f"invalid step payload type: {type(value).__name__}"}
        elif isinstance(value, dict) and "failure" in value:
            failed[key] = value
    if failed:
        summary = {"failed_steps": sorted(failed), "failures": failed}
        raise ShoreWitnessGateError(
            "shore witness reported step failures: "
            + json.dumps(summary, ensure_ascii=False, allow_nan=False)
        )
    return proof


def run_shore_witness_strict(
    directory,
    java,
    chromium,
    *,
    script_path=SHORE_WITNESS_SCRIPT,
    python_executable=sys.executable,
    required_steps=SHORE_REQUIRED_STEPS,
    timeout=None,
):
    target_dir = Path(directory)
    cmd = [
        str(python_executable),
        str(script_path),
        "--directory",
        str(target_dir),
        "--java",
        str(java),
        "--chromium",
        str(chromium),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, check=False, timeout=timeout
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise ShoreWitnessGateError(
            f"shore_witness exited with code {proc.returncode}: {detail}"
        )
    proof_path = target_dir / "proof.json"
    if not proof_path.is_file():
        raise ShoreWitnessGateError(f"shore proof.json not found: {proof_path}")
    try:
        proof = json.loads(proof_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ShoreWitnessGateError(f"invalid shore proof.json: {exc}") from exc
    return validate_shore_proof(proof, required_steps=required_steps)


def cli_main(argv=None):
    parser = argparse.ArgumentParser(
        description="Strict exit-code gate wrapper for tools/p18_tests/shore_witness.py"
    )
    parser.add_argument("--run-shore-strict", action="store_true", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    parser.add_argument("--script", type=Path, default=SHORE_WITNESS_SCRIPT)
    args = parser.parse_args(argv)
    try:
        proof = run_shore_witness_strict(
            args.directory,
            args.java,
            args.chromium,
            script_path=args.script,
        )
    except ShoreWitnessGateError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(proof, ensure_ascii=False, allow_nan=False))
    return 0


def _zstandard_available():
    return importlib.util.find_spec("zstandard") is not None


def _subprocess_env_with_optional_zstd(temp_dir):
    env = os.environ.copy()
    if _zstandard_available():
        return env
    shim_dir = Path(temp_dir) / "_py_shim"
    shim_dir.mkdir(exist_ok=True)
    (shim_dir / "zstandard.py").write_text(
        "class ZstdCompressionDict:\n"
        "    def __init__(self, data):\n"
        "        self.data = data\n"
        "class ZstdCompressor:\n"
        "    def __init__(self, *args, **kwargs):\n"
        "        pass\n"
        "class ZstdDecompressor:\n"
        "    def __init__(self, *args, **kwargs):\n"
        "        pass\n",
        encoding="utf-8",
    )
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(shim_dir) if not existing else f"{shim_dir}{os.pathsep}{existing}"
    )
    return env


@contextmanager
def _load_stage_stream_module():
    inserted = False
    if not _zstandard_available() and "zstandard" not in sys.modules:
        shim = types.ModuleType("zstandard")
        shim.ZstdCompressionDict = type("ZstdCompressionDict", (), {})
        shim.ZstdCompressor = type("ZstdCompressor", (), {})
        shim.ZstdDecompressor = type("ZstdDecompressor", (), {})
        sys.modules["zstandard"] = shim
        inserted = True
    try:
        spec = importlib.util.spec_from_file_location(
            "l184_stage_stream_witness", STAGE_STREAM_SCRIPT
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        if inserted:
            sys.modules.pop("zstandard", None)


@contextmanager
def _patched_attrs(target, replacements):
    originals = {name: getattr(target, name) for name in replacements}
    for name, value in replacements.items():
        setattr(target, name, value)
    try:
        yield
    finally:
        for name, value in originals.items():
            setattr(target, name, value)


def _write_fake_shore_script(directory, exit_code, payload, raw_text=None):
    script = Path(directory) / "synthetic_shore_witness.py"
    if raw_text is not None:
        write_stmt = f'(d / "proof.json").write_text({raw_text!r}, encoding="utf-8")'
    elif payload is not None:
        serialized = json.dumps(payload, ensure_ascii=False)
        write_stmt = f'(d / "proof.json").write_text({serialized!r}, encoding="utf-8")'
    else:
        write_stmt = "pass"
    code = (
        "import argparse, pathlib, sys\n"
        "p = argparse.ArgumentParser()\n"
        "for name in ('directory', 'java', 'chromium'):\n"
        "    p.add_argument('--' + name, required=True)\n"
        "a = p.parse_args()\n"
        "d = pathlib.Path(a.directory)\n"
        f"{write_stmt}\n"
        f"sys.exit({exit_code})\n"
    )
    script.write_text(code, encoding="utf-8")
    return script


class StageStreamExitGateTests(unittest.TestCase):
    def test_subprocess_fault_injection_damaged_cache_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            (work / "cache").mkdir(parents=True)
            (work / "cache" / "current.json").write_text("{damaged", encoding="utf-8")
            env = _subprocess_env_with_optional_zstd(tmp)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(STAGE_STREAM_SCRIPT),
                    "--directory",
                    str(work),
                    "--java",
                    str(work / "missing-java"),
                ],
                capture_output=True,
                text=True,
                check=False,
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 1)
            proof_path = work / "proof.json"
            self.assertTrue(proof_path.is_file())
            proof = json.loads(proof_path.read_text(encoding="utf-8"))
            self.assertEqual(set(proof.keys()), STAGE_EXPECTED_KEYS)
            self.assertIn("failure", proof["cache"])
            self.assertIn("error_type", proof["cache"])
            stdout_doc = json.loads(proc.stdout)
            self.assertEqual(set(stdout_doc.keys()), STAGE_EXPECTED_KEYS)
            stderr_doc = json.loads(proc.stderr)
            self.assertIn("cache", stderr_doc["failed_steps"])

    def test_in_process_partial_failure_writes_proof_and_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp, _load_stage_stream_module() as mod:
            work = Path(tmp)

            def fail_texture(_directory):
                raise RuntimeError("injected texture error")

            replacements = {
                "proof_cache": lambda _d: {"ok": "cache"},
                "hints": lambda _d, _j: {"ok": "hints"},
                "oracle": lambda _d: {"ok": "native_chd"},
                "texture": fail_texture,
            }
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            argv = [
                str(STAGE_STREAM_SCRIPT),
                "--directory",
                str(work),
                "--java",
                str(work / "java"),
            ]
            with (
                _patched_attrs(mod, replacements),
                _patched_attrs(sys, {"argv": argv, "stdout": stdout_buf, "stderr": stderr_buf}),
                self.assertRaises(SystemExit) as ctx,
            ):
                mod.main()
            self.assertEqual(ctx.exception.code, 1)
            proof = json.loads((work / "proof.json").read_text(encoding="utf-8"))
            self.assertEqual(set(proof.keys()), STAGE_EXPECTED_KEYS)
            self.assertEqual(proof["cache"], {"ok": "cache"})
            self.assertEqual(proof["texture"]["failure"], "injected texture error")
            self.assertEqual(proof["texture"]["error_type"], "RuntimeError")
            stderr_doc = json.loads(stderr_buf.getvalue())
            self.assertEqual(stderr_doc["failed_steps"], ["texture"])

    def test_in_process_all_pass_returns_zero_and_keeps_schema(self):
        with tempfile.TemporaryDirectory() as tmp, _load_stage_stream_module() as mod:
            work = Path(tmp)
            replacements = {
                "proof_cache": lambda _d: {"ok": "cache"},
                "hints": lambda _d, _j: {"ok": "hints"},
                "oracle": lambda _d: {"ok": "native_chd"},
                "texture": lambda _d: {"ok": "texture"},
            }
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            argv = [
                str(STAGE_STREAM_SCRIPT),
                "--directory",
                str(work),
                "--java",
                str(work / "java"),
            ]
            with (
                _patched_attrs(mod, replacements),
                _patched_attrs(sys, {"argv": argv, "stdout": stdout_buf, "stderr": stderr_buf}),
            ):
                mod.main()
            proof = json.loads((work / "proof.json").read_text(encoding="utf-8"))
            self.assertEqual(set(proof.keys()), STAGE_EXPECTED_KEYS)
            self.assertEqual(set(json.loads(stdout_buf.getvalue()).keys()), STAGE_EXPECTED_KEYS)
            self.assertEqual(stderr_buf.getvalue(), "")


class ShoreWitnessStrictGateTests(unittest.TestCase):
    def _valid_payload(self):
        return {
            "native": {"ok": True},
            "independent": {"ok": True},
            "ffm": {"ok": True},
            "cli": {"ok": True},
            "browser": {"ok": True},
            "seconds": 0.12,
        }

    def test_rejects_injected_browser_failure_in_api_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self._valid_payload()
            payload["browser"] = {"failure": "injected"}
            script = _write_fake_shore_script(tmp, 0, payload)
            with self.assertRaises(ShoreWitnessGateError) as ctx:
                run_shore_witness_strict(tmp, Path("java"), Path("chromium"), script_path=script)
            self.assertIn("browser", str(ctx.exception))
            proc = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--run-shore-strict",
                    "--directory",
                    tmp,
                    "--java",
                    "java",
                    "--chromium",
                    "chromium",
                    "--script",
                    str(script),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("browser", proc.stderr)

    def test_rejects_missing_required_step_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self._valid_payload()
            del payload["ffm"]
            script = _write_fake_shore_script(tmp, 0, payload)
            with self.assertRaises(ShoreWitnessGateError) as ctx:
                run_shore_witness_strict(tmp, Path("java"), Path("chromium"), script_path=script)
            self.assertIn("ffm", str(ctx.exception))

    def test_rejects_nonzero_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = _write_fake_shore_script(tmp, 2, self._valid_payload())
            with self.assertRaises(ShoreWitnessGateError) as ctx:
                run_shore_witness_strict(tmp, Path("java"), Path("chromium"), script_path=script)
            self.assertIn("code 2", str(ctx.exception))

    def test_rejects_missing_or_corrupt_proof_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_script = _write_fake_shore_script(tmp, 0, None)
            with self.assertRaises(ShoreWitnessGateError):
                run_shore_witness_strict(
                    tmp, Path("java"), Path("chromium"), script_path=missing_script
                )
            corrupt_script = _write_fake_shore_script(tmp, 0, None, raw_text="{broken")
            with self.assertRaises(ShoreWitnessGateError):
                run_shore_witness_strict(
                    tmp, Path("java"), Path("chromium"), script_path=corrupt_script
                )

    def test_passes_when_all_required_steps_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = self._valid_payload()
            script = _write_fake_shore_script(tmp, 0, payload)
            result = run_shore_witness_strict(
                tmp, Path("java"), Path("chromium"), script_path=script
            )
            self.assertEqual(result, payload)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--run-shore-strict",
                    "--directory",
                    tmp,
                    "--java",
                    "java",
                    "--chromium",
                    "chromium",
                    "--script",
                    str(script),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout), payload)


if __name__ == "__main__":
    if "--run-shore-strict" in sys.argv[1:]:
        sys.exit(cli_main())
    unittest.main()
