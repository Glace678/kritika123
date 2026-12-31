# 【模块职责】L199 物理与录像绝对确定性发布门禁的独立自测套件，验证绿灯、3 类故障注入红灯与黄金哈希。
# 【上游入口与下游输出】同时兼容 python3 -m unittest 与 pytest，全部夹具在 TemporaryDirectory() 内创建并自动清理。
# 【线程模型与不变量】无 GPU 依赖，总耗时 < 5s，不写入仓库目录，不修改任何既有文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】python3 -m unittest tools/release_gates/test_l199_physics_replay_determinism_gate.py -v。
from __future__ import annotations

import binascii
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

GATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = GATE_DIR.parents[1]
GATE_PATH = GATE_DIR / "physics_replay_determinism_gate.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("physics_replay_determinism_gate", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GATE = _load_gate_module()


def _create_clean_fixture_repo(base: Path) -> tuple[Path, Path]:
    client = base / "client"
    server = base / "server"
    (client / "engine_physics_next").mkdir(parents=True)
    (client / "zenith/physics").mkdir(parents=True)
    (client / "tools/zenith_physics_tests").mkdir(parents=True)
    (client / "cross_platform_runtimes/linux").mkdir(parents=True)
    (client / "kritika_test").mkdir(parents=True)
    (server / "server-source/src/main/java/org/jfzr/physics").mkdir(parents=True)

    (client / "engine_physics_next/Makefile").write_text(
        "STRICT = -ffp-contract=off -fno-fast-math -fno-associative-math\n"
        "all:\n\t$(CXX) -std=c++20 -O2 $(STRICT) a.cpp -o a.so\n",
        encoding="utf-8",
    )
    (client / "zenith/physics/clean.hpp").write_text(
        "#pragma once\ninline double add(double a, double b) { return a + b; }\n",
        encoding="utf-8",
    )
    (client / ".gitattributes").write_text("*.sh text eol=lf\n*.py text eol=lf\n", encoding="utf-8")
    sh = client / "cross_platform_runtimes/linux/run.sh"
    sh.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
    os.chmod(sh, 0o755)
    cfg = client / "kritika_test/PatchConfig.ini"
    cfg.write_bytes(b"[Patch]\r\nVersion=1\r\n")
    cfg_sha = hashlib.sha256(cfg.read_bytes()).hexdigest()
    (client / "cross_platform_runtimes/linux/linux_play.py").write_text(
        f'FILES = {{"PatchConfig.ini": "{cfg_sha}"}}\n', encoding="utf-8"
    )
    (server / "server-source/src/main/java/org/jfzr/physics/CleanNav.java").write_text(
        "import java.util.*;\nclass CleanNav { void f() { Map<Integer, Integer> m = new LinkedHashMap<>(); "
        "for (Integer k : m.keySet()) {} } }\n",
        encoding="utf-8",
    )
    return client, server


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = GATE.main(argv)
    return rc, out.getvalue(), err.getvalue()


