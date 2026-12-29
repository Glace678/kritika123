# 【职责】普通自有存档的行范围、槽位整数和重复键真实SQLite回归，不使用任何真实档案。
# 【上下游】内存数据库→生产 capture/encode/decode，输出严格错误和精确普通数据。
# 【不变量】无效槽位或重复行不应生成看似成功的本地备份；双方都用新合成数据。
# 【修改指南】保持原书写顺序、单角色范围和正常字节；不得放宽共享仓或源文件检查。
from contextlib import closing
import hashlib
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p18_save_projection import MAX_ROWS, capture, decode, encode


def bank_fixture(db):
    db.executescript("""
        CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER);
        INSERT INTO game_character VALUES(1,100);
        CREATE TABLE p8_bank_account(owner_id,category,gold,capacity);
        INSERT INTO p8_bank_account VALUES(1,0,10,48);
        CREATE TABLE p8_bank_item(id,owner_id,category,page,slot,item_id,stack_count);
        INSERT INTO p8_bank_item VALUES(1,1,0,0,1,'Owned',2);
        """)


class SaveProjectionBoundary(unittest.TestCase):
    def test_valid_projection_roundtrip(self):
        with closing(sqlite3.connect(":memory:")) as db:
            bank_fixture(db)
            doc, _ = capture(db, 1)
            raw = encode(doc)
            self.assertEqual(decode(raw), doc)
            print("OWNED_SAVE_VALID_SHA", hashlib.sha256(b"".join(raw)).hexdigest())

    def test_sqlite_fractional_capacity_and_slots(self):
        cases = (
            ("p8_bank_account", "capacity", 48.5),
            ("p8_bank_item", "page", .5),
            ("p8_bank_item", "slot", 1.5),
            ("p8_bank_account", "category", 0.0),
        )
        for name, field, bad in cases:
            with self.subTest(field=field), closing(sqlite3.connect(":memory:")) as db:
                bank_fixture(db)
                db.execute(f"UPDATE {name} SET {field}=?", (bad,))
                with self.assertRaisesRegex(ValueError, "personal bank|shared bank"):
                    capture(db, 1)

    def test_incoming_archive_uses_same_integer_contract(self):
        for name, field, bad in (
            ("p8_bank_account", "capacity", 48.5), ("p8_bank_item", "page", .5),
            ("p8_bank_item", "slot", 1.5), ("p8_bank_item", "category", 0.0),
        ):
            with self.subTest(field=field), closing(sqlite3.connect(":memory:")) as db:
                bank_fixture(db)
                doc, _ = capture(db, 1)
                index = doc["columns"][name].index(field)
                doc["rows"][name][0][index] = bad
                with self.assertRaisesRegex(ValueError, "personal bank|shared bank"):
                    decode(encode(doc))

    def test_duplicate_storage_key_refused_before_archive(self):
        with closing(sqlite3.connect(":memory:")) as db:
            bank_fixture(db)
            db.execute("INSERT INTO p8_bank_item VALUES(1,1,0,0,2,'OtherOwned',1)")
            with self.assertRaisesRegex(ValueError, "duplicate save keys"):
                capture(db, 1)

    def test_incoming_row_count_matches_capture_budget(self):
        wallet = {
            "format": "P18SV1", "owner": 1,
            "columns": {"game_character": ["id", "gold"],
                        "character_inventory": ["id", "character_id", "item_id", "stack_count"]},
            "rows": {"game_character": [[1, 100]],
                     "character_inventory": [[i, 1, "Owned", 1] for i in range(MAX_ROWS)]},
        }
        with self.assertRaisesRegex(ValueError, "row budget"):
            decode(encode(wallet))


if __name__ == "__main__":
    unittest.main()
