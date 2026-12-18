# 【模块职责】核对结算资源定位工具遇到缺失、版本不符和链接时拒绝。
# 【上游入口与下游输出】使用合成固定清单验证 CLI 核心边界；测试不读取用户数据。
# 【线程模型与不变量】每测试独立临时目录；不保留伪造结果作为真实证据。
# 【安全修改指南（供人类与轻量 AI 阅读）】正式版本写死源哈希，测试内临时替换，不更改部署版本。
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import find_zenith_cn_settlement as locate


class Locator(unittest.TestCase):
    def test_96_mib_boundary_and_parent_refusal(self):
        path = self.root / "rule.xml"
        with path.open("wb") as source:
            source.truncate(96 << 20)
        report = locate.file_report(self.root, path.name)
        self.assertEqual(report["status"], "found_unverified_content")
        with path.open("rb") as source:
            self.assertEqual(report["sha256"], hashlib.file_digest(source, "sha256").hexdigest())
        with path.open("ab") as source:
            source.write(b" ")
        self.assertEqual(locate.file_report(self.root, path.name)["status"], "file_size_outside_limit")
        self.assertEqual(locate.file_report(self.root, "../rule.xml")["status"], "invalid_relative_path")


    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.paths = [f"Item/DropRules/DropRules_{i}_CN.xml" for i in range(7)]
        entries = "".join(f'<item type="resource" value="/Database/{p}"/>' for p in self.paths)
        self.manifest = f"<allm><ItemDropRuleInfos>{entries}</ItemDropRuleInfos></allm>".encode()
        self.index = self.root / "DropRuleInfos.xml"
        self.index.write_bytes(self.manifest)
        self.expected = hashlib.sha256(self.manifest).hexdigest()

    def test_version_mismatch(self):
        actual, code = locate.survey(self.root)
        self.assertEqual(code, 2)
        self.assertEqual(actual["index"]["status"], "version_mismatch")
        self.assertEqual(actual["required"], [])

    def test_exact_manifest_with_missing_files(self):
        with patch.object(locate, "INDEX_SHA256", self.expected):
            actual, code = locate.survey(self.root)
        self.assertEqual(code, 3)
        self.assertEqual([row["name"] for row in actual["required"]], self.paths)
        self.assertTrue(all(row["status"] == "missing" for row in actual["required"]))

    def test_locations_are_not_semantic_acceptance(self):
        (self.root / "Item" / "DropRules").mkdir(parents=True)
        for name in self.paths:
            (self.root / name).write_bytes(b"synthetic fixture only")
        with patch.object(locate, "INDEX_SHA256", self.expected):
            actual, code = locate.survey(self.root)
        self.assertEqual(code, 0)
        self.assertEqual(actual["required"][0]["size"], 22)
        self.assertFalse(actual["semantic_verified"])
        self.assertFalse(actual["startup_verified"])

    def test_link_is_not_followed(self):
        (self.root / "Item").mkdir()
        try:
            (self.root / "Item" / "DropRules").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("platform does not grant symlink creation")
        with patch.object(locate, "INDEX_SHA256", self.expected):
            actual, code = locate.survey(self.root)
        self.assertEqual(code, 3)
        self.assertEqual(actual["required"][0]["status"], "link_or_reparse_point")
