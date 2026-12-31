# 【模块职责】物理确定性发布门禁的快速单元测试与红灯回归套件，核验三处主干损坏检出与隔离探针契约。
# 【上游入口与下游输出】通过 python3 -m unittest 直接执行，所有夹具均在临时目录创建并销毁，不污染源码树。
# 【线程模型与不变量】单进程同步执行，核心用例在 5 秒内完成；不修改任何主干源码，不跳过关键断言。
# 【安全修改指南】增改门禁开关或 JSON 字段时同步更新本套件断言，保持每函数不超过 50 行与三层嵌套上限。
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.dont_write_bytecode = True

GATE_PATH = Path(__file__).resolve().parent / "physics_replay_determinism_gate.py"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("physics_replay_determinism_gate", GATE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


GATE = _load_gate_module()

CLEAN_SWEEP_HPP = """\
namespace zenith::geometry {
inline Sweep sweep(const Travel &a, const Travel &b, double skin) {
    SweepBounds bounds{};
    const double armA = spinArm(a);
    const double armB = spinArm(b);
    const bool hasSpin = armA > 0. || armB > 0.;
    Sweep result{};
    for (unsigned i = 0; i < 256; ++i) {
        if (!advanceSweepStep(bounds, d.normal, skin, i, result)) {
            return result;
        }
    }
    return result;
}
}
"""

CLEAN_AUTHORED_CPP = """\
#include "scene_swing_authored.hpp"
namespace {
bool helper() noexcept { return true; }
} // namespace
#include <type_traits>
namespace {
static_assert(sizeof(int) >= 4);
} // namespace
int kpu_authored_scene_v1() { return 0; }
"""

CLEAN_ARENA_CHECK_PY = """\
def java_files(server):
    source = server / "server-source/src"
    package = "java/org/jfzr/pvp/arena"
    names = ("DuelFrame", "DuelMotion", "DuelTimeline", "PracticeStyle")
    code = [source / "main" / package / (name + ".java") for name in names]
    return [*code, source / "test" / package / "DuelReplay.java"]
"""


def _write_synthetic_repo(
    root: Path,
    sweep_text: str = CLEAN_SWEEP_HPP,
    authored_text: str = CLEAN_AUTHORED_CPP,
    arena_py_text: str = CLEAN_ARENA_CHECK_PY,
) -> None:
    files = {
        root / "zenith/physics/sweep.hpp": sweep_text,
        root / "engine_physics_next/kpu_authored_scene_v1.cpp": authored_text,
        root / "tools/zenith_physics_tests/arena_check.py": arena_py_text,
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _write_minimal_java_fixture(repo_root: Path, server_root: Path) -> None:
    main_dir = server_root / GATE.JAVA_ARENA_SUBPATH
    test_file = server_root / GATE.JAVA_TEST_SUBPATH
    oracle_file = repo_root / GATE.ORACLE_JAVA_SUBPATH
    main_dir.mkdir(parents=True, exist_ok=True)
    test_file.parent.mkdir(parents=True, exist_ok=True)
    oracle_file.parent.mkdir(parents=True, exist_ok=True)
    (main_dir / "DuelFrame.java").write_text("package org.jfzr.pvp.arena; public class DuelFrame {}\n", encoding="utf-8")
    (main_dir / "DuelMotion.java").write_text("package org.jfzr.pvp.arena; public class DuelMotion {}\n", encoding="utf-8")
    (main_dir / "PracticeStyle.java").write_text("package org.jfzr.pvp.arena; public class PracticeStyle {}\n", encoding="utf-8")
    (main_dir / "DuelTimeline.java").write_text(
        "package org.jfzr.pvp.arena; public class DuelTimeline { void observe(PracticeStyle s) {} }\n",
        encoding="utf-8",
    )
    test_file.write_text("package org.jfzr.pvp.arena; public class DuelReplay {}\n", encoding="utf-8")
    oracle_file.write_text("public class PracticeRecordingOracle {}\n", encoding="utf-8")


class TestPhysicsReplayDeterminismGate(unittest.TestCase):
    def test_current_repo_head_reports_all_three_red_lights(self) -> None:
        report, rc = GATE.evaluate_gate(repo_root=REPO_ROOT)
        self.assertEqual(rc, 1)
        self.assertEqual(report["verdict"], "RED_LIGHT")
        self.assertEqual(report["head_breakage_count"], 3)
        by_id = {item["id"]: item for item in report["head_probes"]}
        self.assertEqual(by_id["sweep_hpp_breakage"]["status"], "RED_LIGHT")
        self.assertIn("duplicate_declaration:armA(2)", by_id["sweep_hpp_breakage"]["issues"])
        self.assertIn("unused_variable:epsilon", by_id["sweep_hpp_breakage"]["issues"])
        self.assertIn("double_step_advance_after_advanceSweepStep", by_id["sweep_hpp_breakage"]["issues"])
        self.assertEqual(by_id["authored_scene_namespace"]["status"], "RED_LIGHT")
        self.assertIn("unbalanced_braces:net_depth_1", by_id["authored_scene_namespace"]["issues"])
        self.assertEqual(by_id["arena_check_java_manifest"]["status"], "RED_LIGHT")
        self.assertIn("missing_PracticeStyle_java_in_java_files", by_id["arena_check_java_manifest"]["issues"])

    def test_clean_synthetic_repo_turns_green_automatically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_synthetic_repo(root)
            report, rc = GATE.evaluate_gate(repo_root=root)
        self.assertEqual(rc, 0)
        self.assertEqual(report["verdict"], "GREEN")
        self.assertEqual(report["head_breakage_count"], 0)
        self.assertTrue(all(item["status"] == "GREEN" for item in report["head_probes"]))

    def test_individual_probe_regressions_trigger_red_light(self) -> None:
        broken_authored = CLEAN_AUTHORED_CPP.replace("} // namespace\n#include <type_traits>", "#include <type_traits>")
        broken_arena = CLEAN_ARENA_CHECK_PY.replace(', "PracticeStyle"', "")
        cases = [
            ("authored_scene_namespace", {"authored_text": broken_authored}),
            ("arena_check_java_manifest", {"arena_py_text": broken_arena}),
        ]
        for expected_id, kwargs in cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_synthetic_repo(root, **kwargs)
                report, rc = GATE.evaluate_gate(repo_root=root)
            self.assertEqual(rc, 1)
            self.assertEqual(report["head_breakage_count"], 1)
            red_ids = [item["id"] for item in report["head_probes"] if item["status"] == "RED_LIGHT"]
            self.assertEqual(red_ids, [expected_id])

    def test_allow_known_head_breakage_and_isolated_probe_json_contract(self) -> None:
        fake_green = {
            "status": "GREEN",
            "backend_mask": 7,
            "cpp_backends": ["scalar", "sse2", "avx2"],
            "duel_21000": {"states": 21000, "bit_exact_match": True, "consensus_sha256": "a" * 64},
            "recording_1280": {"frames": 1280, "bit_exact_match": True, "consensus_sha256": "b" * 64},
        }
        report, rc = GATE.evaluate_gate(
            repo_root=REPO_ROOT,
            allow_known_head_breakage=True,
            isolated_probe=True,
            probe_runner=lambda _r, _s: fake_green,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(report["verdict"], "PASS_WITH_KNOWN_HEAD_BREAKAGE")
        self.assertTrue(report["allow_known_head_breakage"])
        self.assertTrue(report["isolated_probe_requested"])
        self.assertEqual(report["isolated_probe"]["status"], "GREEN")

        strict_report, strict_rc = GATE.evaluate_gate(
            repo_root=REPO_ROOT,
            allow_known_head_breakage=False,
            isolated_probe=True,
            probe_runner=lambda _r, _s: fake_green,
        )
        self.assertEqual(strict_rc, 1)
        self.assertEqual(strict_report["verdict"], "RED_LIGHT")

    def test_isolated_probe_failure_overrides_allow_known_head_breakage(self) -> None:
        fake_red = {"status": "RED_LIGHT", "duel_21000": {"bit_exact_match": False}}
        report, rc = GATE.evaluate_gate(
            repo_root=REPO_ROOT,
            allow_known_head_breakage=True,
            isolated_probe=True,
            probe_runner=lambda _r, _s: fake_red,
        )
        self.assertEqual(rc, 1)
        self.assertEqual(report["verdict"], "RED_LIGHT")

    def test_blocked_missing_toolchain_and_missing_server_repo(self) -> None:
        missing_tc = GATE.run_isolated_probe(REPO_ROOT, Path("/nonexistent"), which_fn=lambda _t: None)
        self.assertEqual(missing_tc["status"], "BLOCKED_MISSING_TOOLCHAIN")
        self.assertEqual(missing_tc["missing_tools"], ["g++", "javac", "java"])

        report_tc, rc_tc = GATE.evaluate_gate(
            repo_root=REPO_ROOT,
            allow_known_head_breakage=True,
            isolated_probe=True,
            probe_runner=lambda _r, _s: missing_tc,
        )
        self.assertEqual(rc_tc, 2)
        self.assertEqual(report_tc["verdict"], "BLOCKED_MISSING_TOOLCHAIN")

        missing_srv = GATE.run_isolated_probe(REPO_ROOT, Path("/nonexistent_kritika_zero"), which_fn=lambda t: f"/usr/bin/{t}")
        self.assertEqual(missing_srv["status"], "BLOCKED_MISSING_SERVER_REPO")
        report_srv, rc_srv = GATE.evaluate_gate(
            repo_root=REPO_ROOT,
            allow_known_head_breakage=True,
            isolated_probe=True,
            probe_runner=lambda _r, _s: missing_srv,
        )
        self.assertEqual(rc_srv, 2)
        self.assertEqual(report_srv["verdict"], "BLOCKED_MISSING_SERVER_REPO")

    def test_practice_style_omission_fails_javac_and_inclusion_passes(self) -> None:
        if not shutil.which("javac"):
            self.skipTest("javac unavailable in environment")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_repo = base / "repo"
            fake_server = base / "server"
            _write_minimal_java_fixture(fake_repo, fake_server)
            with self.assertRaises(RuntimeError) as ctx:
                GATE.build_isolated_java(fake_repo, fake_server, base / "build_omit", include_practice_style=False)
            self.assertIn("PracticeStyle", str(ctx.exception))
            classes, sources = GATE.build_isolated_java(
                fake_repo, fake_server, base / "build_full", include_practice_style=True
            )
            self.assertTrue((classes / "org/jfzr/pvp/arena/PracticeStyle.class").is_file())
            self.assertEqual(len(sources), 6)

    def test_cli_outputs_valid_json_and_writes_json_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "report.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = GATE.main(["--repo-root", str(REPO_ROOT), "--json-out", str(out_file)])
            self.assertEqual(rc, 1)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["verdict"], "RED_LIGHT")
            self.assertEqual(json.loads(out_file.read_text(encoding="utf-8")), parsed)


if __name__ == "__main__":
    unittest.main()
