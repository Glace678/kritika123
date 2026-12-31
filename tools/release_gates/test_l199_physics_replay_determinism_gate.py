# 【模块职责】L199 物理回放确定性静态棘轮与 600 帧回放门禁自动化单测套件。
# 【上游入口与下游输出】验证实仓 39 项静态陷阱精准命中、零误报边界、3 类人工故障注入 100% 红灯阻断及黄金 SHA-256。
# 【线程模型与不变量】无 GPU 纯临时沙箱夹具执行；零修改仓库源码，同时兼容 unittest 与 pytest 且总耗时 < 5s。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v 验证。
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import physics_replay_determinism_gate as gate  # noqa: E402


def _locate_server_repo() -> Path | None:
    for candidate in (
        REPO_ROOT.parent / "kritika_zero",
        Path("/tmp/repos/kritika_zero"),
        Path("/app/kritika_zero"),
    ):
        if (candidate / "physics_kernel").is_dir() and (candidate / "server-source").is_dir():
            return candidate
    return None


class PhysicsReplayDeterminismGateTests(unittest.TestCase):
    def test_static_audit_real_repo_coverage_and_zero_false_positives(self) -> None:
        server = _locate_server_repo()
        exit_ratchet, ratchet_payload = gate.evaluate_gate(
            repo=REPO_ROOT, server=server, mode="ratchet", skip_replay=True
        )
        exit_strict, strict_payload = gate.evaluate_gate(
            repo=REPO_ROOT, server=server, mode="strict", skip_replay=True
        )
        self.assertEqual(exit_ratchet, 0, f"Unexpected new violations: {ratchet_payload['blocking_violations']}")
        self.assertEqual(exit_strict, 1)
        self.assertGreaterEqual(ratchet_payload["scan_counts"]["build_files"], 8)

        by_rule: dict[str, set[str]] = {}
        for item in strict_payload["blocking_violations"]:
            by_rule.setdefault(item["rule_id"], set()).add(item["file"])

        self.assertEqual(by_rule.get("BUILD_MISSING_FP_CONTRACT_OFF"), {"engine_physics_next/camera_gallery.mk"})
        self.assertEqual(
            by_rule.get("BUILD_MISSING_I686_SSE2"),
            {"engine_physics_next/motion_match.mk", "engine_physics_next/prop_section.mk"},
        )
        self.assertEqual(
            by_rule.get("CPP_LONG_DOUBLE"),
            {
                "engine_physics_next/surface_moments.hpp",
                "zenith/physics/cap_loops.hpp",
                "zenith/physics/manifold.hpp",
                "zenith/physics/mesh_section_policy.hpp",
                "zenith/physics/motion_math.hpp",
            },
        )
        self.assertEqual(by_rule.get("CPP_WALLCLOCK_IN_DIGEST"), {"zenith/physics/duel_recorder.hpp"})
        self.assertNotIn("BUILD_FORBIDDEN_FLAG", by_rule)

        flagged_files = {item["file"] for item in strict_payload["blocking_violations"]}
        for excluded in (
            "tools/zenith_physics_tests/PracticeRecordingOracle.java",
            "engine_physics_next/check.cpp",
            "engine_physics_next/zenith_fabric_types.h",
            "engine_physics_next/zenith_world_v2.h",
            "engine_physics_next/Makefile",
            "engine_physics_next/authored_scene.mk",
            "engine_physics_next/pose_timebox.mk",
            "engine_physics_next/shore_world.mk",
            "tools/win22_native_build.py",
        ):
            self.assertNotIn(excluded, flagged_files)

        if server is not None:
            self.assertEqual(strict_payload["static_total"], 39)
            self.assertEqual(ratchet_payload["baseline_warnings_count"], 39)
            self.assertEqual(len(by_rule.get("CPP_LIBM_TRANSCENDENTAL", set())), 18)
            self.assertEqual(len(by_rule.get("JAVA_MATH_TRANSCENDENTAL", set())), 11)
            self.assertEqual(
                by_rule.get("JAVA_UNORDERED_ITER_OUTPUT"),
                {"server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java"},
            )
            self.assertNotIn("server-source/src/main/java/org/jfzr/physics/geometry/Epa.java", flagged_files)
            self.assertNotIn(
                "server-source/src/main/java/org/jfzr/physics/authored/TrainingLabLayout.java", flagged_files
            )
        else:
            self.assertEqual(strict_payload["static_total"], 25)
            self.assertEqual(len(by_rule.get("CPP_LIBM_TRANSCENDENTAL", set())), 16)

    def test_comment_and_string_stripping_prevents_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "safe.mk").write_text(
                "# Never enable -ffast-math or -Ofast or -march=native\n"
                "all:\n"
                "\t$(CXX) -std=c++20 -O2 -ffp-contract=off -fno-fast-math -fno-associative-math a.cpp -o a.so\n",
                encoding="utf-8",
            )
            (root / "safe.hpp").write_text(
                "// Do not use long double or std::sin(x) or std::unordered_set\n"
                "/* long double x = std::cos(1.0); */\n"
                'inline const char* note() { return "-ffast-math long double std::sin(1.0)"; }\n'
                "inline double ok(double x) { return x * 0.5; }\n",
                encoding="utf-8",
            )
            (root / "SafeOracle.java").write_text(
                "// HashSet<Integer> s = new HashSet<>(); for (int x : s) out.add(x);\n"
                "/* Math.sin(1.0) */\n"
                "import java.util.*;\n"
                "class SafeOracle {\n"
                "  void run() {\n"
                "    Map<Long, String> schedule = new HashMap<>();\n"
                "    schedule.put(1L, \"a\");\n"
                "    String hit = schedule.remove(1L);\n"
                "    double v = StrictMath.sin(1.0);\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            code, payload = gate.evaluate_gate(repo=root, mode="strict", skip_replay=True)
            self.assertEqual(code, 0, f"Unexpected false positives: {payload['blocking_violations']}")

    def test_fault_injection_ffast_math_and_forbidden_flags_red_light(self) -> None:
        for flag in ("-ffast-math", "-Ofast", "-march=native", "-fassociative-math", "-funsafe-math-optimizations"):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "bad.mk").write_text(
                    f"all:\n\t$(CXX) -std=c++20 -O2 -ffp-contract=off {flag} a.cpp -o a.so\n",
                    encoding="utf-8",
                )
                code_ratchet, payload = gate.evaluate_gate(repo=root, mode="ratchet", skip_replay=True)
                self.assertNotEqual(code_ratchet, 0, f"Flag {flag} was not blocked in ratchet mode")
                rules = {v["rule_id"] for v in payload["blocking_violations"]}
                self.assertIn("BUILD_FORBIDDEN_FLAG", rules)
                self.assertEqual(payload["blocking_violations"][0]["file"], "bad.mk")
                self.assertEqual(payload["blocking_violations"][0]["line"], 2)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "build_bad.py").write_text(
                'import subprocess\n'
                'subprocess.run(["g++", "-O2", "-ffast-math", "-ffp-contract=off", "a.cpp"])\n',
                encoding="utf-8",
            )
            code_py, payload_py = gate.evaluate_gate(repo=root, mode="ratchet", skip_replay=True)
            self.assertNotEqual(code_py, 0)
            self.assertEqual(payload_py["blocking_violations"][0]["rule_id"], "BUILD_FORBIDDEN_FLAG")

    def test_fault_injection_unordered_hashset_iteration_red_light(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "BadOrder.java").write_text(
                "import java.util.*;\n"
                "public class BadOrder {\n"
                "  List<String> collect(List<String> src) {\n"
                "    Set<String> items = new HashSet<>(src);\n"
                "    List<String> out = new ArrayList<>();\n"
                "    for (String item : items) {\n"
                "      out.add(item);\n"
                "    }\n"
                "    return out;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            code, payload = gate.evaluate_gate(repo=root, mode="ratchet", skip_replay=True)
            self.assertNotEqual(code, 0)
            self.assertEqual(payload["blocking_violations"][0]["rule_id"], "JAVA_UNORDERED_ITER_OUTPUT")
            self.assertEqual(payload["blocking_violations"][0]["line"], 6)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bad_iter.hpp").write_text(
                "#include <unordered_set>\n"
                "void step() {\n"
                "  std::unordered_set<int> ids{1, 2, 3};\n"
                "  for (int id : ids) {\n"
                "    (void)id;\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            code, payload = gate.evaluate_gate(repo=root, mode="ratchet", skip_replay=True)
            self.assertNotEqual(code, 0)
            self.assertEqual(payload["blocking_violations"][0]["rule_id"], "CPP_UNORDERED_CONTAINER_ITER")

    def test_ratchet_blocks_new_missing_flags_and_long_double(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "new_target.mk").write_text(
                "all:\n"
                "\t$(CXX) -std=c++20 -O2 -fno-fast-math sim.cpp -o sim.so\n"
                "\ti686-w64-mingw32-g++ -std=c++20 -O2 -ffp-contract=off sim.cpp -o sim.dll\n",
                encoding="utf-8",
            )
            (root / "new_math.hpp").write_text("inline long double accum(long double x) { return x; }\n", encoding="utf-8")
            code, payload = gate.evaluate_gate(repo=root, mode="ratchet", skip_replay=True)
            self.assertNotEqual(code, 0)
            rules = {v["rule_id"] for v in payload["blocking_violations"]}
            self.assertEqual(rules, {"BUILD_MISSING_FP_CONTRACT_OFF", "BUILD_MISSING_I686_SSE2", "CPP_LONG_DOUBLE"})

    def test_600_frame_10x_replay_hits_frozen_golden_sha256(self) -> None:
        report, findings = gate.run_replay_verification(repo=REPO_ROOT, server=None, repeats=10, inject_ulp=0)
        self.assertEqual(findings, [])
        self.assertTrue(report["all_equal_golden"])
        self.assertEqual(report["reference_sha256"], gate.GOLDEN_SHA256)
        self.assertEqual(report["max_ulp_diff"], 0)
        self.assertEqual(report["repeats"], 10)
        self.assertTrue(report["kernels"]["python_ref"]["consistent"])

    def test_fault_injection_gt_1_ulp_drift_red_light(self) -> None:
        code, payload = gate.evaluate_gate(
            repo=REPO_ROOT, mode="ratchet", repeats=1, skip_static=True, inject_ulp=2
        )
        self.assertNotEqual(code, 0)
        rules = {v["rule_id"] for v in payload["blocking_violations"]}
        self.assertIn("REPLAY_ULP_DRIFT", rules)
        self.assertIn("REPLAY_HASH_MISMATCH", rules)
        self.assertGreaterEqual(payload["replay"]["max_ulp_diff"], 2)

    def test_cli_end_to_end_ratchet_strict_and_ulp_injection(self) -> None:
        script = GATE_DIR / "physics_replay_determinism_gate.py"
        res_ratchet = subprocess.run(
            [sys.executable, str(script), "--repo", str(REPO_ROOT), "--mode", "ratchet", "--repeats", "2", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_ratchet.returncode, 0, res_ratchet.stderr)
        data = json.loads(res_ratchet.stdout)
        self.assertEqual(data["blocking_violations_count"], 0)
        self.assertEqual(data["replay"]["reference_sha256"], gate.GOLDEN_SHA256)

        res_strict = subprocess.run(
            [sys.executable, str(script), "--repo", str(REPO_ROOT), "--mode", "strict", "--skip-replay"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_strict.returncode, 1)

        res_ulp = subprocess.run(
            [sys.executable, str(script), "--repo", str(REPO_ROOT), "--skip-static", "--repeats", "1", "--inject-ulp", "2"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_ulp.returncode, 1)
        self.assertIn("REPLAY_ULP_DRIFT", res_ulp.stdout)


if __name__ == "__main__":
    unittest.main()
