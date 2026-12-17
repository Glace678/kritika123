"""【模块职责】以可手算的概率树和失败反例校验强化理论边界，不写入游戏。
【上游入口与下游输出】标准 unittest；手算概率与实现逐分数相等才通过。
【线程模型与不变量】单进程纯计算；可选真实表只读，不能把理论界当实机抽样。
【安全修改指南（供人类与轻量 AI 阅读）】分位用下分位定义；保留等于 99% 的边界和 53 位网格边界。
"""

from fractions import Fraction
import math
import os
from pathlib import Path
import unittest

import zenith_forge_bounds as bounds


class ForgeBounds(unittest.TestCase):
    def test_strict_threshold(self):
        half = Fraction(1, 2)
        self.assertEqual(bounds.chance(0.5), half)
        self.assertEqual(bounds.chance(math.nextafter(0.5, 0)), half)
        self.assertEqual(bounds.chance(math.nextafter(0.5, 1)), half + Fraction(1, 1 << 53))
        self.assertEqual(bounds.chance(1e-110), Fraction(1, 1 << 53))

    def test_bad_chances(self):
        for probability in (0, -1, 1.1, "inf", "nan"):
            with self.assertRaises(ValueError):
                bounds.chance(probability)

    def test_product(self):
        one = Fraction(1)
        half = Fraction(1, 2)
        tree = bounds.duration([half, one])
        self.assertEqual(tree, {1: half, 2: half})
        self.assertEqual(bounds.combined(tree, tree), {2: half / 2, 3: half, 4: half / 2})
        choices = [(half, 1, tree)] * 2
        self.assertEqual(bounds.below(-1, choices, False), 0)
        self.assertEqual(bounds.below(0, choices, False), half / 2)
        self.assertEqual(bounds.below(1, choices, False), one)
        self.assertEqual(bounds.below(1, choices, True), Fraction(9, 16))
        self.assertEqual(bounds.bracket(choices, False)["p99"], 1)
        self.assertEqual(bounds.bracket(choices, True)["p99"], 7)

    def test_exact_percentile(self):
        values = {4: Fraction(99, 100), 17: Fraction(1, 100)}
        self.assertEqual(bounds.quantile(values), 4)
        self.assertEqual(bounds.quantile(values, Fraction(991, 1000)), 17)
        certain = [(Fraction(1), 3, {1: Fraction(1)})]
        self.assertEqual(bounds.bracket(certain, False)["p99"], 0)

    def test_unfinished(self):
        with self.assertRaises(ValueError):
            bounds.duration([Fraction(1, 2)] * 18)
        with self.assertRaises(ValueError):
            bounds.quantile({1: Fraction(3, 5)})
        with self.assertRaises(ValueError):
            bounds.parse(b"0\t0\n")

    def test_profile_mutations(self):
        row = ["1", "0", "0.75", "0", "7500", "7500", "75", "0.8", "2"]
        rows = [row] + [["1", str(k), "1", *row[3:]] for k in range(1, bounds.STATES)]
        self.assertEqual(bounds.rank(rows, 1)[2][2], Fraction(1, 4))
        for i, j, value in [(0, 2, "1"), (1, 2, "0.5"), (5, 6, "88"), (18, 0, "2"), (10, 1, "9")]:
            changed = [x.copy() for x in rows]
            changed[i][j] = value
            with self.assertRaises(ValueError):
                bounds.rank(changed, 1)

    @unittest.skipUnless(os.getenv("ZENITH_PROFILES"), "requires measured original profile")
    def test_file(self):
        data = bounds.analyze(Path(os.environ["ZENITH_PROFILES"]).read_bytes())
        self.assertEqual(data["measured_chains"], 0)
        for name in ["geometric", "hard_pity"]:
            self.assertLess(data[name]["cdf_predecessor"], 0.99)
            self.assertGreaterEqual(data[name]["cdf_at_p99"], 0.99)
        self.assertLessEqual(data["costs"]["p99_stones"], data["costs"]["max_stones"])
        self.assertTrue(data["meets_mathematical_bound"])


if __name__ == "__main__":
    unittest.main()
