"""【模块职责】重读真实强化批次，故意改变自己的测试副本，确保丢记录、错档和扣款漂移不能通过。
【上游入口与下游输出】运行固定边界；设置 ZENITH_BATCH、ZENITH_BATCH_SHA256、ZENITH_DISPLAY 复验原批次。
【线程模型与不变量】单进程。只在独立临时目录中重建测试材料，原始批次一律只读。
【安全修改指南（供人类与轻量 AI 阅读）】不提供批次时明确跳过有依赖的组；不准把跳过或校验失败改成通过。
"""
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

import zenith_forge_campaign as campaign


class CampaignBounds(unittest.TestCase):
    def test_window(self):
        root = Path("example")
        self.assertEqual(campaign.part_path(root, 0).name, "batch-000.zip")
        self.assertEqual(campaign.part_path(root, 99).name, "batch-099.zip")
        for index in (-1, 100):
            with self.assertRaisesRegex(ValueError, "out of range"):
                campaign.part_path(root, index)

    def test_nearest_rank(self):
        counts = [11] * 98 + [14, 21]
        observed = campaign.distribution(counts)
        self.assertEqual(observed["p99"], 14)
        self.assertEqual(observed["maximum"], 21)

    def test_negative_owner(self):
        with tempfile.TemporaryDirectory() as work:
            table = Path(work) / "attempts.tsv"
            table.write_bytes(b"999\t0\t0\t0\t1\t0\n")
            with self.assertRaisesRegex(ValueError, "outside batch"):
                campaign.measured_maxima(table)


@unittest.skipUnless(os.environ.get("ZENITH_BATCH"), "Supply real batch 0 for archive checks")
class CampaignEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        archive = Path(os.environ["ZENITH_BATCH"])
        expected = os.environ.get("ZENITH_BATCH_SHA256", "")
        campaign.require(campaign.sha(archive) == expected, "receipt does not match manifest")
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        cls.root = Path(cls.work.name)
        cls.archive = archive
        with zipfile.ZipFile(archive) as bundle:
            campaign.require(tuple(bundle.namelist()) == campaign.MEMBERS, "unexpected entries")
            for entry in bundle.infolist():
                campaign.require(entry.file_size <= campaign.PART_LIMIT, "large file")
            cls.raw = {key: bundle.read(key) for key in campaign.MEMBERS}
        cls.identity = json.loads(cls.raw["input.json"])
        display = Path(os.environ["ZENITH_DISPLAY"])
        campaign.require(campaign.sha(display) == cls.identity["display"], "Lua 5.1 display table mismatch")
        campaign.require(campaign.sha(Path(campaign.__file__)) == cls.identity["campaign"], "runner changed")
        (cls.root / "display.tsv").write_bytes(display.read_bytes())

    def rewrite(self, key, replacement):
        out = self.root / (self.id().split(".")[-1] + ".zip")
        with zipfile.ZipFile(out, "x") as pack:
            for name in campaign.MEMBERS:
                data = self.raw[name]
                if name == key:
                    data = replacement
                pack.writestr(name, data)
        return out

    def test_original(self):
        real, control, service = campaign.read_batch(self.archive, self.root, 0, self.identity)
        self.assertEqual(len(real), 1000)
        self.assertEqual(len(control), len(real))
        self.assertEqual(service["completed"], len(real))
        self.assertEqual(campaign.sha(self.archive), os.environ["ZENITH_BATCH_SHA256"])

    def test_seed_changed(self):
        with self.assertRaisesRegex(ValueError, "batch seed"):
            campaign.read_batch(self.archive, self.root, 1, self.identity)

    def test_input_changed(self):
        modified = dict(self.identity, campaign="mismatch")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            campaign.read_batch(self.archive, self.root, 0, modified)

    def test_owner_missing(self):
        rows = self.raw["attempts.tsv"].splitlines(keepends=True)
        partial = self.rewrite("attempts.tsv", b"".join(rows[:-1]))
        with self.assertRaisesRegex(ValueError, "owner count"):
            campaign.read_batch(partial, self.root, 0, self.identity)

    def test_ledger_drift(self):
        first, remaining = self.raw["attempts.tsv"].split(b"\n", 1)
        cells = first.split(b"\t")
        cells[6] = str(int(cells[6]) + 1).encode("ascii")
        changed = self.rewrite("attempts.tsv", b"\t".join(cells) + b"\n" + remaining)
        with self.assertRaisesRegex(ValueError, "debit or level drift"):
            campaign.read_batch(changed, self.root, 0, self.identity)

    def test_maximum_changed(self):
        changed = self.rewrite("maxima.csv", self.raw["maxima.csv"] + b"\n")
        with self.assertRaisesRegex(ValueError, "maximum streak mismatch"):
            campaign.read_batch(changed, self.root, 0, self.identity)


if __name__ == "__main__":
    unittest.main()
