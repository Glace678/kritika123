#!/usr/bin/env python3
# 【模块职责】验证 L172 动作帧与掉落表防篡改门禁的 6 类外挂对抗拦截、状态机循环检测与零误报回归。
# 【上游入口与下游输出】通过 unittest 调用 l172_action_anticheat_gate，隔离临时目录验证目录准入，不修改仓库资产。
# 【线程模型与不变量】纯标准库离线单测；所有临时夹具均在 TemporaryDirectory 内创建与销毁，保证零副作用。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增外挂向量时须同时补充单向量用例与组合篡改用例，禁止弱化断言。
"""Adversarial 6-vector regression test suite for l172_action_anticheat_gate."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

TURBO_DIR = Path(__file__).resolve().parent
if str(TURBO_DIR) not in sys.path:
    sys.path.insert(0, str(TURBO_DIR))

from l172_action_anticheat_gate import (  # noqa: E402
    ACTION_STATE_CYCLE,
    ARMOR_FRAME_TAMPER,
    CANCEL_WINDOW_TAMPER,
    COOLTIME_TAMPER,
    DROPRULE_TAMPER,
    HIT_INTERVAL_TAMPER,
    SPEED_RATE_TAMPER,
    UNVERIFIED_ACTION_XML,
    audit_action_xml_diff,
    audit_drop_rule_xml,
    audit_turbo_directory,
    detect_action_state_cycles,
    extract_action_transitions,
    parse_xml_root,
)

STOCK_ACTION_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<!-- stock warrior action baseline -->
<allm version="(0,0)">
  <ActionList type="Apple::Sdb::ActionInfo::State">
    <Action id="Warrior_Slash01">
      <SpeedRate type="float" value="1.00" />
      <CoolTime type="float" value="10.0" />
      <CancelWindow>
        <StartTime type="float" value="0.500" />
        <EndTime type="float" value="0.800" />
      </CancelWindow>
      <SuperArmor>
        <StartTime type="float" value="0.10" />
        <EndTime type="float" value="0.40" />
      </SuperArmor>
      <MultiHit>
        <Interval type="float" value="0.20" />
      </MultiHit>
    </Action>
  </ActionList>
</allm>
"""

TURBO_MINIFIED_STOCK_XML = (
    b'<allm version="(0,0)">'
    b'<ActionList type="Apple::StaticDatabase::Action::State">'
    b'<Action id="Warrior_Slash01">'
    b'<SpeedRate value="1.00"/>'
    b'<CoolTime value="10.0"/>'
    b'<CancelWindow><StartTime value="0.500"/><EndTime value="0.800"/></CancelWindow>'
    b'<SuperArmor><StartTime value="0.10"/><EndTime value="0.40"/></SuperArmor>'
    b'<MultiHit><Interval value="0.20"/></MultiHit>'
    b"</Action></ActionList></allm>"
)


def _replace_once(payload: bytes, old: bytes, new: bytes) -> bytes:
    assert old in payload, f"fixture pattern missing: {old!r}"
    return payload.replace(old, new, 1)


