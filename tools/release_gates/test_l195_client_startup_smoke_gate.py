#!/usr/bin/env python3
"""【模块职责】L195 客户端冷启动发布门禁的 12 类标准发版事故注入回归测试套件。
【上游入口与下游输出】通过 importlib 加载 client_startup_smoke_gate.py，在临时沙盒构造健康快照与 12 类故障样本并输出 unittest 断言。
【线程模型与不变量】所有注入样本均写入 tempfile.TemporaryDirectory 并在用例结束自动销毁，严格不修改仓库内任何存量文件。
【安全修改指南】严禁新建 tools/release_gates/__init__.py；禁止弱化 12 类事故阻断断言或跳过任何错误码检查。
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = Path(__file__).resolve().with_name("client_startup_smoke_gate.py")


def load_gate_module():
    spec = importlib.util.spec_from_file_location("l195_client_startup_smoke_gate", GATE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load gate module from {GATE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GATE = load_gate_module()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_crlf_ps1(dst: Path, text: str) -> None:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    dst.write_bytes(b"\xef\xbb\xbf" + normalized.encode("utf-8"))


FIXTURE_COPY_FILES = (
    "kritika_test/systemconfig.xml", "kritika_test/systemconfig.template.xml",
    "kritika_test/systemconfig.diag.xml", "tools/templates/systemconfig.xml",
    "kritika_test/WorldList.xml", "kritika_test/PatchConfig.ini",
    "kritika_test/启动游戏.cmd", "kritika_test/启动服务端.cmd", "kritika_test/画面设置.cmd",
    "kritika_test/start-local-game.ps1", "kritika_test/diagnose-local-env.ps1",
    "kritika_test/profiles/balanced-144hz.xml", "kritika_test/profiles/p18/T01.xml",
    "kritika_test/profiles/p9/physx-144.xml", "kritika_test/tools/KritikaLauncher.manifest",
    "config/p18_language_catalog.json", "tools/p18_release/assemble_kit.py",
    "tools/p18_release/isolated_installer.py",
)


def _write_synthetic_launcher_and_overlay(root: Path) -> None:
    tools_dir = root / "kritika_test/tools"
    bal_sha = _sha256(root / "kritika_test/profiles/balanced-144hz.xml")
    physx_sha = _sha256(root / "kritika_test/profiles/p9/physx-144.xml")
    (tools_dir / "HelperModule.cs").write_text("namespace K { class HelperModule {} }\n", encoding="utf-8")
    (tools_dir / "KritikaLauncher.cs").write_text(
        "namespace K { class Launcher {\n"
        "  static void Main() { var _ = typeof(HelperModule); }\n"
        "  static void BuildPinnedProfiles() {\n"
        f'    {{ "balanced-144hz.xml", "{bal_sha}" }},\n'
        f'    {{ "p9/physx-144.xml", "{physx_sha}" }},\n'
        "  }\n}\n}\n",
        encoding="utf-8",
    )
    (tools_dir / "KritikaLauncher.sources").write_text("KritikaLauncher.cs\nHelperModule.cs\n", encoding="utf-8")
    tracked = (
        "kritika_test/PatchConfig.ini", "kritika_test/WorldList.xml",
        "kritika_test/systemconfig.xml", "kritika_test/profiles/balanced-144hz.xml",
        "kritika_test/diagnose-local-env.ps1", "kritika_test/tools/KritikaLauncher.cs",
    )
    lines = [f"{_sha256(root / rel)}  {rel}" for rel in tracked]
    (root / "overlay.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


def stage_clean_repo_fixture(root: Path) -> Path:
    """在临时目录构建一份 100% 健康的最小可启动仓库快照，用于精准注入 12 类单点故障。"""
    for rel in FIXTURE_COPY_FILES:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / rel, dst)
    diag = root / "kritika_test/diagnose-local-env.ps1"
    _write_crlf_ps1(diag, GATE.decode_strict_utf8(diag.read_bytes()))
    _write_synthetic_launcher_and_overlay(root)
    return root


def _codes(report: dict) -> set[str]:
    return {item["code"] for item in report["blocking_failures"]}


class TestL195ClientStartupSmokeGate(unittest.TestCase):
    def test_clean_fixture_passes_and_cli_writes_json_report(self):
        with tempfile.TemporaryDirectory(prefix="l195-clean-") as tmp:
            fixture = stage_clean_repo_fixture(Path(tmp))
            json_out = Path(tmp) / "out" / "gate_report.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = GATE.main(["--repo-root", str(fixture), "--json-out", str(json_out)])
            self.assertEqual(rc, 0, buf.getvalue())
            report = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(report["gate_id"], "L195_CLIENT_STARTUP_SMOKE_GATE")
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["blocking_failures"], [])
            self.assertEqual(len(report["checks"]), 6)
            self.assertLess(report["duration_ms"], 3000.0)

    def test_live_repo_baseline_detects_23_defects_under_3000ms(self):
        report = GATE.run_gate(REPO_ROOT)
        self.assertEqual(report["gate_id"], "L195_CLIENT_STARTUP_SMOKE_GATE")
        self.assertEqual(report["status"], "FAIL")
        self.assertLess(report["duration_ms"], 3000.0)
        self.assertEqual(len(report["blocking_failures"]), 23)

    def test_fault_01_xml_missing_closing_tag(self):
        with tempfile.TemporaryDirectory(prefix="l195-f01-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            (fx / "kritika_test/systemconfig.xml").write_text("<config><gateway><ip value='127.0.0.1'/>", encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("XML_SYNTAX_ERROR", _codes(report))

    def test_fault_02_worldlist_empty_node_or_external_ip(self):
        with tempfile.TemporaryDirectory(prefix="l195-f02a-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            (fx / "kritika_test/WorldList.xml").write_text(
                '<?xml version="1.0" encoding="utf-8"?><allm><WorldStatusServerList type="array"/></allm>',
                encoding="utf-8",
            )
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("WORLDLIST_EMPTY", _codes(report))

        with tempfile.TemporaryDirectory(prefix="l195-f02b-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            wl = fx / "kritika_test/WorldList.xml"
            wl.write_text(wl.read_text(encoding="utf-8").replace("127.0.0.1:23333", "203.0.113.9:23333"), encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("WORLDLIST_INVALID_ENDPOINT", _codes(report))

    def test_fault_03_sources_missing_cs_file(self):
        with tempfile.TemporaryDirectory(prefix="l195-f03-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            src = fx / "kritika_test/tools/KritikaLauncher.sources"
            src.write_text(src.read_text(encoding="utf-8") + "Launcher/GhostMissing.cs\n", encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("SOURCES_MISSING_CS", _codes(report))

    def test_fault_04_sources_omits_active_referenced_cs(self):
        with tempfile.TemporaryDirectory(prefix="l195-f04-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            (fx / "kritika_test/tools/KritikaLauncher.sources").write_text("KritikaLauncher.cs\n", encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("SOURCES_UNREGISTERED_CS", _codes(report))

    def test_fault_05_missing_default_systemconfig_template(self):
        with tempfile.TemporaryDirectory(prefix="l195-f05-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            (fx / "kritika_test/systemconfig.template.xml").unlink()
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("MISSING_TEMPLATE_XML", _codes(report))

    def test_fault_06_language_catalog_broken_or_invalid_sha256(self):
        with tempfile.TemporaryDirectory(prefix="l195-f06-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            cat = fx / "config/p18_language_catalog.json"
            data = json.loads(cat.read_text(encoding="utf-8"))
            data["locales"]["en-EN"]["archive"]["sha256"] = "not-a-valid-sha256"
            del data["locales"]["ja-JP"]["font"]
            cat.write_text(json.dumps(data, indent=2), encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            codes = _codes(report)
            self.assertIn("LANG_CATALOG_INVALID_SHA256", codes)
            self.assertIn("LANG_CATALOG_BROKEN_ENTRY", codes)

    def test_fault_07_invalid_resolution_0x0(self):
        with tempfile.TemporaryDirectory(prefix="l195-f07-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            prof = fx / "kritika_test/profiles/balanced-144hz.xml"
            text = prof.read_text(encoding="utf-8").replace(
                "</Option>", '    <Resolution type="wstring" value="(0, 0 )" />\n  </Option>',
            )
            prof.write_text(text, encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("INVALID_RESOLUTION", _codes(report))

    def test_fault_08_invalid_refresh_rate_and_port(self):
        with tempfile.TemporaryDirectory(prefix="l195-f08-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            prof = fx / "kritika_test/profiles/balanced-144hz.xml"
            prof.write_text(
                prof.read_text(encoding="utf-8").replace(
                    '<ForegroundMaxFrameRate type="float" value="144" />',
                    '<ForegroundMaxFrameRate type="float" value="999" />',
                ),
                encoding="utf-8",
            )
            sys_cfg = fx / "kritika_test/systemconfig.xml"
            sys_cfg.write_text(
                sys_cfg.read_text(encoding="utf-8").replace('value="23332"', 'value="70000"'),
                encoding="utf-8",
            )
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            codes = _codes(report)
            self.assertIn("INVALID_REFRESH_RATE", codes)
            self.assertIn("INVALID_PORT", codes)

    def test_fault_09_pinned_profile_hash_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="l195-f09-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            cs = fx / "kritika_test/tools/KritikaLauncher.cs"
            cs.write_text(
                cs.read_text(encoding="utf-8").replace(
                    _sha256(fx / "kritika_test/profiles/balanced-144hz.xml"), "0" * 64,
                ),
                encoding="utf-8",
            )
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("PINNED_PROFILE_SHA_MISMATCH", _codes(report))

    def test_fault_10_overlay_sha256_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="l195-f10-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            ov = fx / "overlay.sha256"
            lines = ov.read_text(encoding="utf-8").splitlines()
            lines[0] = ("f" * 64) + "  kritika_test/PatchConfig.ini"
            ov.write_text("\n".join(lines) + "\n", encoding="utf-8")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("OVERLAY_SHA_MISMATCH", _codes(report))

    def test_fault_11_ps1_missing_utf8_bom_or_lf_only(self):
        with tempfile.TemporaryDirectory(prefix="l195-f11a-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            ps1 = fx / "kritika_test/start-local-game.ps1"
            ps1.write_bytes(ps1.read_bytes()[3:])
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("PS1_MISSING_UTF8_BOM", _codes(report))

        with tempfile.TemporaryDirectory(prefix="l195-f11b-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            ps1 = fx / "kritika_test/diagnose-local-env.ps1"
            ps1.write_bytes(ps1.read_bytes().replace(b"\r\n", b"\n"))
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("PS1_NON_CRLF", _codes(report))

    def test_fault_12_patch_config_missing_utf16le_bom_or_invalid_language(self):
        with tempfile.TemporaryDirectory(prefix="l195-f12a-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            (fx / "kritika_test/PatchConfig.ini").write_bytes(b"[Language]\r\nCurrent=en-en\r\n[World]\r\nCurrent=1\r\n")
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("PATCH_BOM_ERROR", _codes(report))

        with tempfile.TemporaryDirectory(prefix="l195-f12b-") as tmp:
            fx = stage_clean_repo_fixture(Path(tmp))
            bad = "[Language]\r\nCurrent=xx-INVALID\r\n[World]\r\nCurrent=1\r\n"
            (fx / "kritika_test/PatchConfig.ini").write_bytes(b"\xff\xfe" + bad.encode("utf-16-le"))
            report = GATE.run_gate(fx)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("PATCH_INVALID_LANGUAGE", _codes(report))


if __name__ == "__main__":
    unittest.main()
