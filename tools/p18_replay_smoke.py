"""【模块职责】对 Java 生成的新录像做独立跨语言还原、冷跳转和隔离收藏轮换验证。
【上下游】两种明确来源的自有 KD2、生成时观察指纹和新目录；只保存汇总。
【不变量】四人五分钟是可复现负载，不是四人原版团本；道场是 20 Hz、未测字段保持空。
【修改指南】分开压缩体积、冷跳转和整段遍历用时；台式云 CPU 不能证明老手机性能。
"""

import argparse
import hashlib
import json
from pathlib import Path
from fractions import Fraction
from statistics import median
import struct
import sqlite3
from unittest.mock import patch
from time import perf_counter
from types import SimpleNamespace
import re
from common.p18_replay_director import analyse
from common.p18_replay_film import camera_basis, project, scene_commands
from common.p18_replay_reader import Replay, digest, UNKNOWN
from common import p18_replay_library as lib
from p18_tests.replay_integrity import full_integrity_faults


def fixture(folder):
    p = folder / "squad.kd2"
    source = (folder / "fixture-source.sha256").read_text().strip()
    with Replay(p, digest(p)) as r:
        assert (r.frames, r.rate, r.actors, len(r.entries)) == (9000, 30, 4, 60)
        measured = hashlib.sha256()
        for i in range(r.frames):
            for actor in r.frame(i):
                measured.update(struct.pack(">11i", *actor))
        assert measured.hexdigest() == source
        cold = []
        for tick in (0, 149, 150, 1376, 4499, 4521, 7371, 8999):
            r.cache.clear()
            start = perf_counter()
            sample = r.frame(tick)
            ms = (perf_counter() - start) * 1000
            cold.append([tick, round(ms, 4), len(sample)])
        return dict(
            r.metadata(),
            canonical_int32_sha256=source,
            checked_integers=9000 * 4 * 11,
            cold_seek_ms=cold,
            median_cold_seek_ms=round(median(x[1] for x in cold), 4),
            max_cold_seek_ms=max(x[1] for x in cold),
        )


def dojo(folder):
    p = folder / "dojo.kd2"
    src = (folder / "dojo-source.sha256").read_text().strip()
    with Replay(p, digest(p)) as r:
        assert (r.frames, r.rate, r.actors, len(r.entries)) == (160, 20, 2, 2)
        h = hashlib.sha256()
        damage, guard, warnings = 0, 0, 0
        for i in range(r.frames):
            vals = r.frame(i)
            for a in vals:
                h.update(struct.pack(">4i", a[0], a[1], a[2], a[5]))
                assert all(a[q] == UNKNOWN for q in (3, 4, 6, 7, 10))
            damage += int(vals[0][8] > 0)
            guard += int(bool(vals[0][9] & 1))
            warnings += int(bool(vals[1][9] & 4))
        assert h.hexdigest() == src and guard > 0 and damage > 0 and warnings > 0
        return dict(
            r.metadata(),
            canonical_position_hp_sha256=src,
            unknown_channels=[3, 4, 6, 7, 10],
            player_damage_frames=damage,
            player_guard_frames=guard,
            npc_warning_frames=warnings,
        )


def failed_library_creation(path):
    connect = sqlite3.connect

    def refuse_new_index(*args, **kwargs):
        db = connect(*args, **kwargs)
        def authorize(action, name, *unused):
            if action == sqlite3.SQLITE_CREATE_INDEX and name == "replay_recent":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(authorize)
        return db

    with patch.object(sqlite3, "connect", refuse_new_index):
        try:
            lib.init(path)
        except sqlite3.DatabaseError as failure:
            assert failure.sqlite_errorcode == sqlite3.SQLITE_AUTH
        else:
            raise AssertionError("failed SQLite index was reported as a ready replay library")
    assert not path.exists(), "failed initialization kept its incomplete private library"
    lib.init(path)
    assert lib.catalogue(path) == []


