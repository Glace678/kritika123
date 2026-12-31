# 【模块职责】L195 冷启动发布门禁回归测试，覆盖启动器源码清单事故注入与主干基线检出。
# 【上游入口与下游输出】通过 unittest 直接加载同级 client_startup_smoke_gate.py；在临时目录构造故障副本，不修改仓库文件。
# 【线程模型与不变量】每个用例使用独立 TemporaryDirectory 沙盒，严格零污染、无外部依赖，兼容 unittest 与 pytest。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增门禁阻断规则须同步补充正向 PASS、逆向 FAIL 及 CLI 非零退出码断言。

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
GATE_SCRIPT = GATE_DIR / "client_startup_smoke_gate.py"

if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import client_startup_smoke_gate as gate  # noqa: E402


def _create_sandbox_repo(tmp_root: Path, include_all_l153: bool = True) -> Path:
    src_tools = REPO_ROOT / "kritika_test" / "tools"
    dst_tools = tmp_root / "kritika_test" / "tools"
    dst_tools.mkdir(parents=True, exist_ok=True)

    for item in src_tools.iterdir():
        if item.is_file() and (item.suffix == ".cs" or item.name in ("KritikaLauncher.sources", "KritikaLauncher.manifest")):
            shutil.copy2(item, dst_tools / item.name)
    shutil.copytree(src_tools / "Launcher", dst_tools / "Launcher")

    if include_all_l153:
        sources_path = dst_tools / "KritikaLauncher.sources"
        existing = sources_path.read_text(encoding="utf-8-sig").splitlines()
        additions = [
            "L153_AtomicTransaction.cs",
            "L153_ManifestVerifier.cs",
            "L153_ProcessBoundaryGuard.cs",
        ]
        sources_path.write_text("\n".join(existing + additions) + "\n", encoding="utf-8")
    return tmp_root


def _run_gate_cli(repo_root: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--repo-root", str(repo_root)],
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(proc.stdout)
    return proc.returncode, payload


class LauncherSourcesClosureGateTests(unittest.TestCase):
    def test_clean_sandbox_passes_with_bom_backslashes_comments_and_non_compiled_stub(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _create_sandbox_repo(Path(tmp), include_all_l153=True)
            sources_path = sandbox / "kritika_test" / "tools" / "KritikaLauncher.sources"
            lines = sources_path.read_text(encoding="utf-8").splitlines()
            rewritten = ["# Leading comment", ""] + [line.replace("/", "\\") for line in lines]
            sources_path.write_bytes(("\ufeff" + "\r\n".join(rewritten) + "\r\n").encode("utf-8"))

            stub_path = sandbox / "kritika_test" / "tools" / "DocOnlyExample.cs"
            stub_path.write_text("// @non-compiled\npublic class DocOnlyExample {}\n", encoding="utf-8")

            exit_code, verdict = _run_gate_cli(sandbox)
            self.assertEqual(exit_code, 0)
            self.assertEqual(verdict["status"], "PASS")
            self.assertEqual(verdict["blocking_failures"], [])
            closure = verdict["checks"]["launcher_sources_closure"]
            self.assertEqual(closure["registered_count"], 39)
            self.assertEqual(closure["disk_active_cs_count"], 39)

    def test_missing_registered_cs_file_fails_and_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _create_sandbox_repo(Path(tmp), include_all_l153=True)
            sources_path = sandbox / "kritika_test" / "tools" / "KritikaLauncher.sources"
            with sources_path.open("a", encoding="utf-8") as handle:
                handle.write("Launcher/NonExistentPhantom.cs\n")

            exit_code, verdict = _run_gate_cli(sandbox)
            self.assertNotEqual(exit_code, 0)
            self.assertEqual(verdict["status"], "FAIL")
            self.assertEqual(len(verdict["blocking_failures"]), 1)
            failure = verdict["blocking_failures"][0]
            self.assertEqual(failure["code"], gate.DRIFT_CODE)
            self.assertIn("Launcher/NonExistentPhantom.cs", failure["missing_sources"])

    def test_omitted_active_l153_sources_fails_with_symbol_and_suggestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _create_sandbox_repo(Path(tmp), include_all_l153=False)

            exit_code, verdict = _run_gate_cli(sandbox)
            self.assertNotEqual(exit_code, 0)
            self.assertEqual(verdict["status"], "FAIL")
            failure = verdict["blocking_failures"][0]
            self.assertEqual(failure["code"], gate.DRIFT_CODE)
            expected_unregistered = [
                "L153_AtomicTransaction.cs",
                "L153_ManifestVerifier.cs",
                "L153_ProcessBoundaryGuard.cs",
            ]
            self.assertEqual(failure["unregistered_sources"], expected_unregistered)
            self.assertEqual(failure["suggested_sources_entries"], expected_unregistered)
            self.assertEqual(
                failure["unresolved_symbols"],
                [
                    "L153AtomicTransaction",
                    "L153BoundaryViolationException",
                    "L153ProcessBoundaryGuard",
                ],
            )

    def test_missing_manifest_file_fails_and_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _create_sandbox_repo(Path(tmp), include_all_l153=True)
            (sandbox / "kritika_test" / "tools" / "KritikaLauncher.manifest").unlink()

            exit_code, verdict = _run_gate_cli(sandbox)
            self.assertNotEqual(exit_code, 0)
            self.assertEqual(verdict["status"], "FAIL")
            failure = verdict["blocking_failures"][0]
            self.assertEqual(failure["code"], gate.DRIFT_CODE)
            self.assertTrue(failure["missing_manifest"])

    def test_duplicate_and_path_traversal_entries_fail_and_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = _create_sandbox_repo(Path(tmp), include_all_l153=True)
            sources_path = sandbox / "kritika_test" / "tools" / "KritikaLauncher.sources"
            with sources_path.open("a", encoding="utf-8") as handle:
                handle.write("Launcher\\ProfileResolver.cs\n")
                handle.write("../escape.cs\n")

            verdict = gate.run_gate(sandbox)
            self.assertEqual(verdict["status"], "FAIL")
            failure = verdict["blocking_failures"][0]
            self.assertEqual(failure["code"], gate.DRIFT_CODE)
            self.assertIn("Launcher/ProfileResolver.cs", failure["duplicate_sources"])
            self.assertTrue(any("../escape.cs" in item for item in failure["invalid_paths"]))

    def test_current_repo_baseline_detects_three_unregistered_l153_files(self) -> None:
        exit_code, verdict = _run_gate_cli(REPO_ROOT)
        self.assertNotEqual(exit_code, 0)
        self.assertEqual(verdict["status"], "FAIL")
        closure = verdict["checks"]["launcher_sources_closure"]
        self.assertEqual(closure["registered_count"], 36)
        self.assertEqual(closure["disk_active_cs_count"], 39)
        self.assertEqual(
            closure["unregistered_active_sources"],
            [
                "L153_AtomicTransaction.cs",
                "L153_ManifestVerifier.cs",
                "L153_ProcessBoundaryGuard.cs",
            ],
        )
        self.assertEqual(
            closure["unresolved_l153_symbols"],
            [
                "L153AtomicTransaction",
                "L153BoundaryViolationException",
                "L153ProcessBoundaryGuard",
            ],
        )
        self.assertFalse(closure["missing_manifest"])
        self.assertEqual(closure["missing_sources"], [])


if __name__ == "__main__":
    unittest.main()
