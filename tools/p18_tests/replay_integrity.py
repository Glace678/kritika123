"""【模块职责】验证自有 KD2 私有录像库的元数据与存储字节一致性。
【上下游】使用现有八帧自有小录像和独立新 SQLite；回归被正常录像烟测入口调用。
【不变量】故障写入不能报告成功；重试与提取保持原 KD2 字节，收藏和时间不被重复登记修改。
【修改指南】仅针对合成私有测试数据注入 SQLite 变更；不接触玩家库。
"""

from contextlib import closing
import sqlite3

from common import p18_replay_library as lib
from common.p18_replay_reader import digest


def execute(database, sql, params=()):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(sql, params)


def must_reject(action, error, message):
    try:
        action()
    except error as failure:
        assert message in str(failure), str(failure)
    else:
        raise AssertionError("inconsistent private replay reported success")


def insert_fault(folder, mode):
    db = folder / (mode + ".sqlite")
    source = folder / "eight.kd2"
    expected = digest(source)
    lib.init(db)
    lib.add(db, "stable", source, expected, 5)
    before = lib.catalogue(db)
    change = {
        "insert-frames": "frames=frames+1",
        "insert-source": "source='rewritten'",
        "insert-time": "finished_ms=finished_ms+1",
    }[mode]
    execute(db, "CREATE TRIGGER changed_replay AFTER INSERT ON p18_match_replays "
        "WHEN NEW.match_id='new' BEGIN UPDATE p18_match_replays SET "
        + change + " WHERE match_id='new'; END")
    must_reject(lambda: lib.add(db, "new", source, expected, 6), sqlite3.IntegrityError, "replay")
    assert lib.catalogue(db) == before
    execute(db, "DROP TRIGGER changed_replay")
    assert lib.add(db, "new", source, expected, 6)["inserted"]
    output = folder / (mode + ".kd2")
    lib.extract(db, "new", output)
    assert output.read_bytes() == source.read_bytes()
    return {"rollback": True, "retry_and_exact_export": True}


def existing_fault(folder, mode):
    db = folder / (mode + ".sqlite")
    source = folder / "eight.kd2"
    expected = digest(source)
    lib.init(db)
    lib.add(db, "existing", source, expected, 5)
    lib.pin(db, "existing")
    original = lib.catalogue(db)
    corruption = {
        "duplicate-frames": "frames=frames+1",
        "duplicate-payload": "kd2=zeroblob(length(kd2))",
        "export-extra-byte": "kd2=CAST(kd2 || X'80' AS BLOB)",
    }[mode]
    execute(db, "UPDATE p18_match_replays SET " + corruption + " WHERE match_id='existing'")
    before = lib.catalogue(db)
    output = folder / (mode + ".kd2")
    if mode == "export-extra-byte":
        must_reject(lambda: lib.extract(db, "existing", output), ValueError, "replay length")
        assert not output.exists()
    else:
        must_reject(lambda: lib.add(db, "existing", source, expected, 99), sqlite3.IntegrityError, "replay")
    assert lib.catalogue(db) == before
    execute(db, "UPDATE p18_match_replays SET frames=?,kd2=? WHERE match_id='existing'",
        (original[0]["frames"], source.read_bytes()))
    assert not lib.add(db, "existing", source, expected, 99)["inserted"]
    assert lib.catalogue(db) == original
    lib.extract(db, "existing", output)
    assert output.read_bytes() == source.read_bytes()
    return {"corruption_rejected": True, "duplicate_unchanged": True, "exact_export": True}


def full_integrity_faults(folder):
    results = {mode: insert_fault(folder, mode) for mode in ("insert-frames", "insert-source", "insert-time")}
    for mode in ("duplicate-frames", "duplicate-payload", "export-extra-byte"):
        results[mode] = existing_fault(folder, mode)
    return results
