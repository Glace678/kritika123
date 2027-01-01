#!/usr/bin/env python3
# 【模块职责】验证 L194 统一跨仓技能与动作一致性审计器，覆盖 10 类故障注入、基线锁与真实主干回归。
# 【上游入口与下游输出】通过 unittest 驱动 skill_action_crossref，校验退出码、三张差分清表与行列坐标。
# 【线程模型与不变量】全部故障用例运行于隔离临时目录，只读校验真实仓库，严禁修改任何存量业务资产。
# 【安全修改指南】新增审计规则时须同步补充故障注入用例与真实主干零误报回归，并保持全文件 <= 450 行。
from __future__ import annotations
import json, sqlite3, sys, tempfile, unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
import skill_action_crossref as audit  # noqa: E402

DB_REL = audit.DB_REL
CLEAN_FEEL = {
    "freeze": {"maxRetriggerCooldownSeconds": 0.05, "minimumPlaySpeed": 0.08, "durationCaps": [[0.08, 0.05]]},
    "cancel": [{"file": "Warrior.xml", "action": "Slash", "oldSeconds": 0.40, "newSeconds": 0.30}],
}
CLEAN_P6 = {"tailGuardSeconds": 0.12, "earliestFraction": 0.70, "cancelAdvanceByTierSeconds": {"light": 0.03}}
CLEAN_P9 = {"minimumGapMs": 120, "layers": {"light": {"hitStopMs": 30, "shakeMs": 80, "flashMs": 40}}}


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)
    return path


def _mk_client(root: Path, actions: list[str] | None = None, overrides: list[str] | None = None,
               dblist_extra: str = "", omit_db: tuple[str, ...] = (),
               feel: dict | None = None, p6: dict | None = None, p9: dict | None = None) -> Path:
    db = root / DB_REL
    acts = actions if actions is not None else ["/Database/Action/Player/Warrior.xml|WARRIOR"]
    ovrs = overrides if overrides is not None else ["/Database/Action/Player/Warrior.xml"]
    db_keys = [("ActionListFilePath", "/Database/ActionList.xml"),
               ("ActionCommandListFilePath", "/Database/ActionCommandList_Turbo.xml"),
               ("OverrideCommandListFilePath", "/Database/OverrideCommandList_Turbo.xml"),
               ("SkillListFilePath", "/Database/SkillList.xml"),
               ("ClassListFilePath", "/Database/ClassList.xml")]
    db_xml = "\n".join(f'  <{k} value="{v}" />' for k, v in db_keys if k not in omit_db)
    _write(db / "DBList.xml", f"<Root>\n<DatabaseList>\n{db_xml}\n{dblist_extra}</DatabaseList>\n</Root>\n")
    act_xml = "\n".join(f'  <item type="resource" value="{v}" />' for v in acts)
    _write(db / "ActionCommandList_Turbo.xml", f"<Root>\n<ActionList>\n{act_xml}\n</ActionList>\n</Root>\n")
    ovr_xml = "\n".join(f'  <item type="resource" value="{v}" />' for v in ovrs)
    _write(db / "OverrideCommandList_Turbo.xml", f"<Root>\n<ActionList>\n{ovr_xml}\n</ActionList>\n</Root>\n")
    _write(root / "config/combat-feel-rules.json", json.dumps(feel if feel is not None else CLEAN_FEEL, indent=2))
    _write(root / "config/p6-combat-feel-rules.json", json.dumps(p6 if p6 is not None else CLEAN_P6, indent=2))
    _write(root / "config/p9-combat-impact-matrix.json", json.dumps(p9 if p9 is not None else CLEAN_P9, indent=2))
    return root


def _all_blk(rep: dict) -> list[dict]:
    return [*rep["orphan_client_actions"], *rep["orphan_server_actions"], *rep["parameter_drift"]]


def _hit(tc: unittest.TestCase, rep: dict, code: str, file_sub: str = "", act_sub: str = "") -> dict:
    tc.assertEqual(rep["exit_code"], 2, f"Expected exit_code=2, got {rep['exit_code']}")
    hits = [d for d in _all_blk(rep) if d["code"] == code
            and (not file_sub or file_sub in d["file"])
            and (not act_sub or act_sub in d["action_name"])]
    tc.assertTrue(hits, f"Missing {code} (file~{file_sub!r}, act~{act_sub!r}) in {_all_blk(rep)}")
    d = hits[0]
    tc.assertGreaterEqual(d["line"], 1)
    tc.assertTrue(d["file"])
    tc.assertTrue(d["action_name"])
    tc.assertIn(d["family"], rep["grouped_by_family"])
    return d


