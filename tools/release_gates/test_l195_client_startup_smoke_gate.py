"""【模块职责】L195 客户端首启门禁回归测试套件，覆盖基线通过与编码、模板、语言目录四类断链注入阻断。
【上游入口与下游输出】从仓库复制只读基线到独立临时沙盒目录，注入违约样本调用 client_startup_smoke_gate；输出 unittest 断言结果。
【线程模型与不变量】所有篡改仅发生于 TemporaryDirectory 沙盒，不修改任何仓库存量脚本、XML 或语言配置。
【安全修改指南】不得放宽任何负例阻断断言；新增门禁规则须同步补充对应注入用例并运行 unittest 验证。
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import client_startup_smoke_gate as gate


def _normalize_ps1_crlf(path: Path) -> None:
    raw = path.read_bytes()
    body = raw[3:] if raw.startswith(gate.UTF8_BOM) else raw
    text = body.decode("utf-8", errors="strict")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    path.write_bytes(gate.UTF8_BOM + normalized.encode("utf-8"))


def _stage_clean_sandbox(tmp_root: Path) -> Path:
    sandbox = tmp_root / "repo"
    for rel in (
        "kritika_test/PatchConfig.ini",
        "kritika_test/systemconfig.xml",
        "kritika_test/systemconfig.template.xml",
        "kritika_test/systemconfig.diag.xml",
        "tools/templates/systemconfig.xml",
        "tools/p18_release/assemble_kit.py",
        "tools/p18_release/isolated_installer.py",
        "config/p18_language_catalog.json",
    ):
        src = REPO_ROOT / rel
        dst = sandbox / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    kritika_src = REPO_ROOT / "kritika_test"
    for pattern in ("*.ps1", "*.cmd"):
        for src in sorted(kritika_src.rglob(pattern)):
            rel = src.relative_to(REPO_ROOT)
            dst = sandbox / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            if src.suffix.lower() == ".ps1":
                _normalize_ps1_crlf(dst)
    return sandbox


def _check_map(report: dict) -> dict[str, dict]:
    return {item["name"]: item for item in report["checks"]}


class TestL195ClientStartupSmokeGate(unittest.TestCase):
    def test_clean_sandbox_baseline_passes(self):
        with tempfile.TemporaryDirectory(prefix="l195-pass-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            report = gate.run_gate(sandbox)
            self.assertTrue(report["ok"], report)
            checks = _check_map(report)
            lang = checks["language_catalog_and_patch_config"]
            self.assertEqual(lang["patch_current"], "en-en")
            self.assertEqual(lang["canonical_locale"], "en-EN")
            self.assertEqual(lang["catalog_locale_count"], 16)

    def test_utf8_chinese_cmd_with_chcp_65001_passes_and_without_fails(self):
        with tempfile.TemporaryDirectory(prefix="l195-cmd-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            cmd_path = sandbox / "kritika_test" / "一键安装测试.cmd"
            good = "@echo off\r\nsetlocal\r\nchcp 65001 >nul\r\necho 中文启动提示\r\n"
            cmd_path.write_bytes(good.encode("utf-8"))
            self.assertTrue(gate.run_gate(sandbox)["ok"])

            bad = "@echo off\r\nsetlocal\r\necho 中文启动提示\r\n"
            cmd_path.write_bytes(bad.encode("utf-8"))
            report = gate.run_gate(sandbox)
            self.assertFalse(report["ok"])
            errs = _check_map(report)["scripts_encoding_and_ast"]["errors"]
            self.assertTrue(any("chcp 65001" in msg for msg in errs), errs)

    def test_injection_ps1_pure_lf_and_missing_bom_blocked(self):
        with tempfile.TemporaryDirectory(prefix="l195-ps1-lf-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            target = sandbox / "kritika_test" / "diagnose-local-env.ps1"
            lf_raw = target.read_bytes().replace(b"\r\n", b"\n")
            target.write_bytes(lf_raw)
            report = gate.run_gate(sandbox)
            self.assertFalse(report["ok"])
            errs = _check_map(report)["scripts_encoding_and_ast"]["errors"]
            self.assertTrue(any("diagnose-local-env.ps1" in msg and "CRLF" in msg for msg in errs), errs)

            _normalize_ps1_crlf(target)
            target.write_bytes(target.read_bytes()[3:])
            report_no_bom = gate.run_gate(sandbox)
            self.assertFalse(report_no_bom["ok"])
            errs_bom = _check_map(report_no_bom)["scripts_encoding_and_ast"]["errors"]
            self.assertTrue(any("UTF-8 BOM" in msg for msg in errs_bom), errs_bom)

    def test_injection_patch_config_missing_utf16le_bom_and_lf_blocked(self):
        with tempfile.TemporaryDirectory(prefix="l195-patch-bom-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            patch = sandbox / "kritika_test" / "PatchConfig.ini"
            patch.write_bytes(b"[Language]\r\nCurrent=en-en\r\n[World]\r\nCurrent=1\r\n")
            report = gate.run_gate(sandbox)
            self.assertFalse(report["ok"])
            errs = _check_map(report)["language_catalog_and_patch_config"]["errors"]
            self.assertTrue(any("UTF-16LE BOM" in msg for msg in errs), errs)

            lf_utf16 = gate.UTF16LE_BOM + "[Language]\nCurrent=en-en\n[World]\nCurrent=1\n".encode("utf-16-le")
            patch.write_bytes(lf_utf16)
            report_lf = gate.run_gate(sandbox)
            self.assertFalse(report_lf["ok"])
            errs_lf = _check_map(report_lf)["language_catalog_and_patch_config"]["errors"]
            self.assertTrue(any("CRLF" in msg for msg in errs_lf), errs_lf)

    def test_injection_language_catalog_broken_link_and_invalid_sha256_blocked(self):
        with tempfile.TemporaryDirectory(prefix="l195-catalog-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            patch = sandbox / "kritika_test" / "PatchConfig.ini"
            broken_ini = gate.UTF16LE_BOM + "[Language]\r\nCurrent=xx-unknown\r\n[World]\r\nCurrent=1\r\n".encode(
                "utf-16-le"
            )
            patch.write_bytes(broken_ini)
            report_link = gate.run_gate(sandbox)
            self.assertFalse(report_link["ok"])
            errs_link = _check_map(report_link)["language_catalog_and_patch_config"]["errors"]
            self.assertTrue(any("xx-unknown" in msg for msg in errs_link), errs_link)

        with tempfile.TemporaryDirectory(prefix="l195-sha-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            catalog_path = sandbox / "config" / "p18_language_catalog.json"
            data = json.loads(catalog_path.read_text(encoding="utf-8"))
            data["locales"]["en-EN"]["font"]["sha256"] = "NOT_A_VALID_SHA256"
            data["locales"]["zh-Hans"]["items"]["bytes"] = 0
            catalog_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            report_sha = gate.run_gate(sandbox)
            self.assertFalse(report_sha["ok"])
            errs_sha = _check_map(report_sha)["language_catalog_and_patch_config"]["errors"]
            self.assertTrue(any("en-EN.font.sha256" in msg for msg in errs_sha), errs_sha)
            self.assertTrue(any("zh-Hans.items.bytes" in msg for msg in errs_sha), errs_sha)

    def test_injection_missing_default_template_and_diag_guardrail(self):
        with tempfile.TemporaryDirectory(prefix="l195-xml-miss-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            (sandbox / "kritika_test" / "systemconfig.template.xml").unlink()
            report = gate.run_gate(sandbox)
            self.assertFalse(report["ok"])
            errs = _check_map(report)["xml_templates_and_diag_guardrail"]["errors"]
            self.assertTrue(any("systemconfig.template.xml" in msg and "缺失默认首启模板" in msg for msg in errs), errs)

        with tempfile.TemporaryDirectory(prefix="l195-xml-diag-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            diag = sandbox / "kritika_test" / "systemconfig.diag.xml"
            diag_text = diag.read_text(encoding="utf-8").replace("127.0.0.1", "10.0.0.8")
            diag.write_text(diag_text, encoding="utf-8")
            report_diag = gate.run_gate(sandbox)
            self.assertFalse(report_diag["ok"])
            errs_diag = _check_map(report_diag)["xml_templates_and_diag_guardrail"]["errors"]
            self.assertTrue(any("systemconfig.diag.xml" in msg and "非回环地址" in msg for msg in errs_diag), errs_diag)

    def test_injection_release_python_ast_syntax_error_blocked(self):
        with tempfile.TemporaryDirectory(prefix="l195-ast-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            installer = sandbox / "tools" / "p18_release" / "isolated_installer.py"
            installer.write_text("def broken(:\n    pass\n", encoding="utf-8")
            report = gate.run_gate(sandbox)
            self.assertFalse(report["ok"])
            errs = _check_map(report)["scripts_encoding_and_ast"]["errors"]
            self.assertTrue(any("isolated_installer.py" in msg and "AST" in msg for msg in errs), errs)

    def test_cli_json_exit_codes(self):
        with tempfile.TemporaryDirectory(prefix="l195-cli-") as tmp:
            sandbox = _stage_clean_sandbox(Path(tmp))
            script = GATE_DIR / "client_startup_smoke_gate.py"
            ok_proc = subprocess.run(
                [sys.executable, str(script), "--repo-root", str(sandbox), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            self.assertTrue(json.loads(ok_proc.stdout)["ok"])

            (sandbox / "tools" / "templates" / "systemconfig.xml").unlink()
            fail_proc = subprocess.run(
                [sys.executable, str(script), "--repo-root", str(sandbox), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(fail_proc.returncode, 1)
            self.assertFalse(json.loads(fail_proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
