"""【模块职责】对国服只读定位器验证清单过滤、直接记录与字节预算。
【上游入口与下游输出】接收自建测试清单与松散 XML，结合上一版摘要检查返回元数据。
【线程模型与不变量】只访问独立临时目录；记录缺失也会按实际读取消耗预算。
【安全修改指南】生成测试文本不是原版证据；不需要网络、归档或任何玩家存档。
"""
import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import find_zenith_cn_settlement as settlement
import zenith_cn_original_locator as locator

ONE, TWO, THREE = locator.IDS


def row(id_):
    return f'<item type="Apple::ItemInfo"><Id type="wstring" value="{id_}" /></item>'


class OriginalLocator(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "Item").mkdir()
        self.write("DBList.xml", "<allm><DatabaseList>"
                   '<CategoryDropInfoPath type="resource" value="/Database/Item/CategoryDropInfo_CN.xml"/>'
                   '<ItemInfoPath type="resource" value="/Database/ItemList.xml"/>'
                   "</DatabaseList></allm>")
        self.enable("Item/On.xml")

    def write(self, target, content):
        path = self.root / target
        path.write_text(content, encoding="utf-8")
        return path

    def enable(self, *paths):
        refs = "".join(f'<item type="resource" value="/Database/{path}" />' for path in paths)
        self.write("ItemList.xml", '<allm><ItemList type="array">' + refs + "</ItemList></allm>")

    def survey(self):
        return locator.survey_original(self.root, settlement.regular, settlement.file_report)

    def test_entry_source_lowercase_root_and_exact_declarations(self):
        import zenith_cn_entry_sources as entry

        database = self.root / "owner/resource/Common/Database"
        fixtures = (
            '<allm><item type="Apple::Sdb::Sector"><Id value="Sector02"/>'
            '<item><NpcId value="Tutorial_NpcPopUp01"/><DefaultActionId value="Standby"/></item>'
            '<AdditionalNpcPopInfos><item><Infos><item><Condition type="OwnedCondition">'
            '<DestroyedNpcId value="Tutorial_NpcPopUp01"/></Condition></item></Infos></item>'
            '</AdditionalNpcPopInfos></item></allm>',
            '<allm><item><Id value="Tutorial_NpcPopUp01"/><ActionListId value="Tutorial_NpcCheck"/></item></allm>',
            f'<allm><item type="resource" value="{entry.ACTION_REF}"/></allm>',
            '<allm><Id value="Standby"/><Id value="SelfDestroy"/></allm>',
            f'<allm><item type="resource" value="{entry.PROJECTILE_REF}"/></allm>',
            '<allm/>',
        )
        for relative, markup in zip(entry.TARGETS, fixtures, strict=True):
            path = database / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(markup, encoding="utf8")
        captured = io.StringIO()
        with patch("sys.argv", ["entry", str(database)]), redirect_stdout(captured):
            self.assertEqual(entry.main(), 0)
        report = json.loads(captured.getvalue())
        self.assertTrue(all(report["reference_matches"].values()))
        self.assertFalse(report["proves_runtime_trigger"])
        self.assertFalse(report["proves_original_origin"])

    def test_direct_manifest_definition_not_reference_or_disabled(self):
        category = self.write(locator.CATEGORY, "<allm/>")
        reference = f'<Reward><Id type="wstring" value="{TWO}" /></Reward>'
        content = row(ONE) + '<item type="Apple::ItemInfo">' + reference + '</item>'
        active = self.write("Item/On.xml", "<allm><Items>" + content + "</Items></allm>")
        self.write("Item/Off.xml", "<allm><Items>" + row(THREE) + "</Items></allm>")
        result = self.survey()
        self.assertFalse(result["authenticity_verified"])
        self.assertEqual(result["category"]["size"], category.stat().st_size)
        self.assertEqual(result["category"]["sha256"], hashlib.sha256(category.read_bytes()).hexdigest())
        self.assertEqual(result["item_ids"][ONE]["status"], "declared_unverified")
        digest = hashlib.sha256(active.read_bytes()).hexdigest()
        self.assertEqual(result["item_ids"][ONE]["files"][0]["sha256"], digest)
        self.assertEqual(result["item_ids"][TWO]["status"], "not_declared_in_enabled_loose_xml")
        self.assertEqual(result["item_ids"][THREE]["status"], "not_declared_in_enabled_loose_xml")

    def test_truncated_following_target_and_missing_manifest_entry(self):
        self.enable("Item/On.xml", "Item/Absent.xml")
        self.write("Item/On.xml", "<allm><Items>" + row(ONE))
        result = self.survey()
        self.assertEqual(result["scanned"], 0)
        self.assertEqual(result["item_ids"][ONE]["status"], "not_found_in_scanned_files")
        self.assertEqual([row["status"] for row in result["unscanned"]], ["unreadable_or_invalid_xml", "missing"])

    def test_path_and_duplicate_manifest_refused(self):
        for refs in (("Item/../On.xml",), ("Item/On.xml", "Item/on.xml")):
            self.enable(*refs)
            self.assertEqual(self.survey()["item_ids"][ONE]["status"], "not_assessed")

    def test_duplicate_rows_not_silently_deduplicated(self):
        self.write("Item/On.xml", "<allm><Items>" + row(ONE) * 2 + "</Items></allm>")
        result = self.survey()
        self.assertEqual(result["item_ids"][ONE]["status"], "duplicate_declarations")
        self.assertEqual(result["item_ids"][ONE]["rows"], 2)

    def test_utf16_and_chunked_dtd_rejection(self):
        encoded = ('<allm><Items>' + row(ONE) + '</Items></allm>').encode("utf-16")
        (self.root / "Item/On.xml").write_bytes(encoded)
        self.assertEqual(self.survey()["item_ids"][ONE]["rows"], 1)
        data = io.BytesIO(b"    <!DOCTYPE allm><allm/>")
        pull = locator.LimitedXml(data, len(data.getvalue()))
        self.assertEqual(pull.read(8), b"    <!DO")
        with self.assertRaisesRegex(ValueError, "dtd_not_supported"):
            pull.read(8)

    def test_invalid_files_consume_scan_budget(self):
        self.enable("Item/On.xml", "Item/Second.xml")
        self.write("Item/On.xml", "<allm" + " " * 100)
        self.write("Item/Second.xml", "<allm><Items>" + row(ONE) + "</Items></allm>")
        with patch.object(locator, "TOTAL_LIMIT", 130):
            result = self.survey()
        self.assertEqual(result["bytes_budgeted"], 105)
        self.assertEqual(result["unscanned"][1]["status"], "item_total_bytes_limit")
        self.assertEqual(result["item_ids"][ONE]["rows"], 0)


if __name__ == "__main__":
    unittest.main()
