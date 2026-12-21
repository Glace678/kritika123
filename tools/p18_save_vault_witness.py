"""【职责】独立 SQL 核对单角色、跨角色/共享仓隔离，模拟本机实写中断与30点保留，不读取真实用户库。"""

import argparse
from contextlib import closing
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
from time import perf_counter
from common.p18_save_projection import capture, connect, encode
from common.p18_save_chunks import pack, prepare, transaction, unpack
from common.p18_save_exchange import export, restore_exchange
from common.p18_save_restore import restore
from p18_save_fixture import seed


def take(db, v, owner=101):
    with transaction(db):
        doc, _ = capture(db, owner)
    return pack(v, owner, encode(doc))


def independent(db, owner):
    wallet = db.execute(
        "select gold,dia from game_character where id=?", (owner,)
    ).fetchone()
    bag = db.execute(
        "select id,item_id,stack_count,durability from character_inventory where character_id=? order by id",
        (owner,),
    ).fetchall()
    equip = db.execute(
        "select slot,equip_id,instance_id from character_equipment where character_id=? order by slot",
        (owner,),
    ).fetchall()
    bank = db.execute(
        "select category,gold,capacity from p8_bank_account where owner_id=? and category=0",
        (owner,),
    ).fetchall()
    items = db.execute(
        "select id,item_id,stack_count,slot from p8_bank_item where owner_id=? and category=0 order by id",
        (owner,),
    ).fetchall()
    return hashlib.sha256(
        json.dumps((wallet, bag, equip, bank, items), separators=(",", ":")).encode()
    ).hexdigest()


def other_owners(db):
    return (
        independent(db, 202),
        db.execute(
            "select gold from p8_bank_account where owner_id=101 and category=1"
        ).fetchone(),
        db.execute(
            "select item_id,stack_count from p8_bank_item where owner_id=101 and category=1"
        ).fetchall(),
        db.execute("select private_example from unrelated_service").fetchone(),
    )


def game_changes(db):
    with transaction(db, True):
        db.execute("update game_character set gold=gold-103,dia=dia+1 where id=101")
        db.execute(
            "update character_inventory set stack_count=stack_count+4 where character_id=101 and id in (2,7,14)"
        )
        db.execute(
            "update p8_bank_account set gold=gold+103 where owner_id=101 and category=0"
        )
        db.execute(
            "update p8_bank_item set stack_count=stack_count+1 where owner_id=101 and category=0"
        )


def crash_side(game, vault, snap, prior):
    with closing(connect(game, True)) as g, closing(prepare(vault)) as v:

        def trace(q):
            if q.startswith("UPDATE character_inventory SET"):
                os._exit(41)

        g.set_trace_callback(trace)
        restore(g, v, 101, snap, prior, True)


