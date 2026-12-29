"""【模块职责】验证自有存档库的事务、留存与中断恢复，只构造合成玩家记录。
【上下游入口与输出】读取自有静态 DDL 和独立夹具，输出压缩、回滚和逐份回读证据。
【线程模型与不变量】子进程在未提交事务中主动退出；父进程确认结果一致且不改原件。
【安全修改指南】仅传新建的本地测试库；禁止复用线上玩家档案或把夹具结果当原版实测。"""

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
        "select id,item_id,stack_count,durability,expire_time from character_inventory where character_id=? order by id",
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
    method = "spawn" if os.name == "nt" else "fork"
    proc = multiprocessing.get_context(method).Process(
        target=crash_side, args=(game, path, first["snapshot"], second["sha256"])
    )
    proc.start()
    proc.join(10)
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


def vault_rows(db):
    return tuple(
        db.execute("SELECT * FROM " + table + " ORDER BY 1,2").fetchall()
        for table in ("snapshot", "chunk", "part")
    )


def roll_fault(base, mode):
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER)")
    db.execute("INSERT INTO game_character VALUES(9,1)")
    with closing(db), closing(prepare(base / (mode + ".db"))) as vault:
        for gold in range(30 if mode in ("rotation", "orphan") else 1):
            db.execute("UPDATE game_character SET gold=?", (gold,))
            take(db, vault, 9)
        before = vault_rows(vault)
        trigger = {
            "part": "INSERT ON part",
            "rotation": "DELETE ON snapshot",
            "orphan": "DELETE ON chunk",
            "empty": "",
        }[mode]
        if trigger:
            vault.execute("CREATE TRIGGER stop_save BEFORE " + trigger + " BEGIN SELECT RAISE(IGNORE); END")
        db.execute("UPDATE game_character SET gold=99")
        try:
            if mode == "empty":
                pack(vault, 9, [])
            else:
                take(db, vault, 9)
            raise AssertionError("invalid private save reported success: " + mode)
        except (ValueError, sqlite3.IntegrityError) as failure:
            assert str(failure) in (
                "save size outside the supported range",
                "save snapshot part was not stored",
                "save vault rotation exceeded 30 retained snapshots",
                "save vault retained an orphan chunk",
            )
        assert vault_rows(vault) == before, "failed save changed the private vault"
        if trigger:
            vault.execute("DROP TRIGGER stop_save")
        receipt = take(db, vault, 9)
        raw, digest = unpack(vault, 9, receipt["snapshot"])
        assert digest == receipt["sha256"] and json.loads(raw.splitlines()[1])[1][1] == 99
        retained = vault.execute("SELECT count(*) FROM snapshot").fetchone()[0]
        assert retained == (30 if mode in ("rotation", "orphan") else 2)
        assert vault.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return {"rollback": True, "retained": retained, "readback": digest}


def failed_prepare(base):
    from unittest.mock import patch

    path = base / "failed-vault.db"
    original = sqlite3.connect

    def refuse(*args, **kwargs):
        conn = original(*args, **kwargs)
        def authorize(action, name, *unused):
            if action == sqlite3.SQLITE_CREATE_INDEX and name == "recent":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        conn.set_authorizer(authorize)
        return conn

    with patch.object(sqlite3, "connect", refuse):
        try:
            prepare(path)
        except sqlite3.DatabaseError as failure:
            assert failure.sqlite_errorcode == sqlite3.SQLITE_AUTH
        else:
            raise AssertionError("failed vault schema was reported as initialized")
    assert not path.exists(), "failed initialization retained an incomplete vault"
    with closing(prepare(path)) as repaired:
        assert vault_rows(repaired) == ([], [], [])
    return {"removed_only_failed_new_vault": True, "normal_retry": True}


