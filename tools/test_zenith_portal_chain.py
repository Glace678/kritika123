# 【模块职责】将有限时 CTMC 的局部解与解析解对照，保护距离和血量的严格边界。
# 【上游入口与下游输出】直接调用生产预测函数，测试对称分叉、历史和近门切换。
# 【线程模型与不变量】单进程、无文件和时钟，阈值测试不依赖机器性能。
# 【安全修改指南（供人类与轻量 AI 阅读）】多门模型修改应检查概率守恒、不吸收概率和时间截断界。

import math
import unittest

from zenith_portal_scenarios import controls, observation

from zenith_portal_chain import Door, evaluate, predict


class Chain(unittest.TestCase):
    def setUp(self):
        self.doors = [Door("left", "A", "east", -18.0, 0), Door("right", "B", "west", 18.0, 0)]

    def test_boundary(self):
        self.assertFalse(predict(self.doors, (0, 0), 0.25).triggered)
        self.assertTrue(predict(self.doors, (0, 0), math.nextafter(0.25, 0)).triggered)
        self.assertTrue(predict(self.doors, (-0.01, 0), 1.0).triggered)
        self.assertFalse(predict([], (0, 0), 0).triggered)
        self.assertFalse(predict([Door("x", "s", "y", 12, 16)], (0, 0), 0.5).triggered)

    def test_closed_form_with_competing_exits(self):
        for duration in (0.01, 0.125, 1.5, 8.0):
            values, bound = evaluate(0, 1, 0, 0, [1.0, 2.0, 5.0], duration)
            survival = math.exp(-8 * duration)
            self.assertLessEqual(bound, 1e-14)
            self.assertAlmostEqual(values[1], survival, places=13)
            for i, rate in enumerate((1.0, 2.0, 5.0)):
                self.assertAlmostEqual(values[2 + i], (1.0 - survival) * rate / 8, places=13)

    def test_erlang_waiting(self):
        values, _ = evaluate(1, 0, 2, 0, [2], 1.25)
        self.assertAlmostEqual(values[0], math.exp(-2.5), places=13)
        self.assertAlmostEqual(values[1], 2.5 * math.exp(-2.5), places=13)
        self.assertAlmostEqual(values[2], 1 - 3.5 * math.exp(-2.5), places=13)

    def test_history_is_local(self):
        before = predict(self.doors, (0, 0), 0.10)
        self.assertEqual(before.distribution["left"], before.distribution["right"])
        after = predict(self.doors, (0, 0), 0.10, {"left": 3})
        self.assertAlmostEqual(after.distribution["left"], after.distribution["right"] * 7)
        self.assertEqual(before, predict(self.doors, (0, 0), 0.10))
        near = predict(self.doors, (16, 0), 0.8)
        self.assertGreater(near.distribution["right"], near.distribution["left"])

    def test_accuracy_near_absorbing_limit(self):
        gates = [Door(str(i), "all", "return", i / 1e4, 0) for i in range(64)]
        for i in range(65):
            result = predict(gates, (0, 0), i / 64, {str(i): 70}, horizon=8)
            total = result.waiting + result.moving + sum(result.distribution.values())
            self.assertLess(abs(total - 1.0), 1e-12)

    def test_no_target_in_low_health_observation(self):
        routes = [["S", "l", "A", "e", -17, 62], ["S", "r", "B", "w", 15, -31]]
        for label in ("clearing", "no_signal"):
            self.assertEqual(observation(routes, routes[0], label), observation(routes, routes[1], label))
        table = dict(scope="native-door-pair-suggestion-v1", stages={"m": dict(routes=routes)})
        rows = list(controls(table, ["m"]))
        self.assertEqual(len(rows), 27)
        self.assertEqual(sum(r["kind"] == "new_session" for r in rows), 3)
        self.assertEqual(sum(r.get("ms", 0) for r in rows), 600)
        with self.assertRaises(ValueError):
            list(controls(table, ["m", "m"]))

    def test_reject(self):
        for bad in (-1, None, False, float("inf"), float("nan"), 1.01):
            with self.assertRaises(ValueError):
                predict(self.doors, (0, 0), bad)
        with self.assertRaises(ValueError):
            predict(self.doors * 2, (0, 0), 0)
        with self.assertRaises(ValueError):
            predict(self.doors, (0, 0), 0, {"left": -1})
        with self.assertRaises(ValueError):
            predict(self.doors, (float("nan"), 0), 0.1)


if __name__ == "__main__":
    unittest.main()