class TestL199PhysicsReplayDeterminismGate(unittest.TestCase):
    def test_green_clean_fixture_repo(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_test_green_") as td:
            client, server = _create_clean_fixture_repo(Path(td))
            report_path = Path(td) / "report.json"
            rc, stdout, _ = _run_cli([
                "--repo", str(client), "--server", str(server),
                "--mode", "strict", "--repeats", "2", "--kernels", "python",
                "--json-out", str(report_path),
            ])
            self.assertEqual(rc, 0)
            summary = json.loads(stdout)
            self.assertTrue(summary["passed"])
            self.assertEqual(summary["blocking_count"], 0)
            self.assertEqual(summary["golden_sha256"], GATE.GOLDEN_SHA256)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["replay_gate"]["max_ulp_diff"], 0)
            self.assertIn("python_ieee754", report["replay_gate"]["executed_kernels"])

    def test_golden_hash_600_frames_10_repeats(self) -> None:
        res = GATE.run_replay_gate(REPO_ROOT, None, repeats=10, kernels_mode="python", inject="none")
        self.assertEqual(res["findings"], [])
        self.assertEqual(res["max_ulp_diff"], 0)
        py_kernel = res["kernels"]["python_ieee754"]
        self.assertTrue(py_kernel["all_repeats_equal"])
        self.assertEqual(py_kernel["repeats"], 10)
        self.assertEqual(py_kernel["sha256"], GATE.GOLDEN_SHA256)
        self.assertEqual(len(res["dul1_sample"]), 304)
        self.assertEqual(struct.unpack_from("<I", res["dul1_sample"], 0)[0], 0x314C5544)

    def test_inject_fast_math_red_light(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_test_fm_") as td:
            client, server = _create_clean_fixture_repo(Path(td))
            bad_mk = client / "engine_physics_next/bad.mk"
            bad_mk.write_text("CXXFLAGS = -O3 -ffast-math\n\t$(CXX) $(CXXFLAGS) x.cpp -o x\n", encoding="utf-8")
            report_path = Path(td) / "fm.json"
            rc, _, _ = _run_cli([
                "--repo", str(client), "--server", str(server),
                "--mode", "strict", "--repeats", "1", "--kernels", "python",
                "--json-out", str(report_path),
            ])
            self.assertEqual(rc, 1)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            rules = [(f["rule_id"], f["file"], f["line"]) for f in report["blocking_findings"]]
            self.assertIn(("FORBIDDEN_FP_FLAG", "engine_physics_next/bad.mk", 1), rules)

            rc_cli, _, _ = _run_cli([
                "--repo", str(client), "--mode", "ratchet", "--repeats", "1",
                "--kernels", "python", "--self-test-inject", "fast-math",
            ])
            self.assertEqual(rc_cli, 1)

    def test_inject_unordered_hashset_red_light(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_test_hs_") as td:
            client, server = _create_clean_fixture_repo(Path(td))
            bad_java = server / "server-source/src/main/java/org/jfzr/physics/BadSet.java"
            bad_java.write_text(
                "import java.util.*;\nclass BadSet {\n"
                "  List<Integer> run() {\n"
                "    Set<Integer> ids = new HashSet<>();\n"
                "    List<Integer> out = new ArrayList<>();\n"
                "    for (Integer id : ids) { out.add(id); }\n"
                "    return out;\n"
                "  }\n}\n",
                encoding="utf-8",
            )
            report_path = Path(td) / "hs.json"
            rc, _, _ = _run_cli([
                "--repo", str(client), "--server", str(server),
                "--mode", "strict", "--repeats", "1", "--kernels", "python",
                "--json-out", str(report_path),
            ])
            self.assertEqual(rc, 1)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            matched = [
                f for f in report["blocking_findings"]
                if f["rule_id"] == "UNORDERED_CONTAINER_ITERATION" and f["file"].endswith("BadSet.java")
            ]
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0]["line"], 6)

            rc_cli, _, _ = _run_cli([
                "--repo", str(client), "--mode", "ratchet", "--repeats", "1",
                "--kernels", "python", "--self-test-inject", "hashset",
            ])
            self.assertEqual(rc_cli, 1)

    def test_inject_gt1_ulp_drift_red_light(self) -> None:
        with tempfile.TemporaryDirectory(prefix="l199_test_ulp_") as td:
            client, _ = _create_clean_fixture_repo(Path(td))
            report_path = Path(td) / "ulp.json"
            rc, _, _ = _run_cli([
                "--repo", str(client), "--mode", "strict", "--repeats", "1",
                "--kernels", "python", "--self-test-inject", "ulp2",
                "--json-out", str(report_path),
            ])
            self.assertEqual(rc, 1)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["replay_gate"]["max_ulp_diff"], 2)
            ulp_findings = [f for f in report["blocking_findings"] if f["rule_id"] == "REPLAY_ULP_DRIFT"]
            self.assertEqual(len(ulp_findings), 1)
            self.assertIn("+2 ULP", ulp_findings[0]["detail"])

    def test_real_repo_static_coverage_and_false_positive_exclusion(self) -> None:
        server_candidate = REPO_ROOT.parent / "kritika_zero"
        server = server_candidate if server_candidate.is_dir() else None
        audit = GATE.run_static_audit(REPO_ROOT, server)
        scanned = set(audit["scanned_files"])
        for build_file in (
            "engine_physics_next/Makefile",
            "engine_physics_next/authored_scene.mk",
            "engine_physics_next/camera_gallery.mk",
            "engine_physics_next/motion_match.mk",
            "engine_physics_next/pose_timebox.mk",
            "engine_physics_next/prop_section.mk",
            "engine_physics_next/shore_world.mk",
            "tools/win22_native_build.py",
        ):
            self.assertIn(build_file, scanned)

        pairs = {(f["rule_id"], f["file"]) for f in audit["findings"]}
        for mk in ("camera_gallery.mk", "motion_match.mk", "prop_section.mk"):
            self.assertIn(("MISSING_STRICT_FP_FLAG", f"engine_physics_next/{mk}"), pairs)
        for hdr in (
            "engine_physics_next/surface_moments.hpp",
            "zenith/physics/motion_math.hpp",
            "zenith/physics/manifold.hpp",
            "zenith/physics/cap_loops.hpp",
            "zenith/physics/mesh_section_policy.hpp",
        ):
            self.assertIn(("LONG_DOUBLE_IN_PROD", hdr), pairs)

        # False-positive exclusions
        flagged_files = {f["file"] for f in audit["findings"]}
        self.assertFalse(any(fp.endswith("PracticeRecordingOracle.java") for fp in flagged_files))
        self.assertFalse(any(fp.endswith("Epa.java") for fp in flagged_files))
        self.assertNotIn("tools/zenith_physics_tests/verify.py", flagged_files)
        self.assertNotIn("tools/zenith_physics_tests/spark_check.py", flagged_files)

        if server is not None:
            self.assertIn(
                ("UNORDERED_CONTAINER_ITERATION", "server:server-source/src/main/java/org/jfzr/physics/fluid/NavTerrain.java"),
                pairs,
            )

    def test_strict_vs_ratchet_mode_on_real_repo(self) -> None:
        rc_strict, strict_out, _ = _run_cli([
            "--repo", str(REPO_ROOT), "--mode", "strict", "--repeats", "1", "--kernels", "python",
        ])
        self.assertEqual(rc_strict, 1)
        self.assertGreater(json.loads(strict_out)["blocking_count"], 0)

        rc_ratchet, ratchet_out, _ = _run_cli([
            "--repo", str(REPO_ROOT), "--mode", "ratchet", "--repeats", "1", "--kernels", "python",
        ])
        self.assertEqual(rc_ratchet, 0)
        ratchet_summary = json.loads(ratchet_out)
        self.assertEqual(ratchet_summary["blocking_count"], 0)
        self.assertGreater(ratchet_summary["baseline_warning_count"], 0)

    def test_dlr1_header_contract_and_crc_rejection(self) -> None:
        body = b"\x00" * 64
        size = 32 + len(body)
        raw = bytearray(GATE.DLR1_HEADER.pack(b"DLR1", size, 1280, 600, 660, 10, 20, 0) + body)
        crc = binascii.crc32(raw[:28] + raw[32:]) & 0xFFFFFFFF
        struct.pack_into("<I", raw, 28, crc)
        ok_res = GATE.verify_dlr1_header(bytes(raw))
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["magic_le"], "0x31524c44")
        raw[40] ^= 0x01
        self.assertFalse(GATE.verify_dlr1_header(bytes(raw))["ok"])

    def test_invalid_args_and_missing_path_exit_2(self) -> None:
        rc1, _, _ = _run_cli(["--repo", "/tmp/nonexistent_l199_repo_xyz"])
        self.assertEqual(rc1, 2)
        rc2, _, _ = _run_cli(["--repo", str(REPO_ROOT), "--repeats", "0"])
        self.assertEqual(rc2, 2)


if __name__ == "__main__":
    unittest.main()
