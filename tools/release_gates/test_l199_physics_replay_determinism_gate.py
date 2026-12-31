# 【模块职责】L199 独立物理与录像绝对确定性发布门禁的单元测试与红灯故障注入负对照套件。
# 【上游入口与下游输出】同时支持 python3 -m unittest 与 pytest 运行；全部夹具写入 TemporaryDirectory，退出自动回收。
# 【线程模型与不变量】无 GPU 依赖、零第三方依赖、不修改仓库内任何文件；全套用例总耗时严格控制在 5 秒以内。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v 或 pytest -q 验证。
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

GATE_PATH = Path(__file__).resolve().parent / "physics_replay_determinism_gate.py"
REPO_ROOT = GATE_PATH.parents[2]


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("physics_replay_determinism_gate", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GATE = _load_gate_module()


def _create_clean_fixture_repo(root: Path) -> None:
    (root / "engine_physics_next").mkdir(parents=True, exist_ok=True)
    (root / "zenith" / "physics").mkdir(parents=True, exist_ok=True)
    (root / "tools" / "zenith_physics_tests").mkdir(parents=True, exist_ok=True)
    (root / "engine_physics_next" / "Makefile").write_text(
        "CXX ?= g++\n"
        "STRICT = -ffp-contract=off -fno-fast-math -fno-associative-math\n"
        "all:\n"
        "\t$(CXX) -std=c++20 -O2 $(STRICT) demo.cpp -o demo\n",
        encoding="utf-8",
    )
    (root / "engine_physics_next" / "demo.cpp").write_text(
        "int step(double x) { return x > 0.0 ? 1 : 0; }\n",
        encoding="utf-8",
    )
    (root / ".gitattributes").write_text("*.py text eol=lf\n*.sh text eol=lf\n", encoding="utf-8")
    sh = root / "run_ok.sh"
    sh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(sh, 0o755)


class TestL199PhysicsReplayDeterminismGate(unittest.TestCase):
    def test_clean_fixture_green_in_ratchet_and_strict(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_clean_") as td:
            fixture = Path(td) / "repo"
            _create_clean_fixture_repo(fixture)
            for mode in ("ratchet", "strict"):
                report = GATE.run_gate(
                    repo=fixture,
                    mode=mode,
                    repeats=1,
                    kernels_mode="python",
                )
                self.assertEqual(report["exit_code"], 0, f"Expected PASS in {mode}: {report['blocking_findings']}")
                self.assertEqual(report["status"], "PASS")
                self.assertEqual(report["blocking_count"], 0)
                self.assertTrue(report["cross_os_contracts"]["binary_contracts"]["dul1_ok"])
                self.assertTrue(report["cross_os_contracts"]["binary_contracts"]["dlr1_crc32_ieee_ok"])

    def test_fault_injection_fast_math_red(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_fastmath_") as td:
            fixture = Path(td) / "repo"
            _create_clean_fixture_repo(fixture)
            bad_mk = fixture / "engine_physics_next" / "bad_flags.mk"
            bad_mk.write_text(
                "# injected test\n"
                "BAD_FLAGS = -std=c++20 -O2 -ffp-contract=off -ffast-math\n",
                encoding="utf-8",
            )
            json_out = Path(td) / "report.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(GATE_PATH),
                    "--repo",
                    str(fixture),
                    "--mode",
                    "ratchet",
                    "--repeats",
                    "1",
                    "--kernels",
                    "python",
                    "--json-out",
                    str(json_out),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            report = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "FAIL")
            hits = [f for f in report["blocking_findings"] if f["rule_id"] == "FORBIDDEN_FLOAT_FLAG"]
            self.assertTrue(hits, f"Expected FORBIDDEN_FLOAT_FLAG in {report['blocking_findings']}")
            self.assertEqual(hits[0]["file"], "engine_physics_next/bad_flags.mk")
            self.assertEqual(hits[0]["line"], 2)

    def test_fault_injection_unordered_hashset_iteration_red_and_false_positives_excluded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_hashset_") as td:
            fixture = Path(td) / "repo"
            server = Path(td) / "server"
            _create_clean_fixture_repo(fixture)
            java_dir = server / "server-source" / "src" / "main" / "java" / "org" / "jfzr" / "physics"
            java_dir.mkdir(parents=True, exist_ok=True)
            # 注入真实无序 HashSet 遍历输出列表
            (java_dir / "BadOrder.java").write_text(
                "import java.util.*;\n"
                "class BadOrder {\n"
                "  List<String> emit(List<String> items) {\n"
                "    Set<String> bucket = new HashSet<>(items);\n"
                "    List<String> out = new ArrayList<>();\n"
                "    for (String x : bucket) {\n"
                "      out.add(x);\n"
                "    }\n"
                "    return out;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            # 验证假阳性（仅按键查删与无序集合拓扑校验）不被误报
            (java_dir / "PracticeRecordingOracle.java").write_text(
                "import java.util.*;\n"
                "class PracticeRecordingOracle {\n"
                "  void apply(Map<Long, String> m, long tick) {\n"
                "    Map<Long, String> s = new HashMap<>(m);\n"
                "    s.remove(tick);\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (java_dir / "Epa.java").write_text(
                "import java.util.*;\n"
                "class Epa {\n"
                "  boolean check(List<Integer> items) {\n"
                "    Set<Integer> directed = new HashSet<>(items);\n"
                "    for (Integer e : directed) {\n"
                "      if (!directed.contains(-e)) return false;\n"
                "    }\n"
                "    return true;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            report = GATE.run_gate(
                repo=fixture,
                server=server,
                mode="ratchet",
                repeats=1,
                kernels_mode="python",
            )
            self.assertEqual(report["exit_code"], 1)
            unord_hits = [
                f for f in report["blocking_findings"] if f["rule_id"] == "UNORDERED_CONTAINER_ITERATION"
            ]
            self.assertEqual(len(unord_hits), 1, f"Unexpected unordered hits: {unord_hits}")
            self.assertTrue(unord_hits[0]["file"].endswith("BadOrder.java"))
            self.assertEqual(unord_hits[0]["line"], 6)
            all_files = {f["file"] for f in report["blocking_findings"] + report["warnings"]}
            self.assertFalse(any(p.endswith("PracticeRecordingOracle.java") for p in all_files))
            self.assertFalse(any(p.endswith("Epa.java") for p in all_files))

    def test_fault_injection_ulp_drift_over_1_red(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_ulp_") as td:
            fixture = Path(td) / "repo"
            _create_clean_fixture_repo(fixture)
            json_out = Path(td) / "ulp_report.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(GATE_PATH),
                    "--repo",
                    str(fixture),
                    "--mode",
                    "ratchet",
                    "--repeats",
                    "2",
                    "--kernels",
                    "python",
                    "--self-test-inject",
                    "ulp-drift",
                    "--json-out",
                    str(json_out),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            report = json.loads(json_out.read_text(encoding="utf-8"))
            ulp_hits = [f for f in report["blocking_findings"] if f["rule_id"] == "REPLAY_ULP_DRIFT"]
            self.assertEqual(len(ulp_hits), 1)
            self.assertEqual(ulp_hits[0]["frame"], 300)
            self.assertGreaterEqual(ulp_hits[0]["max_ulp"], 2)

    def test_600_frame_10x_replay_matches_frozen_golden_sha256(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_golden_") as td:
            fixture = Path(td) / "repo"
            _create_clean_fixture_repo(fixture)
            report = GATE.run_gate(
                repo=fixture,
                mode="strict",
                repeats=10,
                kernels_mode="python",
            )
            self.assertEqual(report["exit_code"], 0)
            replay = report["replay_determinism"]
            self.assertEqual(replay["window_frames"], 600)
            self.assertEqual(replay["repeats"], 10)
            py_kernel = replay["kernels"]["python_ieee754"]
            self.assertEqual(py_kernel["sha256"], GATE.GOLDEN_REPLAY_SHA256)
            self.assertTrue(py_kernel["all_repeats_identical"])
            self.assertTrue(py_kernel["matches_golden"])
            self.assertEqual(py_kernel["max_ulp_vs_ref"], 0)

    def test_repo_static_audit_and_mode_contracts(self) -> None:
        report_strict = GATE.run_gate(
            repo=REPO_ROOT,
            mode="strict",
            repeats=1,
            kernels_mode="python",
        )
        self.assertEqual(report_strict["exit_code"], 1)
        detected_pairs = {(f["rule_id"], f["file"]) for f in report_strict["blocking_findings"]}
        for expected in (
            ("MISSING_STRICT_FP_FLAG", "engine_physics_next/camera_gallery.mk"),
            ("MISSING_STRICT_FP_FLAG", "engine_physics_next/motion_match.mk"),
            ("MISSING_STRICT_FP_FLAG", "engine_physics_next/prop_section.mk"),
            ("PROD_LONG_DOUBLE", "engine_physics_next/surface_moments.hpp"),
            ("PROD_LONG_DOUBLE", "zenith/physics/cap_loops.hpp"),
            ("PROD_LONG_DOUBLE", "zenith/physics/manifold.hpp"),
            ("PROD_LONG_DOUBLE", "zenith/physics/mesh_section_policy.hpp"),
            ("PROD_LONG_DOUBLE", "zenith/physics/motion_math.hpp"),
        ):
            self.assertIn(expected, detected_pairs)
        self.assertFalse(
            any(f["file"].endswith("PracticeRecordingOracle.java") for f in report_strict["blocking_findings"])
        )

        report_ratchet = GATE.run_gate(
            repo=REPO_ROOT,
            mode="ratchet",
            repeats=1,
            kernels_mode="python",
        )
        self.assertEqual(report_ratchet["exit_code"], 0, report_ratchet["blocking_findings"])

    def test_invalid_cli_arguments_return_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GATE_PATH), "--repo", "/nonexistent_l199_repo_path_xyz"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
