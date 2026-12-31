# 【职责】为已存在的 F9 浏览器集成测试生成三个原创的极小教学数据行。
# 【入口】python tools/tests_p19/telemetry_fixture.py EMPTY_FOLDER，再用生成的 teaching.sqlite。
# 【边界】只使用教学界面约定的三个人物标识，数值、动作与几何皆为合成，不是原版掉落或 AI。
# 【复核】走正式 NPC 明表索引器：独立 SHA、完整 DBList 注册与 SQLite 完整性检查都保留。
import argparse
import hashlib
import io
import json
import os
import time
from pathlib import Path
import sys
import tarfile
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import zstandard

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import p18_npc_codex, p18_npc_rows, p18_npc_sources

TEACHING = "/Database/NpcList/Teaching/Example.xml"


def authored_rows():
    tree = ET.Element("allm")
    group = ET.SubElement(tree, "Npcs")
    for who in ("GoblinInfantry", "GoblinThrower", "Goblin"):
        npc = ET.SubElement(group, "item", type=p18_npc_rows.NORMAL)
        fields = (("Id", who), ("Rank", "NORMAL"), ("ActionListId", "Teaching"),
                  ("DefaultActionId", "TeachingIdle"), ("Sight", "9"))
        for tag, value in fields:
            ET.SubElement(npc, tag, value=value)
        shape = ET.SubElement(npc, "CollisionShape")
        ET.SubElement(shape, "Radius", value="0.3")
        ET.SubElement(shape, "Height", value="1.7")
        condition = ET.SubElement(ET.SubElement(npc, "ActionConditions"), "item", type=p18_npc_rows.BAND)
        ET.SubElement(condition, "Distance", value="4")
        option = ET.SubElement(ET.SubElement(condition, "ProbabilityTables"), "item", type=p18_npc_rows.CHOICE)
        ET.SubElement(option, "ActionId", value="TeachingSwing")
        ET.SubElement(option, "Probability", value="1")
    return ET.tostring(tree)


def sources():
    doc = ET.Element("allm")
    group = ET.SubElement(doc, "DatabaseList")
    files = {TEACHING: authored_rows()}
    for field, path in p18_npc_sources.TABLES.items():
        ET.SubElement(group, field, value=path)
        tree = ET.Element("allm")
        if field in p18_npc_sources.NATIVE:
            items = ET.SubElement(tree, p18_npc_sources.NATIVE[field])
            if field == "NpcListFilePath":
                ET.SubElement(items, "item", type="resource", value=TEACHING)
        files[path] = ET.tostring(tree)
    files[p18_npc_sources.ROOT] = ET.tostring(doc)
    return files


def write_archive(output):
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as target:
        for name, data in sorted(sources().items()):
            entry = tarfile.TarInfo(p18_npc_sources.PREFIX + name)
            entry.size = len(data)
            target.addfile(entry, io.BytesIO(data))
    archive = zstandard.ZstdCompressor().compress(content.getvalue())
    with output.open("xb") as dest:
        dest.write(archive)
    return hashlib.sha256(archive).hexdigest()


def child_output_contract(folder, case):
    """Exercise the existing owner launcher without networking or collecting child log content."""
    from unittest.mock import patch
    import p18_perf_browser as runner

    complete = folder / "owned-child-finished.txt"
    if complete.exists():
        raise FileExistsError(complete)
    common = "from pathlib import Path\nimport os, sys, threading\n"
    if case == "silent":
        # Even the unfixed operator eventually gets EOF from this owned negative control.
        source = common + """timer = threading.Timer(3, lambda: os._exit(0))
timer.daemon = True
timer.start()
sys.stdin.read()
Path('owned-child-finished.txt').write_text('stopped after EOF')
"""
    else:
        source = common + """print('Open http://127.0.0.1:38123', flush=True)
for _ in range(512):
    print('x' * 4095)
sys.stdout.flush()
Path('owned-child-finished.txt').write_text('after 2 MiB')
sys.stdin.read()
"""

    def browse(_args, url, _operator):
        assert url == "http://127.0.0.1:38123"
        deadline = time.monotonic() + 4
        while not complete.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert complete.read_text() == "after 2 MiB", "normal output stalled its child"
        return "done"

    args = [sys.executable, "-u", "-c", source]
    with patch.object(runner, "browse", browse), patch.object(runner, "WORKSHOP_READY_SECONDS", 0.4, create=True):
        if case == "busy":
            assert runner.run_workshop(SimpleNamespace(folder=folder), None, args, os.environ.copy()) == "done"
        else:
            try:
                runner.run_workshop(SimpleNamespace(folder=folder), None, args, os.environ.copy())
            except RuntimeError as failure:
                assert "timed out before local readiness" in str(failure), str(failure)
            else:
                raise AssertionError("a silent child announced a port")
            assert complete.read_text() == "stopped after EOF"
    print("OWNED_PROCESS_CONTRACT", case, "ok; no browser or real game data")


