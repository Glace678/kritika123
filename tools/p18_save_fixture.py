"""【职责】由已公开的装备/个人仓建表语句生成完全自有的存档实验；不复制玩家账户或真实道具记录。"""

from pathlib import Path
import random
import re
import sqlite3


def owned_ddl(root):
    base = Path(root) / "server-source/src/main/java/org/jfzr"
    equipment = (base / "data/EquipmentMigration.java").read_text(encoding="utf-8")
    bank = (base / "economy/BankLedgerRows.java").read_text(encoding="utf-8")
    out = []
    for name in ("character_inventory", "character_equipment"):
        m = re.search(
            r'"(CREATE TABLE IF NOT EXISTS '
            + name
            + r'\([^"]+\)|CREATE TABLE IF NOT EXISTS '
            + name
            + r' \([^"]+\))"',
            equipment,
        )
        if not m:
            raise ValueError("normal equipment DDL not available: " + name)
        out.append(m[1])
    for name in ("p8_bank_account", "p8_bank_item"):
        m = re.search(
            r"(CREATE TABLE IF NOT EXISTS " + name + r' \([^"]*?\))\s*"""', bank
        )
        if not m:
            raise ValueError("normal bank DDL not available: " + name)
        out.append(m[1])
    return out


def seed(path, root, size):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(
        "CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER NOT NULL,dia INTEGER NOT NULL)"
    )
    db.execute("CREATE TABLE unrelated_service(private_example TEXT NOT NULL)")
    db.execute(
        "INSERT INTO unrelated_service VALUES('DO_NOT_EXPORT_UNSELECTED_FIXTURE_TEXT')"
    )
    for sql in owned_ddl(root):
        db.execute(sql)
    db.executemany(
        "INSERT INTO game_character VALUES(?,?,?)", [(101, 8100, 80), (202, 4200, 20)]
    )
    r = random.Random(438)
    rows = []
    for i in range(1, size + 1):
        # All item strings are clearly self-authored calibration, never alleged original item definitions.
        rows.append(
            (
                i,
                101,
                2,
                i - 1,
                100 + i,
                0,
                f"P18_FIXTURE_{r.getrandbits(64):016x}",
                i,
                "TEST",
                float(i % 100),
                1 + i % 20,
                0,
                0,
                "2000-01-01",
            )
        )
    rows.append(
        (
            size + 1,
            202,
            2,
            0,
            500000,
            0,
            "OTHER_ROLE_OWNED_TEST",
            1,
            "TEST",
            50.0,
            1,
            0,
            0,
            "2000-01-01",
        )
    )
    db.executemany(
        "INSERT INTO character_inventory(id,character_id,slot_key,slot_index,item_serial,item_serial_hi,"
        "item_id,item_row_id,grade,durability,stack_count,equipped,enhance_level,created_at) VALUES("
        + ",".join("?" for _ in range(14))
        + ")",
        rows,
    )
    db.execute("UPDATE character_inventory SET expire_time='2001-02-03 04:05:06' WHERE id=7")
    db.execute(
        "INSERT INTO character_equipment(character_id,slot,equip_id,instance_id) VALUES(101,'practice',1,1)"
    )
    db.executemany(
        "INSERT INTO p8_bank_account VALUES(?,?,?,?)",
        [(101, 0, 500, 48), (101, 1, 777, 48), (202, 0, 395, 48)],
    )
    db.executemany(
        "INSERT INTO p8_bank_item(owner_id,category,page,slot,item_row_id,item_id,stack_count) VALUES(?,?,0,0,1,?,?)",
        [
            (101, 0, "OWN_PERSONAL_STASH", 2),
            (101, 1, "SHARED_BANK_DO_NOT_EXPORT", 3),
            (202, 0, "OTHER_ROLE_BANK", 4),
        ],
    )
    db.commit()
    db.close()
