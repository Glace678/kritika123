#!/usr/bin/env python3
# 【模块职责】验证跨仓技能动作审计引擎的真实仓库零误报与 10 类故障注入 100% 精确检出。
# 【上游入口与下游输出】调用 skill_action_crossref 纯函数与 CLI，输出 unittest 断言与退出码验证。
# 【线程模型与不变量】所有故障夹具均在临时目录隔离构造，严禁修改任何仓库存量文件。
# 【安全修改指南】新增审计规则须同步补充正向零误报与负向故障注入用例并跑通 unittest。
"""L194 cross-repo skill & action reference auditor test suite (10 fault classes)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

AUDITOR_DIR = Path(__file__).resolve().parent
REPO_ROOT = AUDITOR_DIR.parent.parent
if str(AUDITOR_DIR) not in sys.path:
    sys.path.insert(0, str(AUDITOR_DIR))

import skill_action_crossref as crossref


def _write_file(root: Path, rel: str, content: str) -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _make_clean_client(root: Path) -> None:
    db = "kritika_test/fast_overlay_turbo/Database"
    _write_file(
        root, f"{db}/DBList.xml",
        '<allm version="(0,0)"><DatabaseList type="Apple::Sdb">'
        '<ActionCommandListFilePath value="/Database/ActionCommandList_Turbo.xml"/>'
        '<OverrideCommandListFilePath value="/Database/OverrideCommandList_Turbo.xml"/>'
        '</DatabaseList></allm>',
    )
    _write_file(
        root, f"{db}/ActionCommandList_Turbo.xml",
        '<allm version="(0,0)"><ActionList type="array">'
        '<item value="/Database/Action/Player/Warrior.xml|WARRIOR"/>'
        '<item value="/Database/Action/Player/Thief.xml|THIEF"/>'
        '</ActionList></allm>',
    )
    _write_file(
        root, f"{db}/OverrideCommandList_Turbo.xml",
        '<allm version="(0,0)"><ActionList type="array">'
        '<item value="/Database/Action/Player/Warrior.xml|WARRIOR"/>'
        '</ActionList></allm>',
    )
    _write_file(
        root, "config/combat-feel-rules.json",
        json.dumps({
            "version": 1, "preset": "solo-readable",
            "cancel": [{"file": "Thief.xml", "action": "WolfDownAttack_End", "command": "Dash", "nextAction": "FastRun", "oldSeconds": "0.7", "newSeconds": "0.67"}],
            "freeze": {"maxRetriggerCooldownSeconds": "0.06", "durationCaps": [["0.045", "0.025"], ["0.09", "0.044"]], "minimumPlaySpeed": "0.05"},
        }, indent=2),
    )
    _write_file(
        root, "config/p6-combat-feel-rules.json",
        json.dumps({"version": 1, "tailGuardSeconds": "0.080", "earliestFraction": "0.65", "cancelAdvanceByTierSeconds": {"Light": "0.035"}}, indent=2),
    )
    _write_file(
        root, "config/p9-combat-impact-matrix.json",
        json.dumps({
            "version": 9, "decay": 3.1, "lateralRatio": 0.36, "minimumGapMs": 155,
            "layers": {
                "light": {"hitStopMs": 18, "shakeMs": 52, "flashMs": 40},
                "heavy": {"hitStopMs": 33, "shakeMs": 84, "flashMs": 52},
                "break": {"hitStopMs": 45, "shakeMs": 110, "flashMs": 62},
                "ex": {"hitStopMs": 60, "shakeMs": 140, "flashMs": 74},
            },
        }, indent=2),
    )


def _run_cli(args: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = crossref.main(args)
    return code, buf.getvalue()


class SkillActionCrossrefTests(unittest.TestCase):
    def test_item_hash_matches_java_contract(self) -> None:
        with self.assertRaises(ValueError):
            crossref.item_hash_32("")
        self.assertEqual(crossref.item_hash_32("A"), 65)
        self.assertEqual(crossref.item_hash_32("Warrior\x00Ignored"), crossref.item_hash_32("Warrior"))
        wrapped = crossref.item_hash_32("WarriorSlashHeavyComboEx01")
        self.assertTrue(-0x80000000 <= wrapped <= 0x7FFFFFFF)
        expected = 0
        for ch in "WarriorSlashHeavyComboEx01":
            expected = (expected * 65599 + ord(ch)) & 0xFFFFFFFF
        if expected >= 0x80000000:
            expected -= 0x100000000
        self.assertEqual(wrapped, expected)

    def test_real_repo_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "audit.json"
            exit_code, stdout = _run_cli(["--client-root", str(REPO_ROOT), "--json-out", str(out_json)])
            self.assertEqual(exit_code, 0, stdout)
            report = json.loads(out_json.read_text("utf-8"))
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["summary"]["client_action_resources"], 216)
            self.assertEqual(report["summary"]["client_override_resources"], 2)
            self.assertEqual(report["summary"]["blocking_count"], 0)
            self.assertEqual(report["orphan_client_actions"], [])
            self.assertEqual(report["orphan_server_actions"], [])
            self.assertEqual(report["parameter_drift"], [])

    def test_fault_01_duplicate_action_id_single_line_xml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/ActionCommandList_Turbo.xml",
                '<allm version="(0,0)"><ActionList type="array">'
                '<item value="/Database/Action/Player/Warrior.xml|WARRIOR"/>'
                '<item value="/Database/Action/Player/Thief.xml|THIEF"/>'
                '<item value="/Database/Action/Player/Warrior.xml|WARRIOR"/>'
                '</ActionList></allm>',
            )
            report = crossref.run_audit(root)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["orphan_client_actions"] if d["code"] == "DUPLICATE_ACTION_ID"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 1)
            self.assertEqual(hits[0]["item_index"], 2)
            self.assertEqual(hits[0]["action_name"], "/Database/Action/Player/Warrior.xml")
            self.assertTrue(hits[0]["file"].endswith("ActionCommandList_Turbo.xml"))

    def test_fault_02_cyclic_override_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/Action/Player/Warrior.xml",
                "<Actions>\n"
                '  <ActionInfo Id="SlashA" OverrideActionId="SlashB" PlayTime="0.4"/>\n'
                '  <ActionInfo Id="SlashB" OverrideActionId="SlashA" PlayTime="0.4"/>\n'
                "</Actions>\n",
            )
            report = crossref.run_audit(root)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["orphan_client_actions"] if d["code"] == "CYCLIC_OVERRIDE_CHAIN"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 2)
            self.assertEqual(hits[0]["action_name"], "SlashA")
            self.assertTrue(hits[0]["file"].endswith("Action/Player/Warrior.xml"))

    def test_fault_03_missing_parent_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/Action/Player/Warrior.xml",
                "<Actions>\n"
                '  <ActionInfo Id="SlashBase" PlayTime="0.5"/>\n'
                '  <ActionInfo Id="SlashChild" ParentActionId="MissingRoot" PlayTime="0.3"/>\n'
                "</Actions>\n",
            )
            report = crossref.run_audit(root)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["orphan_client_actions"] if d["code"] == "MISSING_PARENT_ACTION"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 3)
            self.assertEqual(hits[0]["action_name"], "SlashChild")

    def test_fault_04_dangling_override_and_cancel_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/OverrideCommandList_Turbo.xml",
                '<allm version="(0,0)"><ActionList type="array">'
                '<item value="/Database/Action/Player/GhostClass.xml|GHOSTCLASS"/>'
                '</ActionList></allm>',
            )
            report = crossref.run_audit(root)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["orphan_client_actions"] if d["code"] == "DANGLING_ACTION_REF"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 1)
            self.assertEqual(hits[0]["item_index"], 0)
            self.assertEqual(hits[0]["action_name"], "/Database/Action/Player/GhostClass.xml")

    def test_fault_05_illegal_hitstop_and_timing_params(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "config/p9-combat-impact-matrix.json",
                json.dumps({
                    "version": 9, "decay": 3.1, "lateralRatio": 0.36, "minimumGapMs": 155,
                    "layers": {
                        "light": {"hitStopMs": -10, "shakeMs": 52, "flashMs": 40},
                        "heavy": {"hitStopMs": 33, "shakeMs": 84, "flashMs": 52},
                        "break": {"hitStopMs": 45, "shakeMs": 110, "flashMs": 62},
                        "ex": {"hitStopMs": 250, "shakeMs": 140, "flashMs": 74},
                    },
                }, indent=2),
            )
            report = crossref.run_audit(root)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["parameter_drift"] if d["code"] == "ILLEGAL_TIMING_PARAM"]
            self.assertGreaterEqual(len(hits), 2)
            self.assertEqual(hits[0]["file"], "config/p9-combat-impact-matrix.json")
            self.assertGreater(hits[0]["line"], 1)
            self.assertEqual(hits[0]["action_name"], "layers.light.hitStopMs")

    def test_fault_06_orphan_client_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            catalog = _write_file(
                root, "server_catalog.json",
                json.dumps({"actions": [{"resource": "/Database/Action/Player/Warrior.xml", "family": "WARRIOR"}]}, indent=2),
            )
            exit_code, _ = _run_cli(["--client-root", str(root), "--server-catalog", str(catalog)])
            self.assertEqual(exit_code, 2)
            report = crossref.run_audit(root, server_catalog=catalog)
            hits = [d for d in report["orphan_client_actions"] if d["code"] == "ORPHAN_CLIENT_ACTION"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 1)
            self.assertEqual(hits[0]["item_index"], 1)
            self.assertEqual(hits[0]["action_name"], "/Database/Action/Player/Thief.xml")

    def test_fault_07_orphan_server_action_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            catalog = _write_file(
                root, "server_catalog.csv",
                "kind,resource,family\n"
                "action,/Database/Action/Player/Warrior.xml,WARRIOR\n"
                "action,/Database/Action/Player/Thief.xml,THIEF\n"
                "action,/Database/Action/Player/BossHidden.xml,BOSS\n",
            )
            report = crossref.run_audit(root, server_root=catalog)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["orphan_server_actions"] if d["code"] == "ORPHAN_SERVER_ACTION"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 4)
            self.assertEqual(hits[0]["action_name"], "/Database/Action/Player/BossHidden.xml")

    def test_fault_08_cross_repo_parameter_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/Action/Player/Warrior.xml",
                "<Actions>\n"
                '  <ActionInfo Id="DoubleSlash" PlayTime="0.50" NextActionId="SelfDestroy"/>\n'
                '  <ActionInfo Id="SelfDestroy" ActionType="PASSIVE" PlayTime="0.10"/>\n'
                "</Actions>\n",
            )
            catalog = _write_file(
                root, "server_catalog.json",
                json.dumps({
                    "actions": [
                        {"resource": "/Database/Action/Player/Warrior.xml", "owner": "Warrior", "action_id": "DoubleSlash", "play_time": "0.75", "next_action": "SelfDestroy"},
                        {"resource": "/Database/Action/Player/Thief.xml", "owner": "Warrior", "action_id": "SelfDestroy", "play_time": "0.10", "next_action": ""},
                    ],
                }, indent=2),
            )
            report = crossref.run_audit(root, server_catalog=catalog)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["parameter_drift"] if d["code"] == "PARAMETER_DRIFT"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 2)
            self.assertEqual(hits[0]["action_name"], "DoubleSlash")

    def test_fault_09_item_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            catalog = _write_file(
                root, "server_catalog.json",
                json.dumps({
                    "actions": [
                        {"resource": "/Database/Action/Player/Warrior.xml", "owner": "Warrior", "action_id": "Slash", "hash": 123456789},
                        {"resource": "/Database/Action/Player/Thief.xml", "owner": "Thief", "action_id": "Dash", "hash": crossref.item_hash_32("ThiefDash")},
                    ],
                }, indent=2),
            )
            report = crossref.run_audit(root, server_catalog=catalog)
            self.assertEqual(report["exit_code"], 2)
            hits = [d for d in report["parameter_drift"] if d["code"] == "ITEM_HASH_MISMATCH"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["action_name"], "Slash")
            self.assertGreater(hits[0]["line"], 1)

    def test_fault_10_server_skill_bounds_and_ambiguity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client_dir = root / "client"
            server_dir = root / "server"
            _make_clean_client(client_dir)
            _write_file(
                server_dir, "Common/Database/SkillList.xml",
                '<allm><SkillList type="array">'
                '<item type="resource" value="/Database/Skill/Warrior.xml"/>'
                '</SkillList></allm>',
            )
            _write_file(
                server_dir, "Common/Database/Skill/Warrior.xml",
                "<allm><Skills>\n"
                '  <item><Id value="OverHitSkill"/><SkillType value="ACTIVE"/><OwnerClassType value="WARRIOR"/>'
                '<SkillDetailInfo><AttackNum value="300"/><MaxLevel value="10"/><AttackPowerRate value="120"/>'
                '<AttackPowerRatePerLevel value="10"/><ConsumeMp value="50"/><Cooldown value="4.0"/></SkillDetailInfo></item>\n'
                '  <item><Id value="DupSkill"/><SkillType value="ACTIVE"/><OwnerClassType value="WARRIOR"/>'
                '<SkillDetailInfo><AttackNum value="2"/><MaxLevel value="10"/><AttackPowerRate value="100"/>'
                '<AttackPowerRatePerLevel value="10"/><ConsumeMp value="30"/><Cooldown value="3.0"/></SkillDetailInfo></item>\n'
                '  <item><Id value="DupSkill"/><SkillType value="ACTIVE"/><OwnerClassType value="WARRIOR"/>'
                '<SkillDetailInfo><AttackNum value="3"/><MaxLevel value="10"/><AttackPowerRate value="150"/>'
                '<AttackPowerRatePerLevel value="10"/><ConsumeMp value="30"/><Cooldown value="3.0"/></SkillDetailInfo></item>\n'
                "</Skills></allm>\n",
            )
            report = crossref.run_audit(client_dir, server_root=server_dir)
            self.assertEqual(report["exit_code"], 2)
            codes = {d["code"] for d in report["parameter_drift"]}
            self.assertIn("SERVER_SKILL_BOUNDS_DRIFT", codes)
            self.assertIn("AMBIGUOUS_SERVER_SKILL", codes)
            bounds_hit = [d for d in report["parameter_drift"] if d["code"] == "SERVER_SKILL_BOUNDS_DRIFT"][0]
            self.assertEqual(bounds_hit["line"], 2)
            self.assertEqual(bounds_hit["action_name"], "OverHitSkill")

    def test_sqlite_readonly_action_info_and_clean_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_clean_client(root)
            _write_file(
                root, "kritika_test/fast_overlay_turbo/Database/Action/Player/Warrior.xml",
                "<Actions>\n"
                '  <ActionInfo Id="SelfDestroy" ActionType="PASSIVE" PlayTime="0.5"/>\n'
                "</Actions>\n",
            )
            db_path = root / "static.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE ActionInfo (row_id INTEGER, Id TEXT, src_file TEXT, ActionType TEXT, SpeedDependency TEXT, PlayTime TEXT, NextActionId TEXT)")
            conn.execute("CREATE TABLE ActionList (Hash INTEGER, ClassId TEXT)")
            conn.execute("INSERT INTO ActionInfo VALUES (1, 'SelfDestroy', 'Action/Player/Warrior.xml', 'PASSIVE', 'NONE', '0.5', '')")
            conn.execute("INSERT INTO ActionList VALUES (?, 'Warrior')", (crossref.item_hash_32("WarriorSelfDestroy"),))
            conn.commit()
            conn.close()

            clean_report = crossref.run_audit(root, server_sqlite=db_path)
            self.assertEqual(clean_report["exit_code"], 0)
            self.assertEqual(clean_report["summary"]["blocking_count"], 0)


if __name__ == "__main__":
    unittest.main()
