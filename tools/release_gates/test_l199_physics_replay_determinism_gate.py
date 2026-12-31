# 【模块职责】物理确定性发布门禁的离线单测与负对照夹具套件，验证静态规则、假阳性边界与 600 帧跨核回放。
# 【上游入口与下游输出】支持 unittest 与 pytest 直接执行；在临时目录构造三类人工故障注入并校验退出码与定位。
# 【线程模型与不变量】无 GPU 依赖、只读访问仓库源码，所有夹具均在 TemporaryDirectory 内创建与销毁。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持全套测试总耗时 < 5s；新增规则时同步补充正反夹具用例。
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import physics_replay_determinism_gate as gate


def _write(base: Path, rel: str, content: str) -> Path:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


class TestPhysicsReplayDeterminismGate(unittest.TestCase):
    def test_fault_injection_1_ffast_math_blocks_in_ratchet_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_ffast_") as td:
            root = Path(td)
            _write(
                root,
                "engine_physics_next/Makefile",
                "STRICT = -ffp-contract=off -fno-fast-math\n"
                "all:\n"
                "\t$(CXX) -O3 -ffast-math $(STRICT) world.cpp -o world.so\n",
            )
            exit_code = gate.main(["--repo", str(root), "--mode", "ratchet", "--skip-replay"])
            self.assertNotEqual(exit_code, 0)
            report = gate.evaluate_gate(root, mode="ratchet", skip_replay=True)
            self.assertFalse(report["ok"])
            rules = {item["rule_id"] for item in report["blocking"]}
            self.assertIn("BUILD_FORBIDDEN_FLAG", rules)

    def test_fault_injection_2_unordered_hashset_iteration_blocks_in_ratchet_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_hashset_") as td:
            root = Path(td)
            srv = root / "server"
            _write(
                srv,
                "server-source/src/main/java/org/jfzr/physics/InjectedHashSetOrder.java",
                "package org.jfzr.physics;\n"
                "import java.util.*;\n"
                "public class InjectedHashSetOrder {\n"
                "  public List<String> collect() {\n"
                "    Set<String> items = new HashSet<>();\n"
                "    items.add(\"a\");\n"
                "    List<String> out = new ArrayList<>();\n"
                "    for (String item : items) {\n"
                "      out.add(item);\n"
                "    }\n"
                "    return out;\n"
                "  }\n"
                "}\n",
            )
            exit_code = gate.main(["--repo", str(root), "--server", str(srv), "--mode", "ratchet", "--skip-replay"])
            self.assertNotEqual(exit_code, 0)
            report = gate.evaluate_gate(root, server=srv, mode="ratchet", skip_replay=True)
            self.assertFalse(report["ok"])
            self.assertEqual(report["blocking"][0]["rule_id"], "JAVA_UNORDERED_ITERATION")
            self.assertEqual(report["blocking"][0]["line"], 8)

    def test_fault_injection_3_gt_1_ulp_step_drift_blocks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_ulp_") as td:
            root = Path(td)
            exit_code = gate.main([
                "--repo", str(root), "--mode", "ratchet", "--runs", "1", "--inject-ulp-offset", "2",
            ])
            self.assertNotEqual(exit_code, 0)
            report = gate.evaluate_gate(root, mode="ratchet", runs=1, step_ulp_offset=2)
            self.assertFalse(report["ok"])
            fail_rules = {f["rule_id"] for f in report["replay"]["failures"]}
            self.assertIn("REPLAY_ULP_DRIFT", fail_rules)
            self.assertIn("REPLAY_HASH_MISMATCH", fail_rules)
            self.assertGreater(report["replay"]["kernels"]["python"]["max_ulp_vs_ref"], 1)

    def test_comment_and_string_stripping_avoids_false_positives(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_comments_") as td:
            root = Path(td)
            srv = root / "server"
            _write(
                root,
                "engine_physics_next/Makefile",
                "# Do not use -ffast-math or -Ofast here\n"
                "STRICT = -ffp-contract=off -fno-fast-math\n"
                "all:\n"
                "\t$(CXX) -O2 $(STRICT) world.cpp -o world.so\n",
            )
            _write(
                root,
                "zenith/physics/clean.hpp",
                "// long double bad = std::sin(1.0);\n"
                "/* std::unordered_map<int, int> m; for (auto& kv : m) {} */\n"
                "const char* doc = \"long double std::cos(0.0)\";\n"
                "inline double ok(double x) { return x * 0.5; }\n",
            )
            _write(
                srv,
                "server-source/src/main/java/org/jfzr/physics/CleanPhysics.java",
                "package org.jfzr.physics;\n"
                "public class CleanPhysics {\n"
                "  // double x = Math.sin(1.0);\n"
                "  /* Set<Integer> s = new HashSet<>(); for (int v : s) out.add(v); */\n"
                "  public double ok(double a) { return StrictMath.sin(a); }\n"
                "}\n",
            )
            report = gate.evaluate_gate(root, server=srv, mode="strict", skip_replay=True)
            self.assertTrue(report["ok"], f"Unexpected findings: {report['blocking']}")
            self.assertEqual(report["total_findings"], 0)

    def test_false_positive_guardrails_for_safe_java_patterns(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_fp_") as td:
            root = Path(td)
            srv = root / "server"
            # Key-only HashMap lookup/removal (PracticeRecordingOracle pattern)
            _write(
                root,
                "tools/zenith_physics_tests/PracticeRecordingOracle.java",
                "import java.util.*;\n"
                "public final class PracticeRecordingOracle {\n"
                "  void run() {\n"
                "    Map<Long, List<Integer>> schedule = new HashMap<>();\n"
                "    schedule.computeIfAbsent(1L, k -> new ArrayList<>()).add(7);\n"
                "    List<Integer> due = schedule.remove(1L);\n"
                "    if (due != null) { due.size(); }\n"
                "  }\n"
                "}\n",
            )
            # Topology membership-only HashSet check (Epa pattern)
            _write(
                srv,
                "server-source/src/main/java/org/jfzr/physics/geometry/Epa.java",
                "package org.jfzr.physics.geometry;\n"
                "import java.util.*;\n"
                "public final class Epa {\n"
                "  static boolean verify(List<Integer> edges) {\n"
                "    Set<Integer> directed = new HashSet<>(edges);\n"
                "    for (Integer e : directed) {\n"
                "      if (!directed.contains(-e)) { return false; }\n"
                "    }\n"
                "    return true;\n"
                "  }\n"
                "}\n",
            )
            report = gate.evaluate_gate(root, server=srv, mode="strict", skip_replay=True)
            self.assertTrue(report["ok"], f"False positive triggered: {report['blocking']}")
            self.assertEqual(report["total_findings"], 0)

    def test_build_and_cpp_rules_catch_missing_flags_long_double_and_unordered(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_rules_") as td:
            root = Path(td)
            _write(
                root,
                "engine_physics_next/bad_flags.mk",
                "win32:\n"
                "\ti686-w64-mingw32-g++-posix -O2 -fno-fast-math a.cpp -o a.dll\n",
            )
            _write(
                root,
                "engine_physics_next/good_win32.mk",
                "win32:\n"
                "\ti686-w64-mingw32-g++-posix -O2 -ffp-contract=off -msse2 -mfpmath=sse a.cpp -o a.dll\n",
            )
            _write(
                root,
                "zenith/physics/new_traps.hpp",
                "#include <unordered_map>\n"
                "inline long double bad_acc(const std::unordered_map<int, double>& tbl) {\n"
                "  long double sum = 0;\n"
                "  for (const auto& kv : tbl) { sum += kv.second; }\n"
                "  return sum;\n"
                "}\n",
            )
            report = gate.evaluate_gate(root, mode="ratchet", skip_replay=True)
            self.assertFalse(report["ok"])
            pairs = {(item["file"], item["rule_id"]) for item in report["blocking"]}
            self.assertIn(("engine_physics_next/bad_flags.mk", "BUILD_MISSING_FP_CONTRACT_OFF"), pairs)
            self.assertIn(("engine_physics_next/bad_flags.mk", "BUILD_I686_MISSING_SSE2"), pairs)
            self.assertIn(("zenith/physics/new_traps.hpp", "CPP_LONG_DOUBLE"), pairs)
            self.assertIn(("zenith/physics/new_traps.hpp", "CPP_UNORDERED_ITERATION"), pairs)
            self.assertNotIn(("engine_physics_next/good_win32.mk", "BUILD_I686_MISSING_SSE2"), pairs)

    def test_real_repo_ratchet_and_strict_audit(self) -> None:
        server = REPO_ROOT.parent / "kritika_zero"
        srv_arg = server if server.is_dir() else None

        ratchet = gate.evaluate_gate(REPO_ROOT, server=srv_arg, mode="ratchet", skip_replay=True)
        self.assertTrue(ratchet["ok"], f"Unexpected ratchet blockers: {ratchet['blocking']}")
        self.assertEqual(ratchet["blocking_count"], 0)

        strict = gate.evaluate_gate(REPO_ROOT, server=srv_arg, mode="strict", skip_replay=True)
        self.assertFalse(strict["ok"])
        found_pairs = {(f["file"], f["rule_id"]) for f in strict["blocking"]}
        self.assertIn(("engine_physics_next/camera_gallery.mk", "BUILD_MISSING_FP_CONTRACT_OFF"), found_pairs)
        self.assertIn(("engine_physics_next/motion_match.mk", "BUILD_I686_MISSING_SSE2"), found_pairs)
        self.assertIn(("engine_physics_next/prop_section.mk", "BUILD_I686_MISSING_SSE2"), found_pairs)
        self.assertIn(("zenith/physics/duel_recorder.hpp", "CPP_WALLCLOCK_IN_DIGEST"), found_pairs)
        self.assertIn(("zenith/physics/motion_math.hpp", "CPP_LONG_DOUBLE"), found_pairs)
        # Zero false positives on known safe files
        found_files = {f["file"] for f in strict["blocking"]}
        self.assertNotIn("tools/zenith_physics_tests/PracticeRecordingOracle.java", found_files)
        self.assertNotIn("engine_physics_next/check.cpp", found_files)
        if srv_arg is not None:
            self.assertEqual(strict["total_findings"], 39)
            self.assertIn(
                ("server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java", "JAVA_UNORDERED_ITERATION"),
                found_pairs,
            )
            self.assertNotIn("server-source/src/main/java/org/jfzr/physics/geometry/Epa.java", found_files)

    def test_600_frame_10_run_replay_hits_frozen_golden_sha256(self) -> None:
        replay = gate.run_replay_verification(REPO_ROOT, server=None, runs=10, step_ulp_offset=0)
        self.assertTrue(replay["ok"], f"Replay failures: {replay['failures']}")
        self.assertTrue(replay["run_digests_consistent"])
        self.assertEqual(replay["golden_sha256"], gate.GOLDEN_600_SHA256)
        self.assertEqual(replay["kernels"]["python"]["sha256"], gate.GOLDEN_600_SHA256)
        self.assertEqual(replay["kernels"]["python"]["max_ulp_vs_ref"], 0)
        if "cpp" in replay["kernels"]:
            self.assertEqual(replay["kernels"]["cpp"]["sha256"], gate.GOLDEN_600_SHA256)
            self.assertEqual(replay["kernels"]["cpp"]["runs"], 10)
            self.assertEqual(replay["kernels"]["cpp"]["unique_digests"], 1)
            self.assertEqual(replay["kernels"]["cpp"]["max_ulp_vs_python"], 0)


if __name__ == "__main__":
    unittest.main()
