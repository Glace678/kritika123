#!/usr/bin/env python3
# 【模块职责】验证 L194 双模契约规范化解析器、expat 精确坐标、只读基线锁与双向 DBList 校验回归用例。
# 【上游入口与下游输出】通过 unittest 调用真实目录与 TemporaryDirectory 注入样本，断言零误报与 100% 负向阻断。
# 【线程模型与不变量】所有变异用例均在隔离临时目录内执行，严禁修改真实 XML、turbo_manifest.json 或 overlay.sha256。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增审计规则或基线项时须同步补充正向与负向注入用例并复核坐标输出。
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import l194_contract_parser as parser_mod  # noqa: E402
import l194_skill_action_crossref as auditor  # noqa: E402

REAL_CLIENT_DIR = auditor.DEFAULT_CLIENT_DIR
REAL_SERVER_DBLIST = auditor.DEFAULT_SERVER_DBLIST
CLIENT_XML_FILES = (
    auditor.ACTION_CMD_REL,
    auditor.OVERRIDE_CMD_REL,
    auditor.DBLIST_REL,
)


def _copy_client_xmls(dst: Path) -> None:
    for rel in CLIENT_XML_FILES:
        src = REAL_CLIENT_DIR / rel
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)


class TestL194SkillActionCrossRef(unittest.TestCase):
    def test_real_repo_baseline_lock_passes_zero_false_positives(self) -> None:
        report = auditor.run_audit(REAL_CLIENT_DIR, strict=False)
        self.assertTrue(report["passed"])
        self.assertEqual(report["mode"], "baseline-lock")
        summary = report["summary"]
        self.assertEqual(summary["action_command_count"], 216)
        self.assertEqual(summary["override_command_count"], 2)
        self.assertEqual(summary["dblist_entry_count"], 299)
        self.assertEqual(summary["player_class_mappings_count"], 32)
        self.assertEqual(summary["baseline_known_count"], 7)
        self.assertEqual(summary["blocking_count"], 0)

        missing_types = report["metadata"]["missing_type_resource_counts"]
        self.assertEqual(missing_types[auditor.ACTION_CMD_REL], 216)
        self.assertEqual(missing_types[auditor.OVERRIDE_CMD_REL], 2)

        mappings = report["metadata"]["player_class_mappings"]
        self.assertEqual(mappings["/Database/Action/Player/GalaxyLord.xml"], "GALAXYLORD")
        self.assertEqual(mappings["/Database/Action/Player/DoomBlade.xml"], "DOOMBLADE")

    def test_real_repo_strict_reports_exact_7_with_coordinates(self) -> None:
        report = auditor.run_audit(REAL_CLIENT_DIR, strict=True)
        self.assertFalse(report["passed"])
        self.assertEqual(report["mode"], "strict")
        self.assertEqual(report["summary"]["baseline_known_count"], 0)
        self.assertEqual(report["summary"]["blocking_count"], 7)

        coords = {
            (f["file"], f["item_index"], f["action_name"], f["category"])
            for f in report["blocking_findings"]
        }
        expected = {
            (auditor.ACTION_CMD_REL, 23, "GalaxyLord", "trailing_whitespace"),
            (auditor.ACTION_CMD_REL, 24, "BlackLord", "trailing_whitespace"),
            (auditor.ACTION_CMD_REL, 25, "Fighter", "trailing_whitespace"),
            (auditor.ACTION_CMD_REL, 163, "Projectile_RgRd05_Ruchia", "trailing_whitespace"),
            (auditor.OVERRIDE_CMD_REL, 2, "Projectile_RgRd05_Ruchia", "trailing_whitespace"),
            (auditor.DBLIST_REL, 72, "BattleExpTablePath", "dblist_duplicate_tag"),
            (auditor.DBLIST_REL, 237, "PreventLeaveInfoPath", "dblist_duplicate_tag"),
        }
        self.assertEqual(coords, expected)
        for item in report["blocking_findings"]:
            self.assertEqual(item["line"], 1)
            self.assertGreater(item["column"], 0)

    def test_cli_exit_codes_and_json_output(self) -> None:
        script = TOOLS_DIR / "l194_skill_action_crossref.py"
        res_default = subprocess.run(
            [sys.executable, str(script), "--baseline-lock"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_default.returncode, 0, res_default.stdout + res_default.stderr)
        self.assertIn("player_class_mappings=32", res_default.stdout)
        self.assertIn("baseline_known=7/7", res_default.stdout)

        res_strict = subprocess.run(
            [sys.executable, str(script), "--strict", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_strict.returncode, 1, res_strict.stdout + res_strict.stderr)
        payload = json.loads(res_strict.stdout)
        self.assertFalse(payload["passed"])
        self.assertEqual(payload["summary"]["blocking_count"], 7)

    def test_negative_new_trailing_whitespace_blocks_with_exact_location(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_client_xmls(dst)
            target = dst / auditor.ACTION_CMD_REL
            txt = target.read_text(encoding="utf-8")
            injected = txt.replace(
                "</ActionList>",
                '<item value="/Database/Action/Player/NewHero.xml|NEWHERO "/>' + "</ActionList>",
                1,
            )
            target.write_text(injected, encoding="utf-8")

            report = auditor.run_audit(dst, strict=False)
            self.assertFalse(report["passed"])
            self.assertEqual(report["summary"]["blocking_count"], 1)
            hit = report["blocking_findings"][0]
            self.assertEqual(hit["file"], auditor.ACTION_CMD_REL)
            self.assertEqual(hit["category"], "trailing_whitespace")
            self.assertEqual(hit["line"], 1)
            self.assertEqual(hit["item_index"], 217)
            self.assertEqual(hit["action_name"], "NewHero")
            self.assertGreater(hit["column"], 0)

    def test_negative_path_traversal_and_duplicate_and_bad_pipe_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_client_xmls(dst)
            target = dst / auditor.ACTION_CMD_REL
            txt = target.read_text(encoding="utf-8")
            injected = txt.replace(
                "</ActionList>",
                '<item value="/Database/Action/../Skill/Escape.xml"/>'
                '<item value="/Database/Action/Player/Warrior.xml|WARRIOR"/>'
                '<item value="/Database/Action/Player/BadPipe.xml|A|B"/>'
                "</ActionList>",
                1,
            )
            target.write_text(injected, encoding="utf-8")

            report = auditor.run_audit(dst, strict=False)
            self.assertFalse(report["passed"])
            by_cat = {f["category"]: f for f in report["blocking_findings"]}
            self.assertIn("path_traversal", by_cat)
            self.assertEqual(by_cat["path_traversal"]["item_index"], 217)
            self.assertEqual(by_cat["path_traversal"]["action_name"], "Escape")
            self.assertIn("duplicate_action_path", by_cat)
            self.assertEqual(by_cat["duplicate_action_path"]["item_index"], 218)
            self.assertEqual(by_cat["duplicate_action_path"]["action_name"], "Warrior")
            self.assertIn("invalid_pipe_syntax", by_cat)
            self.assertEqual(by_cat["invalid_pipe_syntax"]["item_index"], 219)
            self.assertEqual(by_cat["invalid_pipe_syntax"]["action_name"], "BadPipe")

    def test_negative_dangling_override_never_exempted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_client_xmls(dst)
            ovr = dst / auditor.OVERRIDE_CMD_REL
            txt = ovr.read_text(encoding="utf-8")
            ovr.write_text(
                txt.replace(
                    "</ActionList>",
                    '<item value="/Database/Action/Player/GhostClass.xml|GHOST"/>' + "</ActionList>",
                    1,
                ),
                encoding="utf-8",
            )
            report = auditor.run_audit(dst, strict=False)
            self.assertFalse(report["passed"])
            hits = [f for f in report["blocking_findings"] if f["category"] == "dangling_override"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["item_index"], 3)
            self.assertEqual(hits[0]["action_name"], "GhostClass")

    def test_negative_dblist_missing_and_duplicate_required_keys_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)
            _copy_client_xmls(dst)
            db = dst / auditor.DBLIST_REL
            txt = db.read_text(encoding="utf-8")
            txt = txt.replace('<SkillListFilePath value="/Database/SkillList.xml"/>', "", 1)
            txt = txt.replace(
                "</DatabaseList>",
                '<ClassListFilePath value="/Database/ClassList.xml"/></DatabaseList>',
                1,
            )
            db.write_text(txt, encoding="utf-8")

            report = auditor.run_audit(dst, strict=False)
            self.assertFalse(report["passed"])
            cats = {f["category"] for f in report["blocking_findings"]}
            self.assertIn("dblist_missing_required_key", cats)
            self.assertIn("dblist_duplicate_required_key", cats)

    def test_negative_server_action_list_strict_contract_multiline_coords(self) -> None:
        server_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<allm version="(0,0)">\n'
            '  <ActionList type="array">\n'
            '    <item type="resource" value="/Database/Action/Player/Warrior.xml"/>\n'
            '    <item value="/Database/Action/Player/NoType.xml"/>\n'
            '    <item type="resource" value="/Database/Action/Player/PipeHero.xml|PIPE"/>\n'
            '    <item type="resource" value="/Database/Action/../Evil.xml"/>\n'
            '    <item type="resource" value="/Database/Action/Npc/Warrior.xml"/>\n'
            '  </ActionList>\n'
            '</allm>\n'
        ).encode("utf-8")

        _, findings = parser_mod.audit_server_action_list("server/ActionList.xml", server_xml)
        by_cat = {f.category: f for f in findings}
        self.assertIn("server_missing_resource_type", by_cat)
        self.assertEqual(by_cat["server_missing_resource_type"].line, 5)
        self.assertEqual(by_cat["server_missing_resource_type"].item_index, 2)
        self.assertEqual(by_cat["server_missing_resource_type"].action_name, "NoType")

        self.assertIn("server_forbidden_pipe", by_cat)
        self.assertEqual(by_cat["server_forbidden_pipe"].line, 6)
        self.assertEqual(by_cat["server_forbidden_pipe"].item_index, 3)
        self.assertEqual(by_cat["server_forbidden_pipe"].action_name, "PipeHero")

        self.assertIn("path_traversal", by_cat)
        self.assertEqual(by_cat["path_traversal"].line, 7)
        self.assertEqual(by_cat["path_traversal"].item_index, 4)
        self.assertEqual(by_cat["path_traversal"].action_name, "Evil")

        self.assertIn("duplicate_action_id", by_cat)
        self.assertEqual(by_cat["duplicate_action_id"].line, 8)
        self.assertEqual(by_cat["duplicate_action_id"].item_index, 5)
        self.assertEqual(by_cat["duplicate_action_id"].action_name, "Warrior")

    def test_negative_server_skill_list_contract_violations(self) -> None:
        skill_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<allm version="(0,0)">\n'
            '  <SkillList type="array">\n'
            '    <item type="resource" value="/Database/Skill/WarriorSkill.xml"/>\n'
            '    <item value="/Database/Skill/MissingTypeSkill.xml"/>\n'
            '    <item type="resource" value="/Database/Skill/PipeSkill.xml|WARRIOR"/>\n'
            '    <item type="resource" value="/Database/Skill/../BadSkill.xml"/>\n'
            '    <item type="resource" value="/Database/Skill/WarriorSkill.xml"/>\n'
            '  </SkillList>\n'
            '</allm>\n'
        ).encode("utf-8")

        _, findings = parser_mod.audit_server_skill_list("server/SkillList.xml", skill_xml)
        by_cat = {f.category: f for f in findings}
        self.assertEqual(by_cat["server_missing_resource_type"].line, 5)
        self.assertEqual(by_cat["server_missing_resource_type"].action_name, "MissingTypeSkill")
        self.assertEqual(by_cat["server_forbidden_pipe"].line, 6)
        self.assertEqual(by_cat["server_forbidden_pipe"].action_name, "PipeSkill")
        self.assertEqual(by_cat["path_traversal"].line, 7)
        self.assertEqual(by_cat["path_traversal"].action_name, "BadSkill")
        self.assertEqual(by_cat["duplicate_skill_entry"].line, 8)
        self.assertEqual(by_cat["duplicate_skill_entry"].action_name, "WarriorSkill")

    def test_dblist_server_diff_metadata(self) -> None:
        if REAL_SERVER_DBLIST.is_file():
            report = auditor.run_audit(REAL_CLIENT_DIR, strict=False, server_dblist=REAL_SERVER_DBLIST)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                srv = Path(tmp) / "DBList.xml"
                srv.write_text(
                    '<?xml version="1.0" encoding="utf-8"?><allm><DatabaseList>'
                    '<ActionListFilePath type="resource" value="/Database/ActionList.xml"/>'
                    '<ActionCommandListFilePath type="resource" value="/Database/ActionList.xml"/>'
                    '<OverrideCommandListFilePath type="resource" value="/Database/ActionList.xml"/>'
                    '<SkillListFilePath type="resource" value="/Database/SkillList.xml"/>'
                    '<ClassListFilePath type="resource" value="/Database/ClassList.xml"/>'
                    '</DatabaseList></allm>',
                    encoding="utf-8",
                )
                report = auditor.run_audit(REAL_CLIENT_DIR, strict=False, server_dblist=srv)

        self.assertTrue(report["passed"])
        diff_info = report["metadata"]["dblist_crossref"]["server_diff"]
        self.assertEqual(diff_info["status"], "compared")
        by_key = {d["key"]: d for d in diff_info["diffs"]}
        self.assertTrue(by_key["ActionCommandListFilePath"]["value_redirected"])
        self.assertTrue(by_key["OverrideCommandListFilePath"]["value_redirected"])
        self.assertTrue(by_key["ActionListFilePath"]["type_mismatch"])


if __name__ == "__main__":
    unittest.main()