def archive_case(base, server, rows):
    game = base / "fictional-game.db"
    path = base / "private-vault.db"
    exchange = base / "owned-cloud-exchange"
    seed(game, server, rows)
    with closing(connect(game, True)) as db, closing(prepare(path)) as v:
        first = take(db, v)
        baseline = independent(db, 101)
        other = other_owners(db)
        exp0 = export(v, 101, first["snapshot"], exchange)
        raw, _ = unpack(v, 101, first["snapshot"])
        assert all(
            x not in raw for x in (b"SHARED_BANK", b"OTHER_ROLE", b"DO_NOT_EXPORT")
        )
        game_changes(db)
        current = independent(db, 101)
        second = take(db, v)
        exp1 = export(v, 101, second["snapshot"], exchange)
        assert first["sha256"] != second["sha256"] and current != baseline
        nv = take(db, v)
        assert nv["new_compressed_payload_bytes"] == 0
        plan = restore(db, v, 101, first["snapshot"])
        assert not plan["write"]
        try:
            restore(db, v, 101, first["snapshot"], "0" * 64, True)
            raise AssertionError("stale guard")
        except ValueError as e:
            assert "changed" in str(e)
        assert independent(db, 101) == current
    proc = multiprocessing.get_context("fork").Process(
        target=crash_side, args=(game, path, first["snapshot"], second["sha256"])
    )
    proc.start()
    proc.join(3)
    assert proc.exitcode == 41
    with closing(connect(game, True)) as db, closing(prepare(path)) as v:
        assert independent(db, 101) == current and other_owners(db) == other
        restored = restore(db, v, 101, first["snapshot"], second["sha256"], True)
        assert independent(db, 101) == baseline and other_owners(db) == other
        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
        opposite = restore(
            db, v, 101, restored["safety_snapshot"], first["sha256"], True
        )
        assert independent(db, 101) == current and other_owners(db) == other
        # Actual missing owned item restored using the original equipment DDL, not a replacement of the whole DB.
        with transaction(db, True):
            db.execute(
                "DELETE FROM character_inventory WHERE character_id=101 AND id=7"
            )
        gap = take(db, v)
        again = restore(db, v, 101, second["snapshot"], gap["sha256"], True)
        assert (
            independent(db, 101) == current
            and again["changes"]["character_inventory"]["insert"] == 1
        )
        with closing(prepare(base / "private-replica.db")) as replica:
            local = restore_exchange(
                replica, 101, exchange / exp1["manifest"], exp1["manifest_sha256"]
            )
            assert local["sha256"] == second["sha256"]
        out = dict(
            first=first,
            modified=second,
            unchanged_new_payload_B=nv["new_compressed_payload_bytes"],
            generation_exports=[exp0, exp1],
            independent_prior=baseline,
            independent_modified=current,
            original_DDL_tables=4,
            current_guard=True,
            foreign_role_shared_and_unrelated_unchanged=True,
            actual_child_exit_code=proc.exitcode,
            uncommitted_wallet_bank_rolled_back=True,
            private_inverse_point_roundtripped=True,
            restored_missing_item=True,
            logical_mutations=restored["changes"],
            integrity_check="ok",
            synthetic_items=rows,
            fixture_source="entirely self-authored rows; no real game/player database was exported",
        )
    return out


def older_fixture(base, existing):
    target = base / "upstream-isolated-copy.db"
    private = base / "upstream-private-vault.db"
    before = hashlib.sha256(existing.read_bytes()).hexdigest()
    src = sqlite3.connect(existing.resolve().as_uri() + "?mode=ro", uri=True)
    with closing(src), closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    with closing(connect(target, True)) as db, closing(prepare(private)) as v:
        first = take(db, v, 202)
        raw, _ = unpack(v, 202, first["snapshot"])
        doc = [json.loads(row) for row in raw.splitlines()]
        other = db.execute("select gold from game_character where id=101").fetchone()
        with transaction(db, True):
            db.execute("update game_character set gold=gold+17 where id=202")
        current = take(db, v, 202)
        restored = restore(db, v, 202, first["snapshot"], current["sha256"], True)
        assert (
            restored["snapshot_sha256"] == first["sha256"]
            and db.execute("select gold from game_character where id=101").fetchone()
            == other
        )
    assert hashlib.sha256(existing.read_bytes()).hexdigest() == before
    return dict(
        upstream_isolated_input_sha256=before,
        ordinary_tables=list(doc[0]["columns"]),
        rows=len(doc) - 1,
        game_owned_previous_fixture=True,
        source_unchanged=True,
        other_role_wallet_unchanged=True,
        original_player_database=False,
    )


def retention(base):
    game = sqlite3.connect(":memory:", isolation_level=None)
    game.execute("create table game_character(id INTEGER PRIMARY KEY,gold INTEGER)")
    game.execute("insert into game_character values(9,1)")
    with closing(game), closing(prepare(base / "roll30.db")) as v:
        for i in range(34):
            game.execute("update game_character set gold=?", (i,))
            s = take(game, v, 9)
        ids = [r[0] for r in v.execute("select id from snapshot order by id")]
        assert (
            ids == list(range(5, 35))
            and v.execute("select count(*) from chunk").fetchone()[0] == 30
        )
        raw, _ = unpack(v, 9, ids[0])
        assert json.loads(raw.splitlines()[1])[1][1] == 4
        return dict(
            written=34, retained=len(ids), first=ids[0], last=ids[-1], orphan_chunks=0
        )


def main(a):
    a.out.mkdir(parents=True, exist_ok=True)
    t = perf_counter()
    proof = {
        "core": archive_case(a.out, a.server, 600),
        "upstream": older_fixture(a.out, a.existing),
        "retention": retention(a.out),
    }
    proof["core_elapsed_s"] = round(perf_counter() - t, 5)
    (a.out / "proof.json").write_text(
        json.dumps(proof, ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("out", "server", "existing"):
        p.add_argument("--" + k, required=True, type=Path)
    main(p.parse_args())