class TestL194SkillActionCrossref(unittest.TestCase):
    def test_item_hash_32_java_contract(self) -> None:
        h1 = audit.item_hash_32("WarriorSlash")
        self.assertEqual(h1, audit.item_hash_32("WarriorSlash\x00ignored_tail"))
        self.assertGreaterEqual(h1, -(2**31))
        self.assertLess(h1, 2**31)
        h_neg = audit.item_hash_32("WARRIOR_CRITICAL_STRIKE_LONG_KEY_WRAP_32")
        self.assertTrue(-(2**31) <= h_neg < 2**31)
        with self.assertRaises(ValueError):
            audit.item_hash_32("")

    def test_real_repo_baseline_lock_and_json_out(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "report.json"
            rc = audit.main(["--client-root", str(REPO_ROOT), "--json-out", str(out)])
            self.assertEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
        s = rep["summary"]
        self.assertEqual(rep["status"], "PASS")
        self.assertEqual(rep["mode"], "baseline-lock")
        self.assertEqual(s["client_action_resources"], 216)
        self.assertEqual(s["client_override_resources"], 2)
        self.assertEqual(s["dblist_entries"], 299)
        self.assertEqual(s["player_class_mappings"], 32)
        self.assertEqual(s["baseline_known_count"], 7)
        self.assertEqual(s["blocking_count"], 0)
        self.assertIn(audit.ACT_REL, rep["metadata"]["missing_type_resource_counts"])

    def test_real_repo_strict_mode_exact_7_baseline_items(self) -> None:
        rep = audit.run_audit(REPO_ROOT, strict=True)
        self.assertEqual(rep["exit_code"], 2)
        self.assertEqual(rep["summary"]["blocking_count"], 7)
        self.assertEqual(rep["summary"]["baseline_known_count"], 0)
        got = {(d["file"], d["code"], d["item_index"], d["action_name"]) for d in _all_blk(rep)}
        expected = {
            (audit.ACT_REL, audit.TW, 23, "GalaxyLord"),
            (audit.ACT_REL, audit.TW, 24, "BlackLord"),
            (audit.ACT_REL, audit.TW, 25, "Fighter"),
            (audit.ACT_REL, audit.TW, 163, "Projectile_RgRd05_Ruchia"),
            (audit.OVR_REL, audit.TW, 2, "Projectile_RgRd05_Ruchia"),
            (audit.DBL_REL, audit.DT, 72, "BattleExpTablePath"),
            (audit.DBL_REL, audit.DT, 237, "PreventLeaveInfoPath"),
        }
        self.assertEqual(got, expected)

    def test_real_repo_server_root_reconciliation(self) -> None:
        srv = Path("/app/kritika_zero")
        if not srv.is_dir():
            self.skipTest("kritika_zero checkout not present")
        rep = audit.run_audit(REPO_ROOT, server_root=srv)
        self.assertEqual(rep["exit_code"], 0)
        self.assertEqual(rep["summary"]["baseline_known_count"], 7)

    def test_fault_01_dangling_action_override_and_cancel_ref(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            feel = {**CLEAN_FEEL, "cancel": [{"file": "Ghost.xml", "action": "BadCancel",
                                              "oldSeconds": 0.4, "newSeconds": 0.2}]}
            _mk_client(root, overrides=["/Database/Action/Player/GhostOverride.xml"], feel=feel)
            _write(root / DB_REL / "Action/Player/Warrior.xml",
                   '<Actions>\n  <Action Id="Slash" PlayTime="0.5" NextActionId="MissingNext" />\n</Actions>\n')
            rep = audit.run_audit(root)
            d_ovr = _hit(self, rep, "DANGLING_ACTION_REF", "OverrideCommandList_Turbo.xml", "GhostOverride")
            self.assertEqual(d_ovr["line"], 3)
            self.assertEqual(d_ovr["item_index"], 1)
            _hit(self, rep, "DANGLING_ACTION_REF", "combat-feel-rules.json", "BadCancel")
            _hit(self, rep, "DANGLING_ACTION_REF", "Warrior.xml", "Slash")

    def test_fault_02_cyclic_override_and_next_action_chain(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            _write(root / DB_REL / "Action/Player/Warrior.xml", (
                '<Actions>\n'
                '  <Action Id="SlashA" PlayTime="0.5" OverrideActionId="SlashB" />\n'
                '  <Action Id="SlashB" PlayTime="0.5" OverrideActionId="SlashA" />\n'
                '  <Action Id="Spin" PlayTime="0.4" NextActionId="Spin" />\n'
                '</Actions>\n'))
            rep = audit.run_audit(root)
            _hit(self, rep, "CYCLIC_OVERRIDE_CHAIN", "Warrior.xml", "Slash")
            _hit(self, rep, "CYCLIC_OVERRIDE_CHAIN", "Warrior.xml", "Spin")

    def test_fault_03_duplicate_action_dblist_keys_and_whitespace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            acts = ["/Database/Action/Player/Warrior.xml|WARRIOR",
                    "/Database/Action/Player/Warrior.xml|WARRIOR",
                    "/Database/Action/Player/Rogue.xml|ROGUE "]
            dup_db = '  <ActionListFilePath value="/Database/ActionList.xml" />\n'
            _mk_client(root, actions=acts, dblist_extra=dup_db, omit_db=("ClassListFilePath",))
            _write(root / DB_REL / "Action/Player/Warrior.xml", (
                '<Actions>\n  <Action Id="Slash" PlayTime="0.4" />\n'
                '  <Action Id="Slash" PlayTime="0.5" />\n</Actions>\n'))
            rep = audit.run_audit(root)
            _hit(self, rep, "DUPLICATE_ACTION_ID", "ActionCommandList_Turbo.xml", "Warrior")
            _hit(self, rep, "DUPLICATE_ACTION_ID", "Warrior.xml", "Slash")
            _hit(self, rep, "TRAILING_WHITESPACE", "ActionCommandList_Turbo.xml", "Rogue")
            _hit(self, rep, "DBLIST_DUPLICATE_REQUIRED_KEY", "DBList.xml", "ActionListFilePath")
            _hit(self, rep, "DBLIST_MISSING_REQUIRED_KEY", "DBList.xml", "ClassListFilePath")

    def test_fault_04_missing_parent_action(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            _write(root / DB_REL / "Action/Player/Warrior.xml",
                   '<Actions>\n  <Action Id="Combo2" ParentActionId="GhostParent" PlayTime="0.4" />\n</Actions>\n')
            rep = audit.run_audit(root)
            d = _hit(self, rep, "MISSING_PARENT_ACTION", "Warrior.xml", "Combo2")
            self.assertEqual(d["line"], 2)

    def test_fault_05_illegal_hitstop_and_timing_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            feel = {"freeze": {"maxRetriggerCooldownSeconds": "NaN", "minimumPlaySpeed": 0.01,
                               "durationCaps": [[0.04, 0.09]]},
                    "cancel": [{"file": "Warrior.xml", "action": "Slash", "oldSeconds": 0.2, "newSeconds": 0.5}]}
            p6 = {"tailGuardSeconds": -0.1, "earliestFraction": 0.99,
                  "cancelAdvanceByTierSeconds": {"light": "Infinity"}}
            p9 = {"minimumGapMs": 10, "layers": {"light": {"hitStopMs": 99, "shakeMs": 0, "flashMs": 900}}}
            _mk_client(root, feel=feel, p6=p6, p9=p9)
            _write(root / DB_REL / "Action/Player/Warrior.xml",
                   '<Actions>\n  <Action Id="BadTime" PlayTime="-0.5" />\n</Actions>\n')
            rep = audit.run_audit(root)
            _hit(self, rep, "ILLEGAL_TIMING_PARAM", "combat-feel-rules.json", "maxRetriggerCooldownSeconds")
            _hit(self, rep, "ILLEGAL_TIMING_PARAM", "combat-feel-rules.json", "cap[0]")
            _hit(self, rep, "ILLEGAL_TIMING_PARAM", "p6-combat-feel-rules.json", "tailGuardSeconds")
            _hit(self, rep, "ILLEGAL_TIMING_PARAM", "p9-combat-impact-matrix.json", "layers.light.hitStopMs")
            _hit(self, rep, "ILLEGAL_TIMING_PARAM", "Warrior.xml", "BadTime")

    def test_fault_06_orphan_client_action(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td), actions=["/Database/Action/Player/Warrior.xml|WARRIOR",
                                                 "/Database/Action/Player/ClientOnly.xml|CLIENTONLY"])
            _write(root / DB_REL / "Action/Player/Warrior.xml", (
                '<Actions>\n  <Action Id="Slash" PlayTime="0.4" />\n'
                '  <Action Id="ClientSecret" PlayTime="0.3" />\n</Actions>\n'))
            cat = _write(Path(td) / "server.json", json.dumps({
                "actions": [{"resource": "/Database/Action/Player/Warrior.xml", "owner": "Warrior",
                             "action_id": "Slash", "PlayTime": "0.4"}]}))
            rep = audit.run_audit(root, server_catalog=cat)
            _hit(self, rep, "ORPHAN_CLIENT_ACTION", "ActionCommandList_Turbo.xml", "ClientOnly")
            _hit(self, rep, "ORPHAN_CLIENT_ACTION", "Warrior.xml", "ClientSecret")

    def test_fault_07_orphan_server_action_json_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            _write(root / DB_REL / "Action/Player/Warrior.xml",
                   '<Actions>\n  <Action Id="Slash" PlayTime="0.4" />\n</Actions>\n')
            csv_cat = _write(Path(td) / "server.csv", (
                "kind,resource,owner,action_id,PlayTime\n"
                "action,/Database/Action/Player/Warrior.xml,Warrior,Slash,0.4\n"
                "action,/Database/Action/Player/ServerOnly.xml,Warrior,ServerGhost,0.5\n"))
            rep = audit.run_audit(root, server_catalog=csv_cat)
            _hit(self, rep, "ORPHAN_SERVER_ACTION", "server.csv", "ServerOnly")
            _hit(self, rep, "ORPHAN_SERVER_ACTION", "server.csv", "ServerGhost")

    def test_fault_08_skill_cast_class_slot_cooldown_and_pulse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            _write(root / "config/client-skills.json", json.dumps({"skills": [
                {"id": "SK_SLASH", "class_id": "MAGE", "slot": "Q", "cooldown": 5,
                 "global_cooldown_ms": 100, "hit_stop_ms": 95},
                {"id": "SK_SLASH", "class_id": "MAGE", "slot": "Q", "cooldown": 5},
            ]}))
            cat = _write(Path(td) / "server.json", json.dumps({"skills": [
                {"skill_id": "SK_SLASH", "owner_class": "WARRIOR", "usable_classes": ["WARRIOR"],
                 "Cooldown": 5, "AttackNum": 2, "pulse_ms": 120},
                {"skill_id": "SK_BAD_PULSE", "owner_class": "WARRIOR", "Cooldown": 3, "pulse_ms": 20},
            ]}))
            rep = audit.run_audit(root, server_catalog=cat)
            _hit(self, rep, "SKILL_CLASS_MISMATCH", "client-skills.json", "SK_SLASH")
            _hit(self, rep, "PARAMETER_DRIFT", "client-skills.json", "SK_SLASH")
            _hit(self, rep, "PARAMETER_DRIFT", "server.json", "SK_BAD_PULSE")
            _write(root / "config/client-skills.json", json.dumps({"skills": [
                {"id": "SK_A", "class_id": "WARRIOR", "slot": "Q", "cooldown": 5},
                {"id": "SK_B", "class_id": "WARRIOR", "slot": "Q", "cooldown": 5},
            ]}))
            cat2 = _write(Path(td) / "server2.json", json.dumps({"skills": [
                {"skill_id": "SK_A", "owner_class": "WARRIOR", "Cooldown": 5},
                {"skill_id": "SK_B", "owner_class": "WARRIOR", "Cooldown": 5},
            ]}))
            rep2 = audit.run_audit(root, server_catalog=cat2)
            _hit(self, rep2, "SKILL_SLOT_CONFLICT", "client-skills.json", "SK_B")

    def test_fault_09_parameter_drift_and_server_skill_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            _write(root / DB_REL / "Action/Player/Warrior.xml", (
                '<Actions>\n  <Action Id="Slash" PlayTime="0.4" NextActionId="Idle" '
                'SpeedDependency="ATTACK_SPEED" />\n  <Action Id="Idle" PlayTime="0.2" />\n</Actions>\n'))
            _write(root / "config/client-skills.json", json.dumps({"skills": [
                {"id": "SK_OK", "class_id": "WARRIOR", "slot": "E", "cooldown": 10}]}))
            cat = _write(Path(td) / "server.json", json.dumps({
                "actions": [{"owner": "Warrior", "action_id": "Slash", "PlayTime": "0.8", "NextActionId": "Run"},
                            {"owner": "Warrior", "action_id": "Idle", "PlayTime": "0.2"}],
                "skills": [{"skill_id": "SK_OK", "owner_class": "WARRIOR", "Cooldown": 6},
                           {"skill_id": "SK_HITS", "owner_class": "WARRIOR", "AttackNum": 300},
                           {"skill_id": "SK_DUP", "owner_class": "WARRIOR", "Cooldown": 1},
                           {"skill_id": "SK_DUP", "owner_class": "WARRIOR", "Cooldown": 2}]}))
            rep = audit.run_audit(root, server_catalog=cat)
            _hit(self, rep, "PARAMETER_DRIFT", "Warrior.xml", "Slash")
            _hit(self, rep, "PARAMETER_DRIFT", "client-skills.json", "SK_OK")
            _hit(self, rep, "SERVER_SKILL_BOUNDS_DRIFT", "server.json", "SK_HITS")
            _hit(self, rep, "AMBIGUOUS_SERVER_SKILL", "server.json", "SK_DUP")

    def test_fault_10_hash_sqlite_readonly_and_server_xml_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _mk_client(Path(td))
            cat = _write(Path(td) / "hash_bad.json", json.dumps({"actions": [
                {"owner": "Warrior", "action_id": "Slash", "PlayTime": "0.4", "hash": 12345}]}))
            _hit(self, audit.run_audit(root, server_catalog=cat), "ITEM_HASH_MISMATCH", "hash_bad.json", "Slash")
            dbp = Path(td) / "server.sqlite"
            conn = sqlite3.connect(dbp)
            conn.execute("CREATE TABLE ActionInfo(row_id INT, Id TEXT, src_file TEXT, "
                         "ActionType TEXT, SpeedDependency TEXT, PlayTime REAL, NextActionId TEXT)")
            conn.execute("CREATE TABLE ActionList(Hash INT, ClassId TEXT)")
            conn.execute("INSERT INTO ActionInfo VALUES(1,'SelfDestroy','Action/Player/Warrior.xml',"
                         "'ACTIVE','NONE',0.5,'Loop')")
            conn.execute("INSERT INTO ActionList VALUES(?, ?)",
                         (audit.item_hash_32("WarriorSelfDestroy"), "WrongClass"))
            conn.commit()
            conn.close()
            rep_sq = audit.run_audit(root, server_sqlite=dbp)
            _hit(self, rep_sq, "ILLEGAL_TIMING_PARAM", "server.sqlite", "SelfDestroy")
            _hit(self, rep_sq, "ITEM_HASH_MISMATCH", "server.sqlite", "SelfDestroy")
            srv = Path(td) / "srv"
            _write(srv / "Common/Database/ActionList.xml", (
                '<Root><ActionList>\n'
                '  <item value="/Database/Action/Player/Warrior.xml|WARRIOR" />\n'
                '  <item type="resource" value="/Database/Action/../Evil.xml" />\n'
                '</ActionList></Root>\n'))
            _write(srv / "Common/Database/SkillList.xml", '<Root><SkillList></SkillList></Root>\n')
            rep_sr = audit.run_audit(root, server_root=srv)
            _hit(self, rep_sr, "SERVER_MANIFEST_CONTRACT", "ActionList.xml", "Warrior")
            _hit(self, rep_sr, "EMPTY_SKILL_MANIFEST", "SkillList.xml", "SkillList")
            with self.assertRaises(ValueError):
                audit.parse_xml_with_locations(b'<!DOCTYPE foo><Root/>')


if __name__ == "__main__":
    unittest.main()
