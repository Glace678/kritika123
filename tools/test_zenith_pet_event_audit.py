# 【模块职责】确认客户端宠物证据遇到不完整资料、地区别名和错误条件时不会默认为通过。
# 【上游入口与下游输出】在临时空 SQLite、XML 和 ZIP 上验证读取契约；不运行游戏或读取玩家信息。
# 【线程模型与不变量】每例独立；训练样例仅用于拒绝分支，不替代原版 Lua 与 SDB 的三轮比对。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增资料版本须先验证签名与完整键；有别名不能证明同一个物品。
import sqlite3
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from zenith_pet_event_audit import element, item_matches, script_source, SCRIPT
from zenith_skill_archive import signed_key


def item_row(name):
    payload = (name + "\0").encode("utf-16le")
    return struct.pack("<HI", 53, len(payload) // 2) + payload


class SourceChecks(unittest.TestCase):
    def test_actual_native_primary_key(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE ItemList(Hash INTEGER, SerializedBinary BLOB)")
            db.execute("INSERT INTO ItemList VALUES(?,?)", (signed_key("Known"), item_row("Known")))
            self.assertTrue(item_matches(db, "Known"))
            self.assertFalse(item_matches(db, "OtherRegionKnown"))

    def test_collision_not_alias(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE ItemList(Hash INTEGER, SerializedBinary BLOB)")
            db.execute("INSERT INTO ItemList VALUES(?,?)", (signed_key("Known"), item_row("Else")))
            with self.assertRaisesRegex(ValueError, "conflict"):
                item_matches(db, "Known")

    def test_rejects_ambiguous_condition(self):
        xml = ET.fromstring("<item><stance/><stance/></item>")
        with self.assertRaisesRegex(ValueError, "non-unique"):
            element(xml, "stance")

    def test_rejects_changed_lua_before_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve() / "source.zip"
            with ZipFile(source, "x") as archive:
                archive.writestr(SCRIPT, "function harmless_revision() return 1 end")
            with self.assertRaisesRegex(ValueError, "unrecognized Lua source"):
                script_source(source)


if __name__ == "__main__":
    unittest.main()
