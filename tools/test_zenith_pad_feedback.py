# 【模块职责】验证合成手柄配置与确定性反馈组合的正负边界。
# 【上游入口与下游输出】仅合成 XML、事件和临时文件；输出回归断言。
# 【线程模型与不变量】不连接系统手柄，不加载厂商数据作为自动测试夹具。
# 【安全修改指南（供人类与轻量 AI 阅读）】不以按键推断命中，不泄漏外部资源内容。

from pathlib import Path
import tempfile
import unittest

from zenith_pad_feedback import ConfirmedFeedback, Vibration, compose_feedback, load_feedback, parse_feedback


def pulse(left, right, seconds):
    return (
        f'<LeftMoterSpeed type="uint16" value="{left}"/>'
        f'<RightMotorSpeed type="uint16" value="{right}"/>'
        f'<Duration type="float" value="{seconds}"/>'
    )


def example():
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<allm version="(0,0)"><GamepadInfo type="Apple::Sdb::GamepadInfo">'
        '<GotHit type="Apple::Sdb::GamepadInfo::Vibration">' + pulse(800, 50, "0.020") + '</GotHit>'
        '<HitTarget>' + pulse(300, 1200, "0.050") + '</HitTarget>'
        '<SkillVibrations type="associative_array"><item type="pair">'
        '<key type="wstring" value="Example"/><value type="Apple::Sdb::GamepadInfo::Vibration">'
        + pulse(2, 2500, "0.030") + '</value></item></SkillVibrations>'
        '<AutoTargetAngleExtendRate type="float" value="1.50"/></GamepadInfo></allm>'
    )


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.config = parse_feedback(example().encode())

    def invalid_edit(self, before, after):
        source = example()
        self.assertIn(before, source)
        with self.assertRaises(ValueError):
            parse_feedback(source.replace(before, after, 1).encode())

    def test_values_and_frozen_skills(self):
        self.assertEqual(self.config.aim_scale, 1.5)
        self.assertEqual(self.config.receive, Vibration(800, 50, 20))
        self.assertEqual(self.config.hit, Vibration(300, 1200, 50))
        self.assertEqual(self.config.skills["Example"], Vibration(2, 2500, 30))
        with self.assertRaises(TypeError):
            self.config.skills["new"] = Vibration(0, 0, 0)

    def test_load_read_only_from_explicit_path(self):
        original = example().encode("utf-8")
        # The host can set TMPDIR to an isolated test workspace.
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "synthetic.xml"
            path.write_bytes(original)
            self.assertEqual(load_feedback(path), self.config)
            self.assertEqual(path.read_bytes(), original)

    def test_typo_is_part_of_the_schema(self):
        self.invalid_edit("LeftMoterSpeed", "LeftMotorSpeed")

    def test_duplicate_field(self):
        tag = '<LeftMoterSpeed type="uint16" value="800"/>'
        self.invalid_edit(tag, tag * 2)

    def test_confusable_field_and_namespace(self):
        self.invalid_edit("LeftMoterSpeed", "LeftMоterSpeed")
        self.invalid_edit("<HitTarget>", '<HitTarget xmlns="urn:unexpected">')

    def test_unexpected_attribute_and_mixed_text(self):
        self.invalid_edit("<HitTarget>", '<HitTarget hint="yes">')
        self.invalid_edit("<HitTarget>", "<HitTarget>not metadata")

    def test_duplicate_skill_keys_even_with_case_alias(self):
        marker = '</SkillVibrations>'
        extra = (
            '<item type="pair"><key type="wstring" value="eXAMPLE"/>'
            '<value type="Apple::Sdb::GamepadInfo::Vibration">' + pulse(0, 1, "0.10")
            + '</value></item>'
        )
        self.invalid_edit(marker, extra + marker)

    def test_invalid_numbers(self):
        for invalid in ("NaN", "Inf", "-1.0", "2e0", "50." , "17"):
            with self.subTest(invalid=invalid):
                self.invalid_edit('value="1.50"', f'value="{invalid}"')
        self.invalid_edit('value="800"', 'value="65536"')
        self.invalid_edit('value="0.020"', 'value="0.0009"')
        self.invalid_edit('value="0.020"', 'value="11"')

    def test_long_key_and_payload(self):
        self.invalid_edit('value="Example"', 'value="' + "a" * 129 + '"')
        with self.assertRaises(ValueError):
            parse_feedback(b" " * 65537)

    def test_forbidden_dtd(self):
        self.invalid_edit('<allm version', '<!DOCTYPE allm [<!ENTITY hidden "x">]><allm version')

    def test_overlap_and_order_independence(self):
        events = [ConfirmedFeedback("receive", 10), ConfirmedFeedback("hit", 15)]
        self.assertEqual(compose_feedback(self.config, events, 20), Vibration(800, 1200, 10))
        self.assertEqual(compose_feedback(self.config, reversed(events), 20), Vibration(800, 1200, 10))
        self.assertEqual(compose_feedback(self.config, events, 30), Vibration(300, 1200, 35))
        self.assertEqual(compose_feedback(self.config, events, 65), Vibration(0, 0, 0))

    def test_no_prediction_and_unknown_exact_skill(self):
        self.assertEqual(compose_feedback(self.config, [], 0), Vibration(0, 0, 0))
        assumed = [ConfirmedFeedback("skill", 0, "example")]
        observed = [ConfirmedFeedback("skill", 0, "Example")]
        self.assertEqual(compose_feedback(self.config, assumed, 1), Vibration(0, 0, 0))
        self.assertEqual(compose_feedback(self.config, observed, 1), Vibration(2, 2500, 29))

    def test_unconfirmed_invalid_or_future_event(self):
        for event in ("press-x", ConfirmedFeedback("press", 0), ConfirmedFeedback("receive", 2)):
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    compose_feedback(self.config, [event], 1)

    def test_event_queue_is_finite(self):
        with self.assertRaises(ValueError):
            compose_feedback(self.config, [ConfirmedFeedback("hit", 0)] * 1025, 0)


if __name__ == "__main__":
    unittest.main()
