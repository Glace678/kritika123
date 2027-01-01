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
    ARMOR_FRAME_TAMPER,
    CANCEL_WINDOW_TAMPER,
    COOLTIME_TAMPER,
    DROPRULE_TAMPER,
    DUPLICATE_NODE_ID,
    HIT_INTERVAL_TAMPER,
    SPEED_RATE_TAMPER,
    UNVERIFIED_ACTION_XML,
    audit_action_xml_diff,
    audit_drop_rule_xml,
    audit_turbo_directory,
    detect_action_state_cycles,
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

    def test_nan_values_in_all_combat_fields_blocked(self) -> None:
        nan_xml = _replace_once(STOCK_ACTION_XML, b'value="1.00"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="10.0"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="0.500"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="0.800"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="0.10"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="0.40"', b'value="NaN"')
        nan_xml = _replace_once(nan_xml, b'value="0.20"', b'value="NaN"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, nan_xml)
        expected = {
            SPEED_RATE_TAMPER,
            CANCEL_WINDOW_TAMPER,
            COOLTIME_TAMPER,
            ARMOR_FRAME_TAMPER,
            HIT_INTERVAL_TAMPER,
        }
        self.assertEqual({v.code for v in violations}, expected)
        self.assertEqual(len(violations), 7)

    def test_inf_and_neg_inf_directional_bypasses_blocked(self) -> None:
        inf_cool = _replace_once(STOCK_ACTION_XML, b'value="10.0"', b'value="inf"')
        v_cool = audit_action_xml_diff(STOCK_ACTION_XML, inf_cool)
        self.assertEqual({v.code for v in v_cool}, {COOLTIME_TAMPER})

        neg_inf_end = _replace_once(STOCK_ACTION_XML, b'value="0.800"', b'value="-inf"')
        v_end = audit_action_xml_diff(STOCK_ACTION_XML, neg_inf_end)
        self.assertEqual({v.code for v in v_end}, {CANCEL_WINDOW_TAMPER})

        inf_speed = _replace_once(STOCK_ACTION_XML, b'value="1.00"', b'value="Infinity"')
        v_speed = audit_action_xml_diff(STOCK_ACTION_XML, inf_speed)
        self.assertEqual({v.code for v in v_speed}, {SPEED_RATE_TAMPER})

        neg_inf_armor = _replace_once(STOCK_ACTION_XML, b'value="0.40"', b'value="-Infinity"')
        v_armor = audit_action_xml_diff(STOCK_ACTION_XML, neg_inf_armor)
        self.assertEqual({v.code for v in v_armor}, {ARMOR_FRAME_TAMPER})

        inf_hit = _replace_once(STOCK_ACTION_XML, b'value="0.20"', b'value="inf"')
        v_hit = audit_action_xml_diff(STOCK_ACTION_XML, inf_hit)
        self.assertEqual({v.code for v in v_hit}, {HIT_INTERVAL_TAMPER})

    def test_duplicate_action_id_shadowing_blocked(self) -> None:
        malicious_first = (
            b'<allm version="(0,0)"><ActionList type="Apple::Sdb::ActionInfo::State">'
            b'<Action id="Warrior_Slash01">'
            b'<SpeedRate value="5.00"/><CoolTime value="0.0"/>'
            b'<CancelWindow><StartTime value="0.000"/><EndTime value="0.800"/></CancelWindow>'
            b'<SuperArmor><StartTime value="0.10"/><EndTime value="0.40"/></SuperArmor>'
            b'<MultiHit><Interval value="0.20"/></MultiHit>'
            b"</Action>"
            b'<Action id="Warrior_Slash01">'
            b'<SpeedRate value="1.00"/><CoolTime value="10.0"/>'
            b'<CancelWindow><StartTime value="0.500"/><EndTime value="0.800"/></CancelWindow>'
            b'<SuperArmor><StartTime value="0.10"/><EndTime value="0.40"/></SuperArmor>'
            b'<MultiHit><Interval value="0.20"/></MultiHit>'
            b"</Action>"
            b"</ActionList></allm>"
        )
        violations = audit_action_xml_diff(STOCK_ACTION_XML, malicious_first)
        codes = {v.code for v in violations}
        self.assertIn(DUPLICATE_NODE_ID, codes)
        self.assertIn(SPEED_RATE_TAMPER, codes)
        self.assertIn(COOLTIME_TAMPER, codes)
        self.assertIn(CANCEL_WINDOW_TAMPER, codes)

    def test_drop_rule_negative_nonfinite_rates_and_custom_nodes_blocked(self) -> None:
        for bad_rate in (b"-0.5", b"-1.0", b"NaN", b"inf", b"-inf"):
            elem_payload = (
                b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
                b'<Rule><DropRate value="' + bad_rate + b'"/></Rule>'
                b"</ItemDropRuleInfos></allm>"
            )
            v_elem = audit_drop_rule_xml(elem_payload)
            self.assertTrue(v_elem, msg=f"expected violation for element DropRate={bad_rate!r}")
            self.assertIn(DROPRULE_TAMPER, {v.code for v in v_elem})
            self.assertTrue(any("drop rate" in v.message for v in v_elem))

            attr_payload = (
                b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
                b'<item value="/Database/Item/DropRules/DropRulesNormal.xml" DropRate="' + bad_rate + b'"/>'
                b"</ItemDropRuleInfos></allm>"
            )
            v_attr = audit_drop_rule_xml(attr_payload)
            self.assertTrue(v_attr, msg=f"expected violation for attr DropRate={bad_rate!r}")
            self.assertEqual({v.code for v in v_attr}, {DROPRULE_TAMPER})

        custom_node = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<CustomCheat bonus="999"/>'
            b"</ItemDropRuleInfos></allm>"
        )
        v_custom = audit_drop_rule_xml(custom_node)
        self.assertTrue(v_custom)
        self.assertEqual({v.code for v in v_custom}, {DROPRULE_TAMPER})

        benign_rule_node = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<Rule><DropRate value="0.5"/></Rule>'
            b"</ItemDropRuleInfos></allm>"
        )
        v_rule = audit_drop_rule_xml(benign_rule_node)
        self.assertTrue(v_rule)
        self.assertEqual({v.code for v in v_rule}, {DROPRULE_TAMPER})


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
        utf8_stock_item = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<item value="/Database/Item/DropRules/DropRulesNormal.xml"/>'
            b"</ItemDropRuleInfos></allm>"
        )
        self.assertEqual(audit_drop_rule_xml(utf16_valid), [])
        self.assertEqual(audit_drop_rule_xml(utf8_valid), [])
        self.assertEqual(audit_drop_rule_xml(utf8_stock_item), [])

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


if __name__ == "__main__":
    unittest.main()