def export_while_unpinning(database, small):
    """Finish an already-selected export while the other window commits normal 50-game rotation."""
    from contextlib import closing

    with closing(sqlite3.connect(database)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    connect = sqlite3.connect
    committed = []

    class Reader(sqlite3.Connection):
        def blobopen(self, table, column, row, /, *, readonly=False, name="main"):
            if table == lib.TABLE and column == "kd2" and readonly:
                committed.append(lib.pin(database, "s00", False))
            return super().blobopen(table, column, row, readonly=readonly, name=name)

    def open_at_read(*args, **kwargs):
        if str(args[0]).endswith("?mode=ro"):
            kwargs["factory"] = Reader
        return connect(*args, **kwargs)

    output = small.parent / "selected-before-unpin.kd2"
    with patch.object(sqlite3, "connect", open_at_read):
        receipt = lib.extract(database, "s00", output)
    assert committed == [{"match_id": "s00", "pinned": False}]
    assert receipt["sha256"] == digest(small) == digest(output)
    assert receipt["bytes"] == small.stat().st_size


def verify_unpin_window(database, small):
    before = lib.catalogue(database)
    assert len(before) == 51 and sum(row["pinned"] for row in before) == 1
    export_while_unpinning(database, small)
    after = lib.catalogue(database)
    expected = {f"s{number:02}" for number in range(2, 52)}
    assert {row["match_id"] for row in after} == expected, "unpin did not enforce the most recent 50"
    assert not any(row["pinned"] for row in after) and small.is_file()
    lib.pin(database, "s50", True)
    lib.pin(database, "s50", False)
    assert lib.catalogue(database) == after, "a recent unpin changed retention order"


def public_replay_list(database):
    import subprocess
    import sys

    executable = Path(__file__).with_name("kritika_ctl.py")
    process = subprocess.run(
        [sys.executable, "-B", str(executable), "replay", "list", "--library", str(database)],
        capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == lib.catalogue(database)


def partial_observations():
    def track(x, dealt):
        return (x, 0, x, UNKNOWN, UNKNOWN, 100, UNKNOWN, UNKNOWN, 0, 0, dealt)

    rows = [
        (track(UNKNOWN, outgoing), track(position, other))
        for outgoing, position, other in [
            (7, UNKNOWN, UNKNOWN), (UNKNOWN, 900000, UNKNOWN),
            (0, 900000, 3), (0, 900000, UNKNOWN), (11, 900000, UNKNOWN),
        ]
    ]
    return SimpleNamespace(frames=len(rows), actors=2, rate=2, source="controlled_fixture", frame=rows.__getitem__)


def partial_damage():
    report = analyse(partial_observations())
    values = [second["dps"] for second in report["seconds"]]
    assert values == [[None, None], [0.0, None], [22.0, None]], values
    assert report["observed_damage_dealt"] and report["damage_markers_total"] == 3
    return values


def partial_camera():
    records = partial_observations()
    result = {}
    for name, tick in [("unknown_at_mark", 0), ("other_actor_at_mark", 1)]:
        mark = {"tick": tick, "track": 0}
        script = "".join(scene_commands(records, 0, mark, 1, 320, 180))
        actor_labels = [line for line in script.splitlines() if line.endswith("&}2")]
        points = [re.search(r"\\pos\((-?\d+),(-?\d+)\)", line).groups() for line in actor_labels]
        assert len(points) == 30 and all(0 < int(x) < 320 and 0 < int(y) < 180 for x, y in points), points[:2]
        result[name] = [len(points), points[0]]
    return result


def translated_elevations():
    """The same four-person encounter upstairs, downstairs and at map zero must frame identically."""
    def actors(tick, offset):
        return tuple((1000 * i, offset + i * 1250 + tick * 10, -500 * i,
                      0, 0, 100, 0, 0, 0, 0, 0) for i in range(4))

    def render(offset):
        rec = SimpleNamespace(frames=30, rate=30, source="controlled_fixture", frame=lambda t: actors(t, offset))
        return tuple(scene_commands(rec, 0, {"tick": 15, "track": 2}, 1, 320, 180))

    center = render(0)
    for floor in (-78000, 187000):
        assert render(floor) == center, "the same combat moved off screen on an elevated floor"
    # Keep genuine relative height when both observations exist; don't invent a floor when either is unknown.
    origin = (2000, 187000, -1000)
    upper = project((2000, 188000, -1000), origin, camera_basis(0), 320, 180, 20)
    level = project(origin, origin, camera_basis(0), 320, 180, 20)
    assert upper[0] == level[0] and abs(level[1] - upper[1] - 4.8) < 1e-8
    assert project((2000, UNKNOWN, -1000), origin, camera_basis(0), 320, 180, 20) == level
    assert project(origin, (2000, UNKNOWN, -1000), camera_basis(0), 320, 180, 20) == level
    return {"checked_floor_offsets_milli": [-78000, 0, 187000], "tracks": 4, "pictures": 60}


def film_clock():
    """Every native 60 Hz presentation must see this frame, never a rounded later caption."""
    rates = (15, 20, 24, 30, 45, 60, 90, 120)
    origins = ((0, 1), (3, 8), (37, 30))
    timing_errors = tick_errors = checked = 0
    actor = ((UNKNOWN,) * 11,)

    def centiseconds(text):
        hours, minutes, remainder = text.split(":")
        seconds, hundredths = remainder.split(".")
        return int(hours) * 360000 + int(minutes) * 6000 + int(seconds) * 100 + int(hundredths)

    for rate in rates:
        record = SimpleNamespace(frames=9000, rate=rate, source="controlled_fixture", frame=lambda tick: actor)
        for numerator, denominator in origins:
            start = Fraction(numerator, denominator)
            commands = scene_commands(record, start, {"tick": 0, "track": 0}, 9, 320, 180)
            captions = [line for line in commands if "SOURCE FRAME " in line]
            assert len(captions) == 540
            for frame, line in enumerate(captions):
                head, tail = line.split("SOURCE FRAME ", 1)
                begin, end = [centiseconds(text) for text in head.split(",")[1:3]]
                present = frame * 100
                timing_errors += not (begin * 60 <= present < end * 60)
                expected = ((60 * numerator + frame * denominator) * rate) // (60 * denominator)
                tick_errors += int(tail.split()[0]) != expected
                checked += 1
    actual = {"frames": checked, "source_tick_errors": tick_errors, "presentation_errors": timing_errors}
    print("REPLAY_CLOCK", json.dumps(actual))
    assert checked == 12960 and not timing_errors and not tick_errors, actual
    return actual


def selected_file_metadata(folder):
    """A second ordinary writer must not make the open report mix two file sizes."""
    source = folder / "eight.kd2"
    chosen = folder / "opened-selection.kd2"
    with source.open("rb") as original, chosen.open("xb") as copied:
        copied.write(original.read())
    expected = digest(chosen)
    with Replay(chosen, expected) as session:
        before = session.metadata()
        with chosen.open("ab") as other:
            other.write(b"another writer started saving")
        after = session.metadata()
        assert after == before and after["bytes"] < chosen.stat().st_size
        assert session.frame(0) and after["sha256"] == expected
    try:
        with Replay(chosen, expected):
            raise AssertionError("a different reopened selection accepted the older digest")
    except ValueError as changed:
        assert "SHA-256 differs" in str(changed)
    return {"verified_bytes": before["bytes"], "later_path_bytes": chosen.stat().st_size}


def expect_rotation_failure(action, database, before):
    try:
        action()
    except sqlite3.IntegrityError as failure:
        assert str(failure) in (
            "replay pin was not stored",
            "replay rotation did not retain exactly the newest window",
        )
    else:
        raise AssertionError("incomplete replay rotation reported success")
    assert lib.catalogue(database) == before, "partial private archive was committed"


def rotation_fault(folder, mode):
    from contextlib import closing

    database = folder / (mode + "-rotation.sqlite")
    small = folder / "eight.kd2"
    expected = digest(small)
    lib.init(database)
    for i in range(50):
        lib.add(database, f"t{i:02}", small, expected, i)
    if mode == "unpin":
        lib.pin(database, "t00")
        lib.add(database, "t50", small, expected, 50)
    before = lib.catalogue(database)
    with closing(sqlite3.connect(database)) as writer, writer:
        if mode == "pin-rewrite":
            writer.execute("""
                CREATE TRIGGER stop_rotation AFTER UPDATE OF pinned ON p18_match_replays
                WHEN NEW.match_id='t00' AND NEW.pinned=1
                BEGIN UPDATE p18_match_replays SET pinned=0 WHERE match_id='t00'; END
                """)
        else:
            writer.execute("""
                CREATE TRIGGER stop_rotation BEFORE DELETE ON p18_match_replays WHEN OLD.match_id='t00'
                BEGIN SELECT RAISE(IGNORE); END
                """)
    if mode == "import":
        def action():
            return lib.add(database, "t50", small, expected, 50)
    else:
        def action():
            return lib.pin(database, "t00", mode == "pin-rewrite")
    expect_rotation_failure(action, database, before)
    with closing(sqlite3.connect(database)) as writer, writer:
        writer.execute("DROP TRIGGER stop_rotation")
    action()
    after = lib.catalogue(database)
    if mode == "pin-rewrite":
        assert {r["match_id"] for r in after} == {f"t{i:02}" for i in range(50)}
        assert next(r for r in after if r["match_id"] == "t00")["pinned"] == 1
    else:
        assert {r["match_id"] for r in after} == {f"t{i:02}" for i in range(1, 51)}
        assert not any(r["pinned"] for r in after)
    output = folder / (mode + "-rotation-export.kd2")
    lib.extract(database, "t49", output)
    assert digest(output) == expected == digest(small)
    return {"rollback": True, "retry_rows": len(after), "replay_sha256": expected}


def history(folder):
    d = folder / "history.sqlite"
    lib.init(d)
    small = folder / "eight.kd2"
    expected = digest(small)
    lib.add(d, "s00", small, expected, 0)
    lib.pin(d, "s00", True)
    for i in range(1, 52):
        lib.add(d, f"s{i:02}", small, expected, i)
    entries = lib.catalogue(d)
    ids = {r["match_id"] for r in entries}
    assert len(entries) == 51 and "s00" in ids and "s01" not in ids and "s51" in ids
    replay = lib.add(d, "s51", small, expected, 99)
    assert not replay["inserted"] and lib.catalogue(d) == entries
    output = folder / "exported.kd2"
    receipt = lib.extract(d, "s00", output)
    assert small.read_bytes() == output.read_bytes()
    verify_unpin_window(d, small)
    public_replay_list(d)
    failed_library_creation(folder / "failed-then-repaired.sqlite")
    return {
        "inserted": 52,
        "retained": len(entries),
        "pinned_retained": 1,
        "recent_unpinned": 50,
        "oldest_unpinned_removed": "s01",
        "immediate_unpin_window": 50,
        "selected_export_survived_concurrent_unpin": True,
        "failed_creation_repaired": True,
        "original_source_retained": small.is_file(),
        "duplicate_changed_history": False,
        "export_sha256": receipt["sha256"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--folder", required=True, type=Path)
    p.add_argument("--evidence", required=True, type=Path)
    a = p.parse_args()
    start = perf_counter()
    data = {
        "controlled_four_track": fixture(a.folder),
        "actual_dojo_owner": dojo(a.folder),
        "private_history": history(a.folder),
        "integrity_faults": full_integrity_faults(a.folder),
        "rotation_faults": {mode: rotation_fault(a.folder, mode) for mode in ("import", "unpin", "pin-rewrite")},
        "opened_selection": selected_file_metadata(a.folder),
        "partial_damage": partial_damage(),
        "unknown_focus": partial_camera(),
        "export_60hz_clock": film_clock(),
        "observed_floor": translated_elevations(),
        "production_raid_or_arena_recorded": False,
    }
    data["reader_library_smoke_seconds"] = round(perf_counter() - start, 3)
    with a.evidence.open("x") as out:
        out.write(json.dumps(data, indent=2) + "\n")
    print(json.dumps(data))
