# 【模块职责】核查固定步长模型边界与可复现的离线结果。
# 【上游入口与下游输出】unittest 调用实际固定步长模型；不需要外部程序。
# 【线程模型与不变量】非法步长在进入积分前拒绝；正常模型积分与配置矩阵保持不变。
# 【安全修改指南（供人类与轻量 AI 阅读）】同时覆盖有效分数时长和异常输入。
import unittest
from fractions import Fraction
from p6_physx_sim_audit import simulate


class FixedStepModelRegression(unittest.TestCase):
    def test_invalid_inputs(self):
        base = dict(hz=60, physics=60, iterations=8, spike_ms=0)
        for change in (
            {"hz": -60}, {"hz": 0}, {"physics": -60}, {"physics": 0},
            {"iterations": 0}, {"spike_ms": -1000}, {"duration": -1},
            {"duration": 0}, {"duration": Fraction(1, 100)}, {"thickness": -0.2},
            {"thickness": float("nan")}, {"speed": -1}, {"speed": float("inf")},
        ):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    simulate(**(base | change))

    def test_valid_fractional_duration_and_zero_speed(self):
        result = simulate(120, 60, 8, 0, duration=Fraction(1, 2), speed=0)
        self.assertEqual(result["ticks"], 30)
        self.assertEqual(result["knockback_m"], 0)
        self.assertEqual(result["frames"], 60)


if __name__ == "__main__":
    unittest.main()