def output_contract(folder, case):
    from unittest.mock import Mock, patch
    import p18_perf_browser as runner

    fixture = Path(__file__)
    args = SimpleNamespace(folder=folder, java=fixture, jar=fixture, npc=fixture,
                           lib=folder, test_classes=folder)
    owner = Mock()
    invoked = []

    def observe(*_):
        invoked.append("entered")
        if case == "concurrent" and len(invoked) == 1:
            expect_refusal()
        return {"fresh": len(invoked)}

    def expect_refusal():
        try:
            runner.main(args)
        except FileExistsError as refused:
            assert "fresh" in str(refused), refused
        else:
            raise AssertionError("another measurement was allowed into an occupied folder")

    with patch.object(runner, "Operator", return_value=owner), patch.object(runner, "run_workshop", observe):
        if case in ("complete", "partial", "interrupted"):
            reserved = {"complete": "browser.json", "partial": "practice-ui-before-operator.json",
                        "interrupted": "browser.json.partial"}
            prior = folder / reserved[case]
            prior.write_bytes(b"previous operator's bytes")
            expect_refusal()
            assert prior.read_bytes() == b"previous operator's bytes" and not invoked
        else:
            log = folder / "standing-native.log"
            log.write_text("separate caller log")
            runner.main(args)
            assert json.loads((folder / "browser.json").read_text("utf8")) == {"fresh": 1}
            assert len(invoked) == 1 and log.read_text() == "separate caller log"
    assert not (folder / ".p18-perf-active").exists()
    print("OWNED_OUTPUT_CONTRACT", case, "ok")


def failure_contract(folder, case):
    from unittest.mock import patch
    import p18_perf_browser as runner

    child = """from pathlib import Path
import sys

print('Open http://127.0.0.1:38123', flush=True)
sys.stdin.read()
Path('owned-stopped').write_text('EOF')
"""
    observed = []
    primary = ValueError("first practice failure")
    secondary = RuntimeError("owned output reader cleanup failed")

    def observe(*_):
        observed.append(True)
        if case == "both":
            raise primary
        return "normal"

    original = runner.ReadyPort.joined

    def finish(port):
        original(port)
        raise secondary

    with patch.object(runner, "browse", observe), patch.object(runner.ReadyPort, "joined", finish):
        try:
            runner.run_workshop(SimpleNamespace(folder=folder), None, [sys.executable, "-u", "-c", child],
                                os.environ.copy())
        except Exception as actual:
            assert observed == [True] and (folder / "owned-stopped").read_text() == "EOF"
            if case == "both":
                assert actual is primary, "cleanup replaced the first observable failure"
                assert any(str(secondary) in note for note in primary.__notes__)
            else:
                assert actual is secondary, "a cleanup-only failure was discarded"
        else:
            raise AssertionError("failure was not reported")
    print("OWNED_FAILURE_CONTRACT", case, "ok")


