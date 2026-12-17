"""【模块职责】复查连续强化对账拒绝缺少原始证据、样本数错误、错序及错误的 99 分位。
【上游入口与下游输出】标准 unittest，使用合成短行与小分布，不依赖真实角色或物品。
【线程模型与不变量】专门区分随机分布差异和回放不一致；不因实测偏离模型单个位次而篡改统计量。
【安全修改指南（供人类与轻量 AI 阅读）】全程实测需另跑 100 批回执及 Java 逐笔重放。
"""

from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import zenith_forge_corroborate as audit


class CorroborationTests(unittest.TestCase):
    def test_crossing_is_not_forced_equal(self):
        theory = {"p99": 2, "cdf_predecessor": 0.95, "cdf_at_p99": 0.99}
        note = audit.comparison(Counter({1: 98, 2: 0, 3: 2}), theory)
        self.assertEqual(note["model_through"], 0.99)
        self.assertEqual(note["fraction_through"], 0.98)

    def test_rank_rounds_up(self):
        table = Counter({17: 99, 18: 1})
        report = {"histogram": {"17": 99, "18": 1}, "minimum": 17, "maximum": 18, "p99": 17}
        audit.compare_summary(table, report)
        report["p99"] = 18
        with self.assertRaisesRegex(ValueError, "nearest-rank"):
            audit.compare_summary(table, report)

    def test_missing_batch(self):
        with TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, "missing part"):
            audit.aggregate(Path(directory), [], {})

    def test_wrong_zip_contents(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "sample.zip")
            with zipfile.ZipFile(path, "x") as archive:
                archive.writestr("only.txt", b"x")
            with self.assertRaisesRegex(ValueError, "archive has changed"):
                audit.read_part(path, "invalid")
            with self.assertRaisesRegex(ValueError, "unexpected contents"):
                audit.read_part(path, sha256(path.read_bytes()).hexdigest())

    def test_account_order(self):
        partial = b"batch,owner,observed,control\n1,1000,3,5\n"
        with self.assertRaisesRegex(ValueError, "incomplete owners"):
            audit.maxima(partial, 1)
        with self.assertRaisesRegex(ValueError, "maximum record order"):
            audit.maxima(partial, 2)

    def test_chain_streaks(self):
        sample = b"1000\t5\t1\t0.2\t5\t2\n1000\t5\t2\t0.1\t6\t0\n1001\t0\t0\t0.9\t0\t1\n"
        self.assertEqual(audit.recalculated_streaks(sample)[:3], [2, 1, 0])
        with self.assertRaisesRegex(ValueError, "invalid account"):
            audit.recalculated_streaks(sample.replace(b"1000", b"999"))

    def test_profile_target(self):
        raw = b"0\t0\t1\t1\t1\t1\t1\t1\t1\n" * 285
        self.assertEqual(audit.control_streaks(raw, 0), [0] * 1000)
        with self.assertRaisesRegex(ValueError, "invalid reference"):
            audit.control_streaks(raw.replace(b"1", b"0"), 0)


if __name__ == "__main__":
    unittest.main()
