# 【模块职责】验证覆盖层只读 SHA-256 核验器、PathGuard 防绕过与防阴影扫描的 20+ 组正反例。
# 【上游入口与下游输出】上游导入 overlay_integrity_verifier；下游由 unittest 执行并输出门禁结论。
# 【线程模型与不变量】所有测试在独立临时目录构造夹具，绝不修改仓库存量文件或 overlay.sha256。
# 【安全修改指南】新增防护规则时须同步补齐对抗夹具，严禁放宽断言以掩盖漏报或误报。

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

LAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAB_DIR.parent.parent
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import overlay_integrity_verifier as verifier  # noqa: E402


def _write_file(root: Path, rel_path: str, content: bytes) -> Path:
    target = root.joinpath(*rel_path.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def _write_manifest(root: Path, rel_paths: list[str], name: str = "overlay.sha256") -> Path:
    lines: list[str] = []
    for rel in sorted(rel_paths):
        digest = hashlib.sha256(root.joinpath(*rel.split("/")).read_bytes()).hexdigest()
        lines.append(f"{digest}  {rel}")
    manifest_path = root / name
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path


def _build_clean_fixture(root: Path) -> tuple[Path, list[str]]:
    drop_src = REPO_ROOT / "kritika_test/fast_overlay/Database/DropRuleInfos.xml"
    high_src = REPO_ROOT / "kritika_test/fast_overlay_turbo/DefaultHigh.xml"
    formula_src = REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua"
    config_src = REPO_ROOT / "config/combat-feel-rules.json"
    samples = {
        "kritika_test/fast_overlay/Database/DropRuleInfos.xml": drop_src.read_bytes(),
        "kritika_test/fast_overlay_turbo/DefaultHigh.xml": high_src.read_bytes(),
        "Resource/Common/Script/Formula/Enhance.lua": formula_src.read_bytes(),
        "config/combat-feel-rules.json": config_src.read_bytes(),
    }
    for rel, raw in samples.items():
        _write_file(root, rel, raw)
    rel_list = sorted(samples.keys())
    return _write_manifest(root, rel_list), rel_list


class OverlayIntegrityVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_clean_baseline_zero_false_positives_with_bom_samples(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        auditor = verifier.ManifestAuditor()
        report = auditor.run_audit(self.root, manifest, mode="all")
        self.assertTrue(report.ok, report.format_text())
        self.assertEqual(len(report.all_findings()), 0)
        self.assertEqual(report.checked_manifest_entries, 4)
        self.assertEqual(report.scanned_files, 4)

    def test_02_multi_encoding_bom_reader_handles_utf16le_and_utf8_bom(self) -> None:
        drop_path = REPO_ROOT / "kritika_test/fast_overlay/Database/DropRuleInfos.xml"
        high_path = REPO_ROOT / "kritika_test/fast_overlay_turbo/DefaultHigh.xml"
        drop_text, drop_enc = verifier.read_text_with_bom(drop_path)
        high_text, high_enc = verifier.read_text_with_bom(high_path)
        self.assertEqual(drop_enc, "utf-16")
        self.assertEqual(high_enc, "utf-8-sig")
        self.assertIn("<", drop_text)
        self.assertIn("<", high_text)

    def test_03_tampered_manifest_digest_length_blocked(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        lines = manifest.read_text(encoding="utf-8").splitlines()
        lines[0] = "deadbeef  config/combat-feel-rules.json"
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertEqual(report.malformed_manifest_lines[0].code, "MALFORMED_MANIFEST_LINE")

    def test_04_tampered_manifest_single_space_separator_blocked(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        text = manifest.read_text(encoding="utf-8").replace("  ", " ", 1)
        manifest.write_text(text, encoding="utf-8")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertTrue(any(f.code == "MALFORMED_MANIFEST_LINE" for f in report.malformed_manifest_lines))

    def test_05_duplicate_manifest_key_blocked(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        lines = manifest.read_text(encoding="utf-8").splitlines()
        lines.append(lines[0])
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertTrue(any(f.code == "DUPLICATE_MANIFEST_KEY" for f in report.malformed_manifest_lines))

    def test_06_empty_manifest_blocked(self) -> None:
        manifest = self.root / "overlay.sha256"
        manifest.write_text("", encoding="utf-8")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertEqual(report.malformed_manifest_lines[0].code, "EMPTY_MANIFEST")

    def test_07_one_byte_tampering_detected_as_hash_mismatch(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        target = self.root / "Resource/Common/Script/Formula/Enhance.lua"
        raw = bytearray(target.read_bytes())
        raw[0] ^= 0x01
        target.write_bytes(bytes(raw))
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.hash_mismatches), 1)
        self.assertEqual(report.hash_mismatches[0].code, "HASH_MISMATCH")

    def test_08_missing_manifest_file_detected(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        (self.root / "config/combat-feel-rules.json").unlink()
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.missing_files), 1)
        self.assertEqual(report.missing_files[0].code, "MISSING_FILE")

    def test_09_shadow_xml_lua_sbf_json_blocked_in_all_four_trees(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        shadows = [
            "kritika_test/fast_overlay/evil.xml",
            "kritika_test/fast_overlay_turbo/evil.sbf",
            "Resource/Common/Script/Formula/evil.lua",
            "config/evil.json",
        ]
        for rel in shadows:
            _write_file(self.root, rel, b"injected")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest, mode="shadow")
        self.assertFalse(report.ok)
        found = {f.path: f for f in report.unlisted_shadow_files}
        self.assertEqual(set(found.keys()), set(shadows))
        for rel in shadows:
            self.assertEqual(found[rel].severity, "HIGH")
            self.assertEqual(found[rel].code, "UNLISTED_HIGH_RISK_SHADOW_FILE")

    def test_10_shadow_non_target_extension_still_audited(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        _write_file(self.root, "config/readme.tmp", b"wild file")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest, mode="shadow")
        self.assertFalse(report.ok)
        self.assertEqual(len(report.unlisted_shadow_files), 1)
        self.assertEqual(report.unlisted_shadow_files[0].code, "UNLISTED_SHADOW_FILE")
        self.assertEqual(report.unlisted_shadow_files[0].severity, "MEDIUM")

    def test_11_case_collision_in_manifest_blocked(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        _write_file(self.root, "Resource/Common/Script/Formula/enhance.lua", b"return 1\n")
        extra_sha = verifier.sha256_file(self.root / "Resource/Common/Script/Formula/enhance.lua")
        with manifest.open("a", encoding="utf-8") as handle:
            handle.write(f"{extra_sha}  Resource/Common/Script/Formula/enhance.lua\n")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertTrue(any(v.code == "CASE_COLLISION" for v in report.path_violations))

    def test_12_case_collision_on_disk_blocked(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        _write_file(self.root, "Resource/Common/Script/Formula/enhance.lua", b"return 2\n")
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        self.assertTrue(any(v.code == "CASE_COLLISION" for v in report.path_violations))

    def test_13_windows_trailing_space_and_dot_blocked(self) -> None:
        guard = verifier.PathGuard()
        self.assertFalse(guard.validate_relative_path("config/rules.json ", "test"))
        self.assertFalse(guard.validate_relative_path("config/rules.json.", "test"))
        self.assertFalse(guard.validate_relative_path("config /rules.json", "test"))
        codes = [v.code for v in guard.violations]
        self.assertEqual(codes, ["WINDOWS_TRAILING_CHAR_BYPASS"] * 3)

    def test_14_windows_reserved_device_names_and_control_chars_blocked(self) -> None:
        guard = verifier.PathGuard()
        for bad in ("config/CON.xml", "config/nul", "config/COM1.lua", "config/LPT9.json", "config/a\x07b.xml"):
            self.assertFalse(guard.validate_relative_path(bad, "test"))
        self.assertEqual(len(guard.violations), 5)
        self.assertTrue(all(v.code == "WINDOWS_TRAILING_CHAR_BYPASS" for v in guard.violations))

    def test_15_ntfs_ads_backslash_and_traversal_blocked(self) -> None:
        guard = verifier.PathGuard()
        cases = (
            "config/combat-feel-rules.json:Zone.Identifier",
            "config\\combat-feel-rules.json",
            "config/../overlay.sha256",
            "/etc/passwd",
            "config//combat-feel-rules.json",
        )
        for bad in cases:
            self.assertFalse(guard.validate_relative_path(bad, "test"))
        self.assertEqual(len(guard.violations), 5)
        self.assertTrue(all(v.code == "ADS_OR_TRAVERSAL_BYPASS" for v in guard.violations))

    def test_16_symlink_file_and_symlink_dir_intercepted(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        outside = self.root / "outside_secret.xml"
        outside.write_bytes(b"<secret/>")
        link_file = self.root / "config/escape.xml"
        os.symlink(outside, link_file)
        link_dir = self.root / "kritika_test/fast_overlay/escape_dir"
        os.symlink(self.root, link_dir)
        report = verifier.ManifestAuditor().run_audit(self.root, manifest)
        self.assertFalse(report.ok)
        sym_hits = [v for v in report.path_violations if v.code == "SYMLINK_OR_REPARSE_BYPASS"]
        self.assertGreaterEqual(len(sym_hits), 2)

    def test_17_windows_reparse_point_attribute_intercepted(self) -> None:
        fake_stat = mock.Mock(st_mode=0o100644, st_file_attributes=verifier.FILE_ATTRIBUTE_REPARSE_POINT)
        with mock.patch("overlay_integrity_verifier.os.lstat", return_value=fake_stat):
            self.assertTrue(verifier.is_symlink_or_reparse(self.root / "config/combat-feel-rules.json"))

    def test_18_target_dir_mirror_mode_and_cli_json_exit_codes(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        game_root = self.root / "GameRoot"
        for sub in ("kritika_test", "Resource", "config"):
            shutil.copytree(self.root / sub, game_root / sub)
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            code = verifier.main([
                "--root", str(self.root),
                "--baseline-manifest", str(manifest),
                "--target-dir", str(game_root),
                "--json",
            ])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        _write_file(game_root, "kritika_test/fast_overlay/cheat_shadow.xml", b"<cheat/>")
        buf2 = io.StringIO()
        with mock.patch("sys.stdout", buf2):
            code2 = verifier.main([
                "--root", str(self.root),
                "--baseline-manifest", str(manifest),
                "--target-dir", str(game_root),
                "--json",
            ])
        self.assertEqual(code2, 1)
        payload2 = json.loads(buf2.getvalue())
        self.assertFalse(payload2["ok"])
        self.assertEqual(payload2["summary"]["unlisted_shadow_files"], 1)

    def test_19_mode_isolation_manifest_vs_shadow(self) -> None:
        manifest, _ = _build_clean_fixture(self.root)
        _write_file(self.root, "config/unlisted.lua", b"return 0\n")
        auditor = verifier.ManifestAuditor()
        manifest_report = auditor.run_audit(self.root, manifest, mode="manifest")
        shadow_report = auditor.run_audit(self.root, manifest, mode="shadow")
        self.assertTrue(manifest_report.ok)
        self.assertFalse(shadow_report.ok)
        self.assertEqual(len(shadow_report.unlisted_shadow_files), 1)

    def test_20_repo_end_to_end_performance_and_real_audit_findings(self) -> None:
        auditor = verifier.ManifestAuditor()
        report = auditor.run_audit(REPO_ROOT, REPO_ROOT / "overlay.sha256", mode="all")
        self.assertLess(report.elapsed_ms, 1500.0, f"Audit exceeded 1.5s: {report.elapsed_ms:.2f}ms")
        self.assertFalse(report.ok)
        self.assertEqual(report.checked_manifest_entries, 125)
        self.assertGreaterEqual(len(report.hash_mismatches), 13)
        self.assertGreaterEqual(len(report.unlisted_shadow_files), 12)


if __name__ == "__main__":
    unittest.main()
