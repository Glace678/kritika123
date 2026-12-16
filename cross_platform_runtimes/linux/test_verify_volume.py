# 【模块职责】验证混合拼写、冲突键、错误归档记录及输入摘要变化的拒绝路径。
# 【上游入口与下游输出】只在独立测试目录生成合成 JSONL 和真实 CHD 目录。
# 【线程模型与不变量】不读真实资源或游戏进程，所有记录均为元数据，不携带游戏净荷。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留错误映射反例，不能只按键数一致判定有效。

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_volume import run
from kritika_client_toolkit.fast_streaming.chd_catalog import catalog


def rows(output, delta):
    with output.open("x", encoding="utf-8") as stream:
        for i in range(28):
            path = f"Dir/Brick{i}.Model"
            if i == 26:
                path = r"dIR\brick3.mOdel"
            data = dict(path=path, pair="Dir", size=i + 1, zsize=i + 1, offset=i * 2048 + delta)
            stream.write(json.dumps(data, ensure_ascii=True) + "\n")


def example(parent):
    original = parent / "files.jsonl"
    rows(original, 0)
    report = catalog(original, parent / "lookup")
    return SimpleNamespace(inventory=original, inventory_sha256=report["catalog_sha256"],
                           index=parent / "lookup/fast_vfs_chd.idx", index_sha256=report["sha256"])


class MixedVolume(unittest.TestCase):
    def test_blocked_collision_and_mixed_names(self):
        with TemporaryDirectory() as folder:
            args = example(Path(folder))
            for style in ["upper", "alternating", "backslash"]:
                args.spelling = style
                report = run(args)
                self.assertEqual(report["rows"], 28)
                self.assertEqual(report["slots"], 27)
                self.assertEqual(report["blocked_slots"], 1)
                self.assertEqual(report["changed_queries"], 27)
                self.assertEqual(report["payloads_checked"], 0)

    def test_directory_mutation(self):
        with TemporaryDirectory() as folder:
            args = example(Path(folder))
            args.spelling = "upper"
            args.inventory = Path(folder) / "shifted.jsonl"
            rows(args.inventory, 1)
            with self.assertRaisesRegex(ValueError, "source digest"):
                run(args)
            args.inventory_sha256 = sha256(args.inventory.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "wrong or repeated"):
                run(args)


if __name__ == "__main__":
    unittest.main()