def export_publication_race(base, kind):
    from unittest.mock import patch
    from common import p18_save_exchange as exchange

    game = sqlite3.connect(":memory:", isolation_level=None)
    game.execute("CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER)")
    game.execute("INSERT INTO game_character VALUES(9,51)")
    with closing(game), closing(prepare(base / (kind + "-source.db"))) as vault:
        receipt = take(game, vault, 9)
        key, data = vault.execute("SELECT h,packed FROM chunk").fetchone()
        target = base / (kind + "-exchange")
        target.mkdir()
        chunk = target / (key + ".zst")
        manifest = target / f"snapshot-{receipt['snapshot']}-{receipt['sha256'][:16]}.json"
        if kind == "manifest-conflict":
            chunk.write_bytes(data)
            winner = manifest
        else:
            winner = chunk
        winner_bytes = data if kind == "chunk-equal" else b"independent existing immutable object"
        original = exchange.tempfile.mkstemp
        raced = []

        def mkstemp(*args, **kwargs):
            if not raced:
                with winner.open("xb") as competing:
                    competing.write(winner_bytes)
                raced.append(winner)
            return original(*args, **kwargs)

        with patch.object(exchange.tempfile, "mkstemp", mkstemp):
            result = verify_publication(vault, receipt, target, kind)
        assert raced == [winner] and winner.read_bytes() == winner_bytes
        if kind == "chunk-equal":
            with closing(prepare(base / "equal-race-private-replica.db")) as replica:
                local = restore_exchange(replica, 9, manifest, result["manifest_sha256"])
                assert local["sha256"] == receipt["sha256"]
        elif kind == "chunk-conflict":
            assert not manifest.exists()
        assert not list(target.glob(".p18-save-*"))
        return {"winner_unchanged": True, "new_write_only_ours": True}


def verify_publication(vault, receipt, target, kind):
    if kind == "chunk-equal":
        result = export(vault, 9, receipt["snapshot"], target)
        assert result["new_objects"] == [] and result["new_compressed_payload_bytes"] == 0, (
            "concurrent equal immutable file was counted as a new write"
        )
        return result
    try:
        export(vault, 9, receipt["snapshot"], target)
    except ValueError as failure:
        assert str(failure) in (
            "refusing to overwrite a different immutable object",
            "different existing generation manifest",
        )
    else:
        raise AssertionError("concurrent immutable winner was overwritten")


def pack_commit_fault(base):
    game = sqlite3.connect(":memory:", isolation_level=None)
    game.execute("CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER)")
    game.execute("INSERT INTO game_character VALUES(9,10)")
    with closing(game), closing(prepare(base / "owned-commit-vault.db")) as vault:
        first = take(game, vault, 9)
        before = vault_rows(vault)
        vault.executescript("""
            CREATE TABLE owned_parent(id INTEGER PRIMARY KEY);
            CREATE TABLE owned_deferred(id INTEGER PRIMARY KEY,parent INTEGER
                REFERENCES owned_parent(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER owned_commit_fault AFTER INSERT ON snapshot
                BEGIN INSERT INTO owned_deferred VALUES(NEW.id,999); END;
        """)
        game.execute("UPDATE game_character SET gold=20")
        try:
            take(game, vault, 9)
        except sqlite3.IntegrityError as error:
            assert "FOREIGN KEY" in str(error), str(error)
        else:
            raise AssertionError("failed deferred vault commit was accepted")
        assert not vault.in_transaction, "deferred commit left the private vault transaction open"
        assert vault_rows(vault) == before
        assert not vault.execute("SELECT id FROM owned_deferred").fetchall()
        vault.execute("DROP TRIGGER owned_commit_fault")
        second = take(game, vault, 9)
        raw, digest = unpack(vault, 9, second["snapshot"])
        assert json.loads(raw.splitlines()[1])[1][1] == 20
        assert digest == second["sha256"] and first["sha256"] != digest
        assert vault.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    print("SAVE_COMMIT_PACK: true deferred foreign-key commit failed, vault rolled back, normal retry readback")


def restore_commit_fault(base):
    game = sqlite3.connect(":memory:", isolation_level=None)
    game.execute("PRAGMA foreign_keys=ON")
    game.executescript("""
        CREATE TABLE owned_gold(value INTEGER PRIMARY KEY);
        INSERT INTO owned_gold VALUES(10),(20);
        CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER
          REFERENCES owned_gold(value) DEFERRABLE INITIALLY DEFERRED);
        INSERT INTO game_character VALUES(9,10),(10,20);
    """)
    with closing(game), closing(prepare(base / "owned-restore-commit-vault.db")) as vault:
        first = take(game, vault, 9)
        with transaction(game, True):
            game.execute("UPDATE game_character SET gold=20 WHERE id=9")
            game.execute("DELETE FROM owned_gold WHERE value=10")
        current = take(game, vault, 9)
        try:
            restore(game, vault, 9, first["snapshot"], current["sha256"], True)
        except sqlite3.IntegrityError as error:
            assert "FOREIGN KEY" in str(error), str(error)
        else:
            raise AssertionError("failed deferred role restore commit was accepted")
        assert not game.in_transaction, "deferred commit left the selected-role restore transaction open"
        assert game.execute("SELECT id,gold FROM game_character ORDER BY id").fetchall() == [(9, 20), (10, 20)]
        assert (
            vault.execute(
                "SELECT sha256 FROM snapshot WHERE owner=9 ORDER BY id DESC LIMIT 1"
            ).fetchone() == (current["sha256"],)
        )
        game.execute("INSERT INTO owned_gold VALUES(10)")
        receipt = restore(game, vault, 9, first["snapshot"], current["sha256"], True)
        assert receipt["write"] and receipt["snapshot_sha256"] == first["sha256"]
        assert game.execute("SELECT id,gold FROM game_character ORDER BY id").fetchall() == [(9, 10), (10, 20)]
        assert game.execute("PRAGMA foreign_key_check").fetchall() == []
    print(
        "SAVE_COMMIT_RESTORE: true deferred commit failed, "
        "selected role rolled back, safety point and retry valid"
    )


