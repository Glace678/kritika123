# 【职责】普通自有存档的行范围、槽位整数和重复键真实SQLite回归，不使用任何真实档案。
# 【上下游】内存数据库→生产 capture/encode/decode，输出严格错误和精确普通数据。
# 【不变量】无效槽位或重复行不应生成看似成功的本地备份；双方都用新合成数据。
# 【修改指南】保持原书写顺序、单角色范围和正常字节；不得放宽共享仓或源文件检查。
from contextlib import closing
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.p18_save_projection import MAX_ROWS, capture, decode, encode
from common.p18_save_chunks import pack, prepare, unpack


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

    def test_ntfs_same_file_hardlink_refused_before_snapshot_or_restore(self):
        cli = Path(__file__).resolve().parents[1] / "kritika_ctl.py"
        for operation in ("snapshot", "restore"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as folder:
                game = Path(folder) / "owned-game.db"
                alias = Path(folder) / "owned-vault-alias.db"
                with closing(prepare(game)) as mixed:
                    bank_fixture(mixed)
                    doc, _ = capture(mixed, 1)
                    point = pack(mixed, 1, encode(doc))
                os.link(game, alias)
                self.assertTrue(game.samefile(alias))
                before = game.read_bytes()
                command = [sys.executable, cli, "save-vault", "--vault", alias,
                           "--character", "1", operation, "--game-db", game]
                if operation == "restore":
                    command.extend(("--snapshot", str(point["snapshot"])))
                result = subprocess.run(command, capture_output=True)
                unchanged = game.read_bytes() == before == alias.read_bytes()
                print("OWNED_SAVE_HARDLINK", operation, result.returncode, unchanged)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(b"game and private vault must differ", result.stderr + result.stdout)
                self.assertTrue(unchanged)

    def test_transport_export_keeps_the_verified_SQLite_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            source = directory / "owned-vault.db"
            with closing(prepare(source)) as vault, closing(sqlite3.connect(":memory:")) as game:
                self.assertEqual(vault.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
                bank_fixture(game)
                doc, _ = capture(game, 1)
                receipt = pack(vault, 1, encode(doc))
                key = vault.execute("SELECT h FROM chunk ORDER BY h LIMIT 1").fetchone()[0]
                delivery = self.export_during_wal_change(vault, source, key, directory, receipt["snapshot"])
                valid = self.verify_imported_generation(directory, delivery, doc, receipt)
                print("OWNED_SAVE_EXPORT_SNAPSHOT", 1, valid)
                self.assertTrue(valid, "transport combined different read snapshots")

    def export_during_wal_change(self, vault, source, key, directory, snapshot):
        from common.p18_save_exchange import export

        fired = []
        with closing(sqlite3.connect(source, isolation_level=None)) as writer:
            self.interleave_chunk_write(vault, writer, key, fired)
            try:
                delivery = export(vault, 1, snapshot, directory / "exchange")
            finally:
                vault.set_trace_callback(None)
            self.assertEqual(writer.execute("SELECT packed FROM chunk WHERE h=?", (key,)).fetchone(),
                             (b"owned deliberately invalid chunk",))
        self.assertEqual(fired, [1])
        return delivery

    @staticmethod
    def verify_imported_generation(directory, delivery, doc, receipt):
        from common.p18_save_exchange import restore_exchange
        import zstandard

        with closing(prepare(directory / "imported.db")) as target:
            try:
                restored = restore_exchange(target, 1, directory / "exchange" / delivery["manifest"],
                                            delivery["manifest_sha256"])
                data, sha = unpack(target, 1, restored["snapshot"])
                return data == b"".join(encode(doc)) and sha == receipt["sha256"]
            except (ValueError, zstandard.ZstdError):
                return False

    @staticmethod
    def interleave_chunk_write(vault, writer, key, fired):
        # A second real WAL connection commits only after the original header read has pinned its view.
        def trace(sql):
            if not fired and sql.startswith("SELECT p.pos,c.h,c.raw_size,c.packed FROM part"):
                cursor = writer.execute("UPDATE chunk SET packed=? WHERE h=?",
                                        (b"owned deliberately invalid chunk", key))
                fired.append(cursor.rowcount)
        vault.set_trace_callback(trace)

    def test_final_snapshot_readback_rolls_back_rewritten_rows(self):
        cases = (
            ("header", "INSERT ON snapshot",
             "UPDATE snapshot SET sha256='changed' WHERE id=NEW.id", 1),
            ("part", "INSERT ON part",
             "UPDATE part SET pos=pos+1 WHERE snap=NEW.snap AND pos=NEW.pos", 1),
            ("chunk", "INSERT ON chunk",
             "UPDATE chunk SET packed=zeroblob(length(packed)) WHERE h=NEW.h", 1),
            ("rotation", "DELETE ON snapshot",
             "UPDATE snapshot SET raw_size=raw_size+1 WHERE id=(SELECT max(id) FROM snapshot)", 30),
        )
        for label, event, statement, count in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as folder:
                self.verify_rewritten_snapshot(Path(folder), label, event, statement, count)

    def verify_rewritten_snapshot(self, folder, label, event, statement, count):
        with closing(sqlite3.connect(":memory:")) as game, closing(prepare(folder / "vault.db")) as vault:
            bank_fixture(game)
            for amount in range(count):
                game.execute("UPDATE game_character SET gold=?", (amount,))
                doc, _ = capture(game, 1)
                pack(vault, 1, encode(doc))
            before = vault_rows(vault)
            vault.execute("CREATE TRIGGER rewrite_save AFTER " + event + " BEGIN " + statement + "; END")
            game.execute("UPDATE game_character SET gold=999")
            doc, _ = capture(game, 1)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "readback differs"):
                pack(vault, 1, encode(doc))
            self.assertEqual(vault_rows(vault), before)
            vault.execute("DROP TRIGGER rewrite_save")
            receipt = pack(vault, 1, encode(doc))
            actual, sha = unpack(vault, 1, receipt["snapshot"])
            self.assertEqual(actual, b"".join(encode(doc)))
            self.assertEqual(sha, receipt["sha256"])
            self.assertEqual(vault.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(vault.execute("SELECT count(*) FROM snapshot").fetchone(), (min(30, count + 1),))
            print("OWNED_VAULT_FINAL_READBACK", label, "rollback and normal retry")


def vault_rows(vault):
    return tuple(
        vault.execute("SELECT * FROM " + table + " ORDER BY 1,2").fetchall()
        for table in ("snapshot", "chunk", "part")
    )

if __name__ == "__main__":
    unittest.main()
