#!/usr/bin/env python3
# 【模块职责】验证 l172_xml_integrity_gate.py 的基线锁定、严格验收与多类负向阻断回归测试。
# 【上游入口与下游输出】通过 unittest 调用真实目录与隔离临时副本，断言零误报与 100% 负向阻断。
# 【线程模型与不变量】所有变异均发生在 TemporaryDirectory 内，绝不触碰真实目录与 overlay.sha256。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增门禁规则时必须同步补充至少一条正例与负向注入用例。
from __future__ import annotations

from pathlib import Path
import re
import runpy
import xml.etree.ElementTree as ET
from unittest.mock import patch
import shutil
import subprocess
import sys
import tempfile
import unittest

TURBO_DIR = Path(__file__).resolve().parent
if str(TURBO_DIR) not in sys.path:
    sys.path.insert(0, str(TURBO_DIR))

import l172_xml_integrity_gate as gate  # noqa: E402


def _copy_turbo_xmls(dst: Path) -> None:
    for rel_path in gate.EXPECTED_XML_FILES:
        src_file = TURBO_DIR / rel_path
        dst_file = dst / rel_path
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)


class TestL172XmlIntegrityGate(unittest.TestCase):
    def test_overlay_encodings_preserve_the_same_authored_fields(self) -> None:
        import codecs
        tools = TURBO_DIR.parent / "tools"
        with patch.object(sys, "path", [str(tools), *sys.path]):
            api = runpy.run_path(str(tools / "turbo_xml_compaction.py"))
        document = '  <allm><item value="雪与🌊">混合 &amp; text</item></allm>'
        formats = (
            ("utf-8", b""), ("utf-8", codecs.BOM_UTF8),
            ("utf-16-le", b""), ("utf-16-le", codecs.BOM_UTF16_LE),
            ("utf-16-be", b""), ("utf-16-be", codecs.BOM_UTF16_BE),
            ("utf-32-le", b""), ("utf-32-le", codecs.BOM_UTF32_LE),
            ("utf-32-be", b""), ("utf-32-be", codecs.BOM_UTF32_BE),
        )
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "source.xml", Path(tmp) / "out.xml"
            for encoding, bom in formats:
                with self.subTest(encoding=encoding, bom=bom):
                    original = bom + document.encode(encoding)
                    src.write_bytes(original)
                    api["process_one_xml"]((str(src), str(out)))
                    self.assertEqual(out.read_bytes(), document.strip().encode())
                    self.assertEqual(ET.tostring(api["parse_xml_root"](original)), ET.tostring(ET.parse(out).getroot()))
                    self.assertEqual(src.read_bytes(), original)

    def test_action_lists_route_real_commands_and_publish_only_valid_manifests(self) -> None:
        tools = TURBO_DIR.parent / "tools"
        with patch.object(sys, "path", [str(tools), *sys.path]):
            build_lists = runpy.run_path(str(tools / "build-turbo-overlay.py"))["optimize_action_command_lists"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "ActionList.xml"
            manifest.write_text('<allm><ActionList><item value="real.xml"/><!--<item value="ghost.xml"/>-->'
                                '<item value="empty.xml"/></ActionList></allm>', encoding="utf-8")
            (root / "real.xml").write_bytes('<allm><OverrideCommands><item/></OverrideCommands></allm>'.encode("utf-16"))
            (root / "empty.xml").write_text('<allm><ActionCommands><!--empty--></ActionCommands></allm>', encoding="utf-8")
            config = root / "DBList.xml"
            config.write_text('<allm><ActionCommandListFilePath value="old"/></allm>', encoding="utf-8")
            original = manifest.read_bytes()
            with self.assertRaises(ValueError):
                build_lists(root)
            self.assertEqual(manifest.read_bytes(), original)
            self.assertFalse((root / "ActionCommandList_Turbo.xml").exists())
            config.write_bytes((
                '<?xml version="1.0" encoding="UTF-16"?><allm><!--<ActionCommandListFilePath value="example"/>-->'
                '<note><![CDATA[<OverrideCommandListFilePath value="example"/>]]></note>'
                '<ActionCommandListFilePath value="old"/><OverrideCommandListFilePath value="old"/></allm>'
            ).encode("utf-16"))
            stats = build_lists(root)
            self.assertEqual((stats["action_list_orig"], stats["action_command_files"], stats["override_command_files"]), (2, 0, 1))
            routes = ET.parse(config)
            self.assertEqual(routes.find("ActionCommandListFilePath").get("value"), "/Database/ActionCommandList_Turbo.xml")
            self.assertEqual(routes.find("note").text, '<OverrideCommandListFilePath value="example"/>')
            items = ET.parse(root / "OverrideCommandList_Turbo.xml").findall("./ActionList/item")
            self.assertEqual([item.attrib["value"] for item in items], ["real.xml"])

    def test_gpu_table_inserts_real_vendor_keys_without_overwriting_existing_scores(self) -> None:
        tools = TURBO_DIR.parent / "tools"
        with patch.object(sys, "path", [str(tools), *sys.path]):
            build_table = runpy.run_path(str(tools / "build-turbo-overlay.py"))["build_gpu_table"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "PerformanceStateReferenceTable.xml"
            out = root / "output.xml"
            source.write_bytes((
                '<allm><PerformanceStateReferenceTable><AMD><!--"amd radeon(tm) graphics"--></AMD>'
                '<Etc><item><key value="GAMEVIEWER VIRTUAL DISPLAY ADAPTER"/>'
                '<value value="4030"/></item></Etc></PerformanceStateReferenceTable></allm>'
            ).encode("utf-16"))
            with patch.dict(build_table.__globals__, {"FAST_OV_P4": root}):
                build_table(out)
                table = ET.parse(out)
                self.assertEqual(table.find(".//AMD/item/key").get("value"), "amd radeon(tm) graphics")
                self.assertEqual(table.find(".//AMD/item/value").get("value"), "5501")
                self.assertEqual([v.get("value") for v in table.findall(".//Etc/item/value")], ["4030"])
                before = out.read_bytes()
                source.write_text("<allm><PerformanceStateReferenceTable/></allm>", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "AMD"):
                    build_table(out)
                self.assertEqual(out.read_bytes(), before)

    def test_unsuccessful_overlay_publish_keeps_the_last_visible_release(self) -> None:
        tools = TURBO_DIR.parent / "tools"
        with patch.object(sys, "path", [str(tools), *sys.path]):
            publish = runpy.run_path(str(tools / "build-turbo-overlay.py"))["_swap_staging_dir"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / "output"
            release.mkdir()
            (release / "version").write_bytes(b"previous")
            with self.assertRaises(OSError):
                publish(root / "missing-stage", release)
            self.assertEqual((release / "version").read_bytes(), b"previous")
            # Previous process stopped between moving the release and publishing its replacement.
            release.rename(root / "output.old")
            with self.assertRaises(OSError):
                publish(root / "missing-stage", release)
            self.assertEqual((release / "version").read_bytes(), b"previous")

    def test_real_directory_baseline_lock_passes_with_exact_10_anomalies(self) -> None:
        findings = gate.audit_directory(TURBO_DIR)
        passed, matched, unexpected = gate.evaluate_findings(findings, strict=False)
        self.assertTrue(passed)
        self.assertEqual(len(findings), 10)
        self.assertEqual(len(matched), 10)
        self.assertEqual(len(unexpected), 0)
        self.assertEqual({f.fingerprint() for f in findings}, gate.HISTORICAL_BASELINE)

    def test_real_directory_strict_reports_all_10_anomalies(self) -> None:
        findings = gate.audit_directory(TURBO_DIR)
        passed, matched, unexpected = gate.evaluate_findings(findings, strict=True)
        self.assertFalse(passed)
        self.assertEqual(len(matched), 0)
        self.assertEqual(len(unexpected), 10)

    def test_cli_baseline_lock_and_strict_exit_codes(self) -> None:
        script = TURBO_DIR / "l172_xml_integrity_gate.py"
        res_lock = subprocess.run(
            [sys.executable, str(script), "--baseline-lock"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_lock.returncode, 0, res_lock.stdout + res_lock.stderr)
        self.assertIn("baseline_matched=10/10", res_lock.stdout)

        res_strict = subprocess.run(
            [sys.executable, str(script), "--strict"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_strict.returncode, 1, res_strict.stdout + res_strict.stderr)
        self.assertIn("total=10", res_strict.stdout)

    def test_negative_new_trailing_whitespace_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            action_file = dst / "Database/ActionCommandList_Turbo.xml"
            txt = action_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</ActionList>",
                '<item value="/Database/Action/Player/NewTestClass.xml "/>' + "</ActionList>",
                1,
            )
            action_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            self.assertTrue(any(f.category == "action_list_whitespace" for f in unexpected))

    def test_negative_action_list_backslash_duplicate_and_bad_pipe_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            ovr_file = dst / "Database/OverrideCommandList_Turbo.xml"
            txt = ovr_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</ActionList>",
                '<item value="/Database\\Action\\Bad.xml"/>'
                '<item value="/Database/Action/Dup.xml"/>'
                '<item value="/Database/Action/dup.xml"/>'
                '<item value="/Database/Action/Pipe.xml|A|B"/>'
                "</ActionList>",
                1,
            )
            ovr_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("action_list_backslash", cats)
            self.assertIn("action_list_duplicate", cats)
            self.assertIn("action_list_invalid_pipe", cats)

    def test_negative_dblist_new_duplicate_tag_and_bad_path_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            db_file = dst / "Database/DBList.xml"
            txt = db_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</DatabaseList>",
                '<NewDupKey value="/Database/A.xml"/>'
                '<NewDupKey value="/Database/B.xml"/>'
                '<BadRelPath value="Database/NoLeadingSlash.xml"/>'
                "</DatabaseList>",
                1,
            )
            db_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("dblist_duplicate_tag", cats)
            self.assertIn("dblist_invalid_path", cats)

    def test_negative_new_utf8_bom_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            db_file = dst / "Database/DBList.xml"
            db_file.write_bytes(gate.UTF8_BOM + db_file.read_bytes())

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            self.assertTrue(any(f.category == "header_contract" and f.file == "Database/DBList.xml" for f in unexpected))

    def test_negative_broken_xml_syntax_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            perf_file = dst / "PerformanceStateReferenceTable.xml"
            perf_file.write_text("<allm><broken></allm>", encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            self.assertTrue(any(f.category == "xml_syntax" for f in unexpected))

    def test_negative_duplicate_gpu_key_and_score_conflict_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            perf_file = dst / "PerformanceStateReferenceTable.xml"
            txt = perf_file.read_text(encoding="utf-8")
            dup_entry = (
                '<item type="pair"><key value="amd radeon(tm) graphics"/>'
                '<value value="9999"/></item></AMD>'
            )
            perf_file.write_text(txt.replace("</AMD>", dup_entry, 1), encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("perf_duplicate_key", cats)
            self.assertIn("perf_score_conflict", cats)

    def test_cleaned_copy_passes_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            for preset in ("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml"):
                p = dst / preset
                text = p.read_bytes().decode("utf-8-sig")
                cleaned = gate.COMMENT_RE.sub("", text)
                p.write_bytes(cleaned.encode("utf-8"))

            for rel in gate.ACTION_LIST_FILES:
                p = dst / rel
                text = p.read_text(encoding="utf-8")
                cleaned = re.sub(r'value="([^"]+)"', lambda m: f'value="{m.group(1).strip()}"', text)
                p.write_text(cleaned, encoding="utf-8")

            db_file = dst / "Database/DBList.xml"
            db_txt = db_file.read_text(encoding="utf-8")
            db_txt = db_txt.replace('<BattleExpTablePath value="/Database/BattleExpTable.xml"/>', "", 1)
            db_txt = db_txt.replace('<PreventLeaveInfoPath value="/Database/PreventLeave/PreventLeaveInfo.xml"/>', "", 1)
            db_file.write_text(db_txt, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=True)
            self.assertTrue(passed, unexpected)
            self.assertEqual(len(findings), 0)


if __name__ == "__main__":
    unittest.main()
