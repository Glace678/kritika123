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


class TestAdversarialBypassRegressions(unittest.TestCase):
    """Adversarial bypass regressions: NaN/Inf, duplicate ID shadowing, and drop-rule whitelist."""

    def test_all_nan_combat_fields_blocked(self) -> None:
        tampered = STOCK_ACTION_XML
        for old in (b'value="1.00"', b'value="10.0"', b'value="0.500"', b'value="0.800"', b'value="0.10"', b'value="0.40"', b'value="0.20"'):
            tampered = _replace_once(tampered, old, b'value="NaN"')
        violations = audit_action_xml_diff(STOCK_ACTION_XML, tampered)
        expected = {
            SPEED_RATE_TAMPER,
            CANCEL_WINDOW_TAMPER,
            COOLTIME_TAMPER,
            ARMOR_FRAME_TAMPER,
            HIT_INTERVAL_TAMPER,
        }
        self.assertEqual(len(violations), 7)
        self.assertEqual({v.code for v in violations}, expected)

    def test_targeted_inf_neg_inf_and_negative_values_blocked(self) -> None:
        cases = [
            (b'value="1.00"', b'value="Inf"', SPEED_RATE_TAMPER),
            (b'value="1.00"', b'value="-Inf"', SPEED_RATE_TAMPER),
            (b'value="10.0"', b'value="inf"', COOLTIME_TAMPER),
            (b'value="0.800"', b'value="-inf"', CANCEL_WINDOW_TAMPER),
            (b'value="0.40"', b'value="-0.10"', ARMOR_FRAME_TAMPER),
            (b'value="0.20"', b'value="-inf"', HIT_INTERVAL_TAMPER),
        ]
        for old, new, expected_code in cases:
            tampered = _replace_once(STOCK_ACTION_XML, old, new)
            violations = audit_action_xml_diff(STOCK_ACTION_XML, tampered)
            self.assertTrue(violations, msg=f"expected violation for {old!r} -> {new!r}")
            self.assertIn(expected_code, {v.code for v in violations})

    def test_duplicate_action_id_leading_malicious_shadowing_blocked(self) -> None:
        malicious_first = (
            b'<Action id="Warrior_Slash01">'
            b'<SpeedRate type="float" value="5.00" />'
            b'<CoolTime type="float" value="0.0" />'
            b'<CancelWindow><StartTime type="float" value="0.500" /><EndTime type="float" value="0.800" /></CancelWindow>'
            b'<SuperArmor><StartTime type="float" value="0.10" /><EndTime type="float" value="0.40" /></SuperArmor>'
            b'<MultiHit><Interval type="float" value="0.20" /></MultiHit>'
            b"</Action>"
        )
        shadowed = _replace_once(
            STOCK_ACTION_XML,
            b'<Action id="Warrior_Slash01">',
            malicious_first + b'\n    <Action id="Warrior_Slash01">',
        )
        violations = audit_action_xml_diff(STOCK_ACTION_XML, shadowed)
        codes = {v.code for v in violations}
        self.assertIn(DUPLICATE_NODE_ID, codes)
        self.assertIn(SPEED_RATE_TAMPER, codes)
        self.assertIn(COOLTIME_TAMPER, codes)

    def test_duplicate_action_id_trailing_malicious_blocked(self) -> None:
        malicious_second = (
            b'</Action><Action id="Warrior_Slash01">'
            b'<SpeedRate value="5.00"/><CoolTime value="0.0"/>'
            b"</Action>"
        )
        trailing = _replace_once(STOCK_ACTION_XML, b"</Action>", malicious_second)
        violations = audit_action_xml_diff(STOCK_ACTION_XML, trailing)
        codes = {v.code for v in violations}
        self.assertIn(DUPLICATE_NODE_ID, codes)
        self.assertIn(SPEED_RATE_TAMPER, codes)
        self.assertIn(COOLTIME_TAMPER, codes)

    def test_drop_rule_negative_and_non_finite_rates_blocked(self) -> None:
        payloads = [
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule><DropRate value="-0.5"/></Rule></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule DropRate="-0.1"/></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule><DropRate value="NaN"/></Rule></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule DropRate="Inf"/></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule DropRate="-Inf"/></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><item value="/Database/Item/DropRules/DropRules01.xml" DropRate="-0.5"/></ItemDropRuleInfos></allm>',
        ]
        for payload in payloads:
            violations = audit_drop_rule_xml(payload)
            self.assertTrue(violations, msg=f"expected DROPRULE_TAMPER for {payload!r}")
            self.assertIn(DROPRULE_TAMPER, {v.code for v in violations})

    def test_drop_rule_unauthorized_custom_children_blocked_and_valid_item_passes(self) -> None:
        unauthorized_payloads = [
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><CustomCheat enabled="1"/></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><Rule><SafeField value="1"/></Rule></ItemDropRuleInfos></allm>',
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array"><item value="/Database/Item/DropRules/DropRules01.xml"><Nested/></item></ItemDropRuleInfos></allm>',
        ]
        for payload in unauthorized_payloads:
            violations = audit_drop_rule_xml(payload)
            self.assertTrue(violations, msg=f"expected DROPRULE_TAMPER for {payload!r}")
            self.assertIn(DROPRULE_TAMPER, {v.code for v in violations})

        valid_item = (
            b'<allm version="(0,0)"><ItemDropRuleInfos type="array">'
            b'<item value="/Database/Item/DropRules/DropRulesBasic.xml"/>'
            b"</ItemDropRuleInfos></allm>"
        )
        self.assertEqual(audit_drop_rule_xml(valid_item), [])


if __name__ == "__main__":
    unittest.main()