class TestActionAnticheatVectors(unittest.TestCase):
    """6 independent adversarial tamper vectors plus combined multi-vector tamper."""

    def test_vector1_speed_rate_plus_1_percent_blocked(self) -> None:
        tampered = _replace_once(STOCK_ACTION_XML, b'value="1.00"', b'value="1.01"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, tampered)
        codes = {v.code for v in violations}
        self.assertIn(SPEED_RATE_TAMPER, codes)
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].stock_value, "1.00")
        self.assertEqual(violations[0].candidate_value, "1.01")

    def test_vector2_cancel_window_earlier_1_frame_blocked(self) -> None:
        tampered = _replace_once(STOCK_ACTION_XML, b'value="0.500"', b'value="0.483"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, tampered)
        codes = {v.code for v in violations}
        self.assertIn(CANCEL_WINDOW_TAMPER, codes)
        self.assertEqual(len(violations), 1)

    def test_vector3_cooltime_shortened_and_zeroed_blocked(self) -> None:
        shortened = _replace_once(STOCK_ACTION_XML, b'value="10.0"', b'value="9.0"')
        v_short = audit_action_xml_diff(STOCK_ACTION_XML, shortened)
        self.assertIn(COOLTIME_TAMPER, {v.code for v in v_short})

        zeroed = _replace_once(STOCK_ACTION_XML, b'value="10.0"', b'value="0.0"')
        v_zero = audit_action_xml_diff(STOCK_ACTION_XML, zeroed)
        self.assertIn(COOLTIME_TAMPER, {v.code for v in v_zero})

    def test_vector4_super_armor_extended_and_injected_blocked(self) -> None:
        extended = _replace_once(STOCK_ACTION_XML, b'value="0.40"', b'value="0.50"')
        v_ext = audit_action_xml_diff(STOCK_ACTION_XML, extended)
        self.assertIn(ARMOR_FRAME_TAMPER, {v.code for v in v_ext})

        injected = _replace_once(
            STOCK_ACTION_XML,
            b"</SuperArmor>",
            b'</SuperArmor><Invincible><StartTime value="0.00"/><EndTime value="1.00"/></Invincible>',
        )
        v_inj = audit_action_xml_diff(STOCK_ACTION_XML, injected)
        self.assertIn(ARMOR_FRAME_TAMPER, {v.code for v in v_inj})

    def test_vector5_hit_interval_shrunk_blocked(self) -> None:
        shrunk = _replace_once(STOCK_ACTION_XML, b'value="0.20"', b'value="0.15"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, shrunk)
        codes = {v.code for v in violations}
        self.assertIn(HIT_INTERVAL_TAMPER, codes)
        self.assertEqual(len(violations), 1)

    def test_vector6_drop_rule_mismatch_and_high_rate_blocked(self) -> None:
        mismatched = (
            '<?xml version="1.0" encoding="utf-16"?>\r\n'
            '<allm version="(0,0)">\r\n'
            '  <DropRuleInfos type="associative_array" />\r\n'
            "</allm>\r\n"
        ).encode("utf-16")
        v_tag = audit_drop_rule_xml(mismatched)
        self.assertIn(DROPRULE_TAMPER, {v.code for v in v_tag})

        boosted = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<Rule><DropRate value="5.0"/><DropItem value="LegendSword"/></Rule>'
            b"</ItemDropRuleInfos></allm>"
        )
        v_rate = audit_drop_rule_xml(boosted)
        self.assertIn(DROPRULE_TAMPER, {v.code for v in v_rate})

        guaranteed = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<Rule Guarantee="true"><DropRate value="1.0"/></Rule>'
            b"</ItemDropRuleInfos></allm>"
        )
        v_guar = audit_drop_rule_xml(guaranteed)
        self.assertIn(DROPRULE_TAMPER, {v.code for v in v_guar})

    def test_combined_five_action_vectors_all_detected(self) -> None:
        combined = _replace_once(STOCK_ACTION_XML, b'value="1.00"', b'value="1.01"')
        combined = _replace_once(combined, b'value="0.500"', b'value="0.483"')
        combined = _replace_once(combined, b'value="10.0"', b'value="9.0"')
        combined = _replace_once(combined, b'value="0.40"', b'value="0.50"')
        combined = _replace_once(combined, b'value="0.20"', b'value="0.15"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, combined)
        expected = {
            SPEED_RATE_TAMPER,
            CANCEL_WINDOW_TAMPER,
            COOLTIME_TAMPER,
            ARMOR_FRAME_TAMPER,
            HIT_INTERVAL_TAMPER,
        }
        self.assertEqual({v.code for v in violations}, expected)


class TestBaselineCyclesAndDirectoryGate(unittest.TestCase):
    """Zero false positives on stock/minified XML, cycle detection, and directory gate."""

    def test_stock_and_lossless_turbo_minification_pass(self) -> None:
        self.assertEqual(audit_action_xml_diff(STOCK_ACTION_XML, STOCK_ACTION_XML), [])
        self.assertEqual(audit_action_xml_diff(STOCK_ACTION_XML, TURBO_MINIFIED_STOCK_XML), [])

    def test_valid_utf16le_and_utf8_drop_rule_xml_pass(self) -> None:
        utf16_valid = (
            '<?xml version="1.0" encoding="utf-16"?>\r\n'
            '<allm version="(0,0)">\r\n'
            '\t<ItemDropRuleInfos type="array" />\r\n'
            "</allm>\r\n"
        ).encode("utf-16")
        utf8_valid = b'<allm version="(0,0)"><ItemDropRuleInfos type="array"/></allm>'
        self.assertEqual(audit_drop_rule_xml(utf16_valid), [])
        self.assertEqual(audit_drop_rule_xml(utf8_valid), [])

    def test_action_state_machine_cycles_detected(self) -> None:
        cyclic = {"A": ["B"], "B": ["A"], "C": ["C"], "D": ["E"], "E": []}
        cycles = detect_action_state_cycles(cyclic)
        self.assertIn(["A", "B", "A"], cycles)
        self.assertIn(["C", "C"], cycles)
        self.assertEqual(len(cycles), 2)

        acyclic = {"Idle": ["Dash", "Slash1"], "Slash1": ["Slash2"], "Slash2": ["IdleEnd"], "Dash": []}
        self.assertEqual(detect_action_state_cycles(acyclic), [])

    def test_real_fast_overlay_turbo_directory_passes(self) -> None:
        report = audit_turbo_directory(TURBO_DIR)
        self.assertTrue(report.passed, msg=f"unexpected violations: {report.violations}")
        self.assertGreater(report.scanned_files, 0)

    def test_turbo_directory_rejects_unverified_action_and_bad_droprule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir = root / "Database"
            action_dir = db_dir / "Action"
            action_dir.mkdir(parents=True)
            (action_dir / "Warrior.xml").write_bytes(TURBO_MINIFIED_STOCK_XML)
            (db_dir / "DropRuleInfos.xml").write_bytes(
                b'<allm version="(0,0)"><DropRuleInfos type="associative_array"/></allm>'
            )
            report = audit_turbo_directory(root)
            codes = {v.code for v in report.violations}
            self.assertFalse(report.passed)
            self.assertIn(UNVERIFIED_ACTION_XML, codes)
            self.assertIn(DROPRULE_TAMPER, codes)


class TestActionStateCycleXmlGate(unittest.TestCase):
    """End-to-end XML transition extraction and cycle blocking across diff & directory gates."""

    def test_extract_action_transitions_supports_tags_attrs_and_text(self) -> None:
        xml = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillA" NextAction="SkillB">'
            b'<LinkAction target="SkillC"/>'
            b'<CancelWindow><CancelLink next="SkillD"/></CancelWindow>'
            b'<TargetAction>SkillE</TargetAction>'
            b"</Action>"
            b'<Action name="SkillB"><NextAction to="SkillF"/><LinkAction action="SkillG"/><LinkAction value="SkillG"/></Action>'
            b"</ActionList></allm>"
        )
        transitions = extract_action_transitions(parse_xml_root(xml))
        self.assertEqual(transitions["SkillA"], ["SkillB", "SkillC", "SkillD", "SkillE"])
        self.assertEqual(transitions["SkillB"], ["SkillF", "SkillG"])

    def test_xml_diff_blocks_self_loop_even_when_identical_to_stock(self) -> None:
        self_loop_xml = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillA"><LinkAction value="SkillA"/></Action>'
            b"</ActionList></allm>"
        )
        violations = audit_action_xml_diff(self_loop_xml, self_loop_xml)
        cycle_violations = [v for v in violations if v.code == ACTION_STATE_CYCLE]
        self.assertEqual(len(cycle_violations), 1)
        self.assertEqual(cycle_violations[0].stock_value, "<acyclic>")
        self.assertEqual(cycle_violations[0].candidate_value, "SkillA -> SkillA")

    def test_xml_diff_blocks_two_node_cycle_even_when_identical_to_stock(self) -> None:
        cyclic_xml = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillA"><CancelLink target="SkillB"/></Action>'
            b'<Action id="SkillB"><NextAction value="SkillA"/></Action>'
            b"</ActionList></allm>"
        )
        violations = audit_action_xml_diff(cyclic_xml, cyclic_xml)
        cycle_violations = [v for v in violations if v.code == ACTION_STATE_CYCLE]
        self.assertEqual(len(cycle_violations), 1)
        self.assertEqual(cycle_violations[0].candidate_value, "SkillA -> SkillB -> SkillA")

    def test_xml_diff_allows_acyclic_dag_with_zero_false_positives(self) -> None:
        dag_xml = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="Idle"><LinkAction target="Slash1"/><NextAction value="Dash"/></Action>'
            b'<Action id="Slash1"><CancelLink next="Slash2"/></Action>'
            b'<Action id="Slash2"><TargetAction to="Finisher"/></Action>'
            b'<Action id="Dash"><NextAction action="Finisher"/></Action>'
            b'<Action id="Finisher"/>'
            b"</ActionList></allm>"
        )
        self.assertEqual(audit_action_xml_diff(dag_xml, dag_xml), [])

    def test_directory_gate_blocks_single_file_cycle_verified_and_unverified(self) -> None:
        cyclic_xml = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillA"><LinkAction value="SkillB"/></Action>'
            b'<Action id="SkillB"><TargetAction value="SkillA"/></Action>'
            b"</ActionList></allm>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            turbo_action = root / "turbo" / "Database" / "Action"
            stock_action = root / "stock" / "Database" / "Action"
            turbo_action.mkdir(parents=True)
            stock_action.mkdir(parents=True)
            (turbo_action / "Cyclic.xml").write_bytes(cyclic_xml)
            (stock_action / "Cyclic.xml").write_bytes(cyclic_xml)

            verified_report = audit_turbo_directory(root / "turbo", root / "stock")
            self.assertFalse(verified_report.passed)
            v_cycles = [v for v in verified_report.violations if v.code == ACTION_STATE_CYCLE]
            self.assertEqual(len(v_cycles), 1)
            self.assertEqual(v_cycles[0].candidate_value, "SkillA -> SkillB -> SkillA")

            unverified_report = audit_turbo_directory(root / "turbo")
            self.assertFalse(unverified_report.passed)
            u_codes = {v.code for v in unverified_report.violations}
            self.assertIn(UNVERIFIED_ACTION_XML, u_codes)
            self.assertIn(ACTION_STATE_CYCLE, u_codes)
            u_cycles = [v for v in unverified_report.violations if v.code == ACTION_STATE_CYCLE]
            self.assertEqual(len(u_cycles), 1)

    def test_directory_gate_blocks_cross_file_cycle_and_allows_acyclic_multi_file(self) -> None:
        file_a = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillA"><LinkAction target="SkillB"/></Action>'
            b"</ActionList></allm>"
        )
        file_b_cyclic = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillB"><NextAction value="SkillA"/></Action>'
            b"</ActionList></allm>"
        )
        file_b_acyclic = (
            b'<allm version="(0,0)"><ActionList>'
            b'<Action id="SkillB"><NextAction value="SkillC"/></Action>'
            b"</ActionList></allm>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            turbo_action = root / "turbo" / "Database" / "Action"
            stock_action = root / "stock" / "Database" / "Action"
            turbo_action.mkdir(parents=True)
            stock_action.mkdir(parents=True)
            (turbo_action / "SkillA.xml").write_bytes(file_a)
            (stock_action / "SkillA.xml").write_bytes(file_a)
            (turbo_action / "SkillB.xml").write_bytes(file_b_cyclic)
            (stock_action / "SkillB.xml").write_bytes(file_b_cyclic)

            cyclic_report = audit_turbo_directory(root / "turbo", root / "stock")
            self.assertFalse(cyclic_report.passed)
            cycles = [v for v in cyclic_report.violations if v.code == ACTION_STATE_CYCLE]
            self.assertEqual(len(cycles), 1)
            self.assertEqual(cycles[0].candidate_value, "SkillA -> SkillB -> SkillA")

            (turbo_action / "SkillB.xml").write_bytes(file_b_acyclic)
            (stock_action / "SkillB.xml").write_bytes(file_b_acyclic)
            acyclic_report = audit_turbo_directory(root / "turbo", root / "stock")
            self.assertTrue(acyclic_report.passed, msg=f"unexpected violations: {acyclic_report.violations}")
            self.assertEqual(acyclic_report.violations, [])


if __name__ == "__main__":
    unittest.main()