def source_alias_boundary(base, operation):
    from common.p18_save_vault import register

    cli = argparse.ArgumentParser()
    register(cli.add_subparsers(required=True))
    def request(vault, game, action):
        args = ["save-vault", "--vault", str(vault), "--character", "9", action, "--game-db", str(game)]
        if action == "restore":
            args += ["--snapshot", "1"]
        return cli.parse_args(args)

    missing = base / "owned-missing-game-or-vault.db"
    args = request(missing, missing, operation)
    try:
        args.run(args)
    except ValueError as error:
        assert "game and private vault must differ" in str(error), str(error)
    else:
        raise AssertionError("same save-source and vault accepted")
    assert not missing.exists(), "same source and vault created a database before refusing"

    game = base / "owned-game.db"
    with closing(sqlite3.connect(game)) as g, g:
        g.execute("CREATE TABLE game_character(id INTEGER PRIMARY KEY,gold INTEGER)")
        g.execute("INSERT INTO game_character VALUES(9,10)")
    before = hashlib.sha256(game.read_bytes()).hexdigest()
    args = request(game, game, operation)
    try:
        args.run(args)
    except ValueError as error:
        assert "game and private vault must differ" in str(error), str(error)
    else:
        raise AssertionError("existing same source and vault accepted")
    assert hashlib.sha256(game.read_bytes()).hexdigest() == before
    vault = base / "owned-vault.db"
    args = request(vault, game, "snapshot")
    receipt = args.run(args)
    args = cli.parse_args(["save-vault", "--vault", str(vault), "--character", "9",
                           "verify", "--snapshot", str(receipt["snapshot"])])
    assert args.run(args)["sha256"] == receipt["sha256"]
    assert hashlib.sha256(game.read_bytes()).hexdigest() == before
    print(
        f"SAVE_SOURCE_ALIAS {operation}: no missing database created; "
        "existing untouched; distinct normal CLI readback"
    )


def main(a):
    a.out.mkdir(parents=True, exist_ok=True)
    t = perf_counter()
    proof = {
        "core": archive_case(a.out, a.server, 600),
        "upstream": older_fixture(a.out, a.existing),
        "retention": retention(a.out),
        "actual_write_faults": {mode: roll_fault(a.out, mode) for mode in ("part", "rotation", "orphan", "empty")},
        "initialization_fault": failed_prepare(a.out),
        "publication_races": {
            kind: export_publication_race(a.out, kind)
            for kind in ("chunk-conflict", "chunk-equal", "manifest-conflict")
        },
    }
    pack_commit_fault(a.out)
    restore_commit_fault(a.out)
    proof["commit_faults"] = {"pack": True, "restore": True}
    for operation in ("snapshot", "restore"):
        target = a.out / ("source-alias-" + operation)
        target.mkdir()
        source_alias_boundary(target, operation)
    proof["source_alias_boundary"] = True
    proof["core_elapsed_s"] = round(perf_counter() - t, 5)
    (a.out / "proof.json").write_text(
        json.dumps(proof, ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--server", type=Path)
    p.add_argument("--existing", type=Path)
    p.add_argument("--commit-fault", choices=("pack", "restore"))
    p.add_argument("--source-alias", choices=("snapshot", "restore"))
    a = p.parse_args()
    if a.source_alias:
        a.out.mkdir(parents=True, exist_ok=True)
        source_alias_boundary(a.out, a.source_alias)
    elif a.commit_fault:
        a.out.mkdir(parents=True, exist_ok=True)
        {"pack": pack_commit_fault, "restore": restore_commit_fault}[a.commit_fault](a.out)
    else:
        if not a.server or not a.existing:
            p.error("normal witness requires --server and --existing")
        main(a)