def static_npc_snapshot(folder):
    import sqlite3
    from contextlib import closing
    from tempfile import TemporaryDirectory
    from common import p20_npc_sources

    with TemporaryDirectory(dir=folder) as private:
        root = Path(private)
        registry = ET.Element("allm")
        index = ET.SubElement(registry, "DatabaseList")
        for group, rows in (("NpcList", ["/Database/NpcList/Owned.xml"]),
                            ("NamedNpcList", []), ("ActionList", ["/Database/Action/OwnedAction.xml"])):
            ET.SubElement(index, group + "FilePath", value="/Database/" + group + ".xml")
            table = ET.Element("allm")
            entries = ET.SubElement(table, group)
            for row in rows:
                ET.SubElement(entries, "item", type="resource", value=row)
            (root / (group + ".xml")).write_bytes(ET.tostring(table))
        (root / "DBList.xml").write_bytes(ET.tostring(registry))
        path = root / "owned-static.db"
        cli = argparse.ArgumentParser()
        p20_npc_sources.command(cli.add_subparsers(required=True))
        request = cli.parse_args(["npc-static-intents", "--xml", str(root), "--database", str(path)])
        with closing(sqlite3.connect(path)) as writer:
            assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.executescript("""
                CREATE TABLE Npc(src_file TEXT,row_id INTEGER,Id TEXT,Rank TEXT,ActionListId TEXT,_parent_table TEXT);
                CREATE TABLE NamedNpc(src_file TEXT,Id TEXT,BaseNpcId TEXT,_parent_table TEXT);
                CREATE TABLE ActionInfo(src_file TEXT,Id TEXT,PlayTime TEXT,_parent_table TEXT);
                CREATE TABLE ActionCondition(src_file TEXT,row_id INTEGER,_parent_row_id TEXT,Distance TEXT,_parent_table TEXT);
                CREATE TABLE ProbabilityTable(src_file TEXT,_parent_row_id TEXT,ActionId TEXT,Probability TEXT,_parent_table TEXT);
            """)
            insert = "INSERT INTO Npc VALUES('NpcList/Owned.xml',?,?, 'NORMAL','OwnedAction',NULL)"
            writer.execute(insert, (1, "OwnedFirst"))
            writer.commit()
            assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
            assert request.run(request)["regular"]["rows"] == 1
            writer.execute(insert, (2, "OwnedSecond"))
            writer.commit()
            assert path.with_name(path.name + "-wal").stat().st_size > 0
            try:
                stale = request.run(request)
            except ValueError as error:
                assert "WAL" in str(error), str(error)
            else:
                raise AssertionError(f"accepted nonempty WAL with stale count: {stale['regular']['rows']}")
            assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        result = request.run(request)
        assert result["regular"]["rows"] == result["regular"]["distinct_ids"] == 2
        assert result["registry"] == {"NpcList": 1, "NamedNpcList": 0, "ActionList": 1}
        print(
            "STATIC_NPC_SNAPSHOT: old checkpoint one row; "
            "active committed WAL refused; stopped snapshot two rows"
        )


def main():
    cli = argparse.ArgumentParser(description="Original synthetic NPC fixture for the F9 UI regression only.")
    cli.add_argument("folder", type=Path)
    cli.add_argument("--child-output", choices=("busy", "silent"), help="check the owned F9 launcher only")
    cli.add_argument("--output-folder", choices=("complete", "partial", "interrupted", "concurrent", "fresh"))
    cli.add_argument("--preserve-failure", choices=("both", "cleanup"))
    cli.add_argument("--static-npc-snapshot", action="store_true")
    args = cli.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    if args.static_npc_snapshot:
        static_npc_snapshot(args.folder)
        return
    if args.output_folder:
        output_contract(args.folder, args.output_folder)
        return
    if args.preserve_failure:
        failure_contract(args.folder, args.preserve_failure)
        return
    if args.child_output:
        child_output_contract(args.folder, args.child_output)
        return
    archive = args.folder / "teaching-fixture.tar.zst"
    checksum = write_archive(archive)
    result = p18_npc_codex.build(SimpleNamespace(
        archive=archive, expect_archive_sha256=checksum, output=args.folder / "teaching.sqlite"))
    print(json.dumps({"source": "original_synthetic_fixture", "index": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
