# 【模块职责】以 10 类故障注入与真实仓库基线回归验证 skill_action_crossref 审计器。
# 【上游入口与下游输出】调用 tools/asset_auditor/skill_action_crossref.py CLI 与 run_audit；校验退出码与精准定位字段。
# 【线程模型与不变量】所有故障用例在独立 TemporaryDirectory 内构造，绝不修改仓库存量配置。
# 【安全修改指南】新增故障类别时须同时断言非零退出码、file、line 与 action_name。
"""L194 10-class fault injection and real-baseline regression tests for skill_action_crossref."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDITOR_DIR = Path(__file__).resolve().parent
if str(AUDITOR_DIR) not in sys.path:
    sys.path.insert(0, str(AUDITOR_DIR))

import skill_action_crossref as auditor  # noqa: E402


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _make_clean_workspace(root: Path) -> dict[str, Path]:
    cfg = root / "config"
    db = root / "kritika_test" / "fast_overlay_turbo" / "Database"
    cfg.mkdir(parents=True, exist_ok=True)
    db.mkdir(parents=True, exist_ok=True)

    act_xml = db / "ActionCommandList_Turbo.xml"
    act_xml.write_text(
        '<allm version="(0,0)"><ActionList type="array">'
        '<item value="/Database/Action/Player/Thief.xml|THIEF"/>'
        '<item value="/Database/Action/Player/DoomBlade.xml|DOOMBLADE"/>'
        "</ActionList></allm>",
        encoding="utf-8",
    )
    ovr_xml = db / "OverrideCommandList_Turbo.xml"
    ovr_xml.write_text(
        '<allm version="(0,0)"><ActionList type="array">'
        '<item value="/Database/Action/Player/DoomBlade.xml|DOOMBLADE"/>'
        "</ActionList></allm>",
        encoding="utf-8",
    )
    rules = _write_json(cfg / "combat-feel-rules.json", {
        "version": 1,
        "preset": "solo-readable",
        "cancel": [{
            "file": "Thief.xml", "action": "WolfDownAttack_End", "command": "Dash",
            "nextAction": "FastRun", "oldSeconds": "0.7", "newSeconds": "0.67",
        }],
        "freeze": {
            "maxRetriggerCooldownSeconds": "0.06",
            "durationCaps": [["0.045", "0.025"], ["10", "0.080"]],
            "minimumPlaySpeed": "0.05",
        },
    })
    p6 = _write_json(cfg / "p6-combat-feel-rules.json", {
        "version": 1, "preset": "solo-responsive", "tailGuardSeconds": "0.080",
        "earliestFraction": "0.65", "heavyPerHitPercent": "300",
        "cancelAdvanceByTierSeconds": {"Light": "0.035", "Heavy": "0.030"},
    })
    p9 = _write_json(cfg / "p9-combat-impact-matrix.json", {
        "version": 9,
        "layers": {
            "light": {"hitStopMs": 18, "shakeMs": 52, "flashMs": 40},
            "ex": {"hitStopMs": 60, "shakeMs": 140, "flashMs": 74},
        },
        "minimumGapMs": 155,
    })
    return {
        "root": root, "config": cfg, "action_list": act_xml,
        "override_list": ovr_xml, "rules": rules, "p6": p6, "p9": p9,
    }


def _run_cli(ws: dict[str, Path], extra_args: list[str] | None = None) -> tuple[int, dict]:
    out_file = ws["root"] / "report.json"
    argv = ["--repo-root", str(ws["root"]), "--json-out", str(out_file)]
    if extra_args:
        argv.extend(extra_args)
    rc = auditor.main(argv)
    return rc, json.loads(out_file.read_text("utf-8"))


class SkillActionCrossrefTests(unittest.TestCase):
    def _assert_finding(self, report: dict, code: str, expected_file: Path, expected_action: str) -> dict:
        matches = [
            f for f in report["findings"]
            if f["code"] == code and f["file"] == str(expected_file) and expected_action in f["action_name"]
        ]
        self.assertTrue(
            matches,
            f"Expected finding {code}/{expected_file}/{expected_action}, got {report['findings']}",
        )
        hit = matches[0]
        self.assertIsInstance(hit["line"], int)
        self.assertGreaterEqual(hit["line"], 1)
        self.assertEqual(hit["severity"], "blocking")
        return hit

    def test_real_repo_baseline_zero_false_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "baseline.json"
            rc = auditor.main(["--repo-root", str(REPO_ROOT), "--json-out", str(out_file)])
            report = json.loads(out_file.read_text("utf-8"))
            self.assertEqual(rc, 0, f"Baseline failed: {report}")
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["blocking_count"], 0)
            self.assertEqual(report["findings"], [])
            self.assertEqual(report["server_reconciliation_mode"], "client_only_server_skipped")
            self.assertEqual(report["summary"]["actions_indexed"], 216)

    def test_01_dangling_action_ref_single_and_multiline_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            data = json.loads(ws["rules"].read_text("utf-8"))
            data["cancel"][0]["file"] = "GhostClass.xml"
            _write_json(ws["rules"], data)
            ws["override_list"].write_text(
                '<allm version="(0,0)">\n<ActionList type="array">\n'
                '  <item value="/Database/Action/Player/DoomBlade.xml|DOOMBLADE"/>\n'
                '  <item value="/Database/Action/Player/MissingClass.xml|MISSING"/>\n'
                "</ActionList>\n</allm>\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws)
            self.assertNotEqual(rc, 0)
            self._assert_finding(report, "dangling_action_ref", ws["rules"], "WolfDownAttack_End")
            hit_ovr = self._assert_finding(
                report, "dangling_action_ref", ws["override_list"], "/Database/Action/Player/MissingClass.xml"
            )
            self.assertEqual(hit_ovr["line"], 4)
            self.assertEqual(hit_ovr["item_index"], 1)

    def test_02_cyclic_override_and_next_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            graph = Path(tmp) / "actions.xml"
            graph.write_text(
                "<Actions>\n"
                '  <ActionInfo id="ActA" override="ActB" PlayTime="0.4" SpeedDependency="NONE"/>\n'
                '  <ActionInfo id="ActB" override="ActA" PlayTime="0.5" SpeedDependency="NONE"/>\n'
                '  <ActionInfo id="SelfLoop" NextActionId="SelfLoop" PlayTime="0.3" SpeedDependency="NONE"/>\n'
                "</Actions>\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, ["--action-graph", str(graph)])
            self.assertNotEqual(rc, 0)
            hit_cycle = self._assert_finding(report, "override_cycle", graph, "ActB")
            self.assertEqual(hit_cycle["line"], 3)
            hit_self = self._assert_finding(report, "override_cycle", graph, "SelfLoop")
            self.assertEqual(hit_self["line"], 4)

    def test_03_duplicate_action_id_in_single_line_xml_and_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            ws["action_list"].write_text(
                '<allm version="(0,0)"><ActionList type="array">'
                '<item value="/Database/Action/Player/Thief.xml|THIEF"/>'
                '<item value="/Database/Action/Player/DoomBlade.xml|DOOMBLADE"/>'
                '<item value="/Database/Action/Player/Thief.xml\t"/>'
                "</ActionList></allm>",
                encoding="utf-8",
            )
            graph_csv = Path(tmp) / "actions.csv"
            graph_csv.write_text(
                "id,parent,override,next,PlayTime,SpeedDependency\n"
                "Slash_01,,,,0.4,NONE\n"
                "Slash_01,,,,0.5,NONE\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, ["--action-graph", str(graph_csv)])
            self.assertNotEqual(rc, 0)
            hit_xml = self._assert_finding(
                report, "duplicate_action_id", ws["action_list"], "/Database/Action/Player/Thief.xml"
            )
            self.assertEqual(hit_xml["line"], 1)
            self.assertEqual(hit_xml["item_index"], 2)
            hit_csv = self._assert_finding(report, "duplicate_action_id", graph_csv, "Slash_01")
            self.assertEqual(hit_csv["line"], 3)

    def test_04_missing_parent_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            graph_json = _write_json(Path(tmp) / "actions.json", {
                "actions": [
                    {"id": "RootAct", "play_time": "0.5", "speed_dependency": "NONE"},
                    {"id": "ChildAct", "parent": "MissingBaseAct", "play_time": "0.4", "speed_dependency": "NONE"},
                ]
            })
            rc, report = _run_cli(ws, ["--action-graph", str(graph_json)])
            self.assertNotEqual(rc, 0)
            hit = self._assert_finding(report, "missing_parent_action", graph_json, "ChildAct")
            self.assertGreater(hit["line"], 1)

    def test_05_negative_hitstop_and_non_finite_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            p9 = json.loads(ws["p9"].read_text("utf-8"))
            p9["layers"]["light"]["hitStopMs"] = -5
            _write_json(ws["p9"], p9)
            rules = json.loads(ws["rules"].read_text("utf-8"))
            rules["freeze"]["durationCaps"][1][1] = "0.120"
            rules["cancel"][0]["newSeconds"] = "NaN"
            _write_json(ws["rules"], rules)
            p6 = json.loads(ws["p6"].read_text("utf-8"))
            p6["tailGuardSeconds"] = "Infinity"
            _write_json(ws["p6"], p6)

            rc, report = _run_cli(ws)
            self.assertNotEqual(rc, 0)
            self._assert_finding(report, "timing_out_of_bounds", ws["p9"], "p9.layers.light.hitStopMs")
            self._assert_finding(report, "timing_out_of_bounds", ws["rules"], "freeze.durationCaps[1].cap")
            self._assert_finding(report, "invalid_timing_value", ws["rules"], "WolfDownAttack_End")
            self._assert_finding(report, "invalid_timing_value", ws["p6"], "p6.tailGuardSeconds")

    def test_06_orphan_client_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            srv = Path(tmp) / "ActionList.xml"
            srv.write_text(
                "<ActionList>\n"
                '  <item type="resource" value="/Database/Action/Player/Thief.xml"/>\n'
                "</ActionList>\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, ["--server-manifest", str(srv)])
            self.assertNotEqual(rc, 0)
            self.assertEqual(report["server_reconciliation_mode"], "dual_side_verified")
            hit = self._assert_finding(
                report, "orphan_client_action", ws["action_list"], "/Database/Action/Player/DoomBlade.xml"
            )
            self.assertEqual(hit["item_index"], 1)

    def test_07_orphan_server_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            srv = Path(tmp) / "ActionList.xml"
            srv.write_text(
                "<ActionList>\n"
                '  <item type="resource" value="/Database/Action/Player/Thief.xml"/>\n'
                '  <item type="resource" value="/Database/Action/Player/DoomBlade.xml"/>\n'
                '  <item type="resource" value="/Database/Action/Player/ServerOnlyBoss.xml"/>\n'
                "</ActionList>\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, ["--server-manifest", str(srv)])
            self.assertNotEqual(rc, 0)
            hit = self._assert_finding(
                report, "orphan_server_action", srv, "/Database/Action/Player/ServerOnlyBoss.xml"
            )
            self.assertEqual(hit["line"], 4)

    def test_08_skill_slot_and_class_ownership_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            srv_skills = _write_json(Path(tmp) / "server_skills.json", {
                "skills": [
                    {"id": "ShadowStep", "owner_class": "THIEF", "usable_classes": ["ASSASSIN"],
                     "attack_num": 3, "cooldown": 4.0, "consume_mp": 25},
                    {"id": "SmokeBomb", "owner_class": "THIEF", "usable_classes": [],
                     "attack_num": 1, "cooldown": 8.0, "consume_mp": 30},
                ]
            })
            cli_skills = _write_json(Path(tmp) / "client_skills.json", {
                "skills": [
                    {"id": "ShadowStep", "class_id": "WARRIOR", "slot": "Q", "cooldown": 4.0},
                    {"id": "SmokeBomb", "class_id": "WARRIOR", "slot": "Q", "cooldown": 8.0},
                ]
            })
            rc, report = _run_cli(ws, ["--server-skills", str(srv_skills), "--client-skills", str(cli_skills)])
            self.assertNotEqual(rc, 0)
            self.assertGreaterEqual(len(report["parameter_drift"]), 2)
            self._assert_finding(report, "parameter_drift", cli_skills, "ShadowStep")
            self._assert_finding(report, "parameter_drift", cli_skills, "SmokeBomb")

    def test_09_dual_side_parameter_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            srv_skills = _write_json(Path(tmp) / "server_skills.json", {
                "skills": [
                    {"id": "PhantomBlade", "owner_class": "THIEF", "usable_classes": [],
                     "attack_num": 300, "cooldown": 5.0, "consume_mp": -10, "pulse_ms": 20},
                ]
            })
            cli_skills = _write_json(Path(tmp) / "client_skills.json", {
                "skills": [
                    {"id": "PhantomBlade", "class_id": "THIEF", "slot": "E",
                     "cooldown": 6.5, "hit_stop_ms": 95, "global_cooldown_ms": 100},
                ]
            })
            graph = Path(tmp) / "stage_actions.xml"
            graph.write_text(
                '<Actions><ActionInfo id="TrapTick" PlayTime="0" SpeedDependency="ATTACK_SPEED"/></Actions>\n',
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, [
                "--server-skills", str(srv_skills), "--client-skills", str(cli_skills),
                "--action-graph", str(graph),
            ])
            self.assertNotEqual(rc, 0)
            self.assertTrue(all(d["severity"] == "blocking" for d in report["parameter_drift"]))
            self._assert_finding(report, "parameter_drift", srv_skills, "PhantomBlade")
            self._assert_finding(report, "parameter_drift", cli_skills, "PhantomBlade")
            self._assert_finding(report, "timing_out_of_bounds", graph, "TrapTick")
            self._assert_finding(report, "parameter_drift", graph, "TrapTick")

    def test_10_server_stage_action_manifest_contract_violation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_clean_workspace(Path(tmp))
            srv = Path(tmp) / "ActionList.xml"
            srv.write_text(
                "<ActionList>\n"
                '  <item value="/Database/Action/Player/Thief.xml"/>\n'
                '  <item type="resource" value="/Database/Action/Player/DoomBlade.xml|DOOMBLADE"/>\n'
                "</ActionList>\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(ws, ["--server-manifest", str(srv)])
            self.assertNotEqual(rc, 0)
            hit_no_type = self._assert_finding(
                report, "server_manifest_contract", srv, "/Database/Action/Player/Thief.xml"
            )
            self.assertEqual(hit_no_type["line"], 2)
            hit_pipe = self._assert_finding(
                report, "server_manifest_contract", srv, "/Database/Action/Player/DoomBlade.xml|DOOMBLADE"
            )
            self.assertEqual(hit_pipe["line"], 3)


if __name__ == "__main__":
    unittest.main()
