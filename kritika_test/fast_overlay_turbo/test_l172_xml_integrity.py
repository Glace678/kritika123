#!/usr/bin/env python3
# 【模块职责】验证 l172_xml_integrity_gate.py 的基线锁定、严格验收与多类负向阻断回归测试。
# 【上游入口与下游输出】通过 unittest 调用真实目录与隔离临时副本，断言零误报与 100% 负向阻断。
# 【线程模型与不变量】所有变异均发生在 TemporaryDirectory 内，绝不触碰真实目录与 overlay.sha256。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增门禁规则时必须同步补充至少一条正例与负向注入用例。
from __future__ import annotations

from pathlib import Path
import re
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

    def test_negative_duplicate_and_unexpected_action_list_containers_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            action_file = dst / "Database/ActionCommandList_Turbo.xml"
            txt = action_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</allm>",
                '<ActionList><item value="/Action/../../Cheat.xml"/></ActionList>'
                "<ExtraActionContainer/>"
                "</allm>",
                1,
            )
            action_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("action_list_duplicate_container", cats)
            self.assertIn("action_list_unexpected_child", cats)
            self.assertIn("action_list_path_traversal", cats)

    def test_negative_duplicate_and_unexpected_dblist_containers_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            db_file = dst / "Database/DBList.xml"
            txt = db_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</allm>",
                '<DatabaseList><EvilPath value="/Database/../../Evil.xml"/></DatabaseList>'
                "<ExtraDbContainer/>"
                "</allm>",
                1,
            )
            db_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("dblist_duplicate_container", cats)
            self.assertIn("dblist_unexpected_child", cats)
            self.assertIn("dblist_path_traversal", cats)

    def test_negative_duplicate_and_unexpected_perf_containers_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            perf_file = dst / "PerformanceStateReferenceTable.xml"
            txt = perf_file.read_text(encoding="utf-8")
            injected = txt.replace(
                "</PerformanceStateReferenceTable>",
                '<Nvidia><item type="pair"><key value="amd radeon(tm) graphics"/><value value="-5"/></item></Nvidia>'
                "<Intel/>"
                "</PerformanceStateReferenceTable>"
                '<PerformanceStateReferenceTable><Nvidia/><AMD/><Etc/></PerformanceStateReferenceTable>',
                1,
            )
            perf_file.write_text(injected, encoding="utf-8")

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            cats = {f.category for f in unexpected}
            self.assertIn("perf_duplicate_container", cats)
            self.assertIn("perf_unexpected_child", cats)
            self.assertIn("perf_invalid_score", cats)
            self.assertIn("perf_duplicate_key", cats)
            dup_keys = {f.key for f in unexpected if f.category == "perf_duplicate_container"}
            self.assertIn("Nvidia", dup_keys)
            self.assertIn("PerformanceStateReferenceTable", dup_keys)

    def test_negative_path_traversal_variants_block_in_dblist_and_action_lists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_turbo_xmls(dst)
            db_file = dst / "Database/DBList.xml"
            db_file.write_text(
                db_file.read_text(encoding="utf-8").replace(
                    "</DatabaseList>",
                    '<EscapeParent value="/Database/../../Evil.xml"/>'
                    '<EscapeDot value="/Database/./Evil.xml"/>'
                    "</DatabaseList>",
                    1,
                ),
                encoding="utf-8",
            )
            ovr_file = dst / "Database/OverrideCommandList_Turbo.xml"
            ovr_file.write_text(
                ovr_file.read_text(encoding="utf-8").replace(
                    "</ActionList>",
                    '<item value="/Action/../../Cheat.xml"/>'
                    '<item value="/Database/Action/./Cheat.xml"/>'
                    '<item value="/Database/Action/Warrior.xml|../Evil"/>'
                    '<item value="/Database/Action/../../Cheat.xml|WARRIOR"/>'
                    "</ActionList>",
                    1,
                ),
                encoding="utf-8",
            )

            findings = gate.audit_directory(dst)
            passed, _, unexpected = gate.evaluate_findings(findings, strict=False)
            self.assertFalse(passed)
            db_trav = [f for f in unexpected if f.category == "dblist_path_traversal"]
            act_trav = [f for f in unexpected if f.category == "action_list_path_traversal"]
            self.assertEqual(len(db_trav), 2)
            self.assertEqual(len(act_trav), 4)


if __name__ == "__main__":
    unittest.main()
