"""【模块职责】用独立 XPath 逐表对照 NPC 原版字段、行动条件与 Java 实际查询结果。
【上下游】接收原始小明文包、私有派生索引与真实编译好的 Java classpath，不需运行游戏。
【不变量】只读输入、每次一份 NPC XML、无网络，校验全部登记明表而非仅挑几个截图。
【修改指南】明确区分动作选择、原始打击帧与道场教学规则。
"""

import argparse
from contextlib import closing, contextmanager
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import sqlite3
import subprocess
import tarfile
from time import monotonic
from lxml import etree

PREFIX = "Resource/Common"
CLAZZ = "org.jfzr.feature.dojo.StockNpcInspector"
RANK_TYPES = {"Apple::Sdb::Npc", "Apple::Sdb::NamedNpc"}
FIELDS = [
    "Id",
    "Rank",
    "ActionListId",
    "DefaultActionId",
    "Sight",
    "CollisionShape/Radius",
    "CollisionShape/Height",
    "BaseNpcId",
]


@contextmanager
def archive(raw):
    import zstandard

    with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as source:
            yield source


def exact_registrations(raw):
    registers = {}
    for name in ("NpcList", "NamedNpcList"):
        registers[PREFIX + "/Database/" + name + ".xml"] = name
    paths = []
    with archive(raw) as src:
        for m in src:
            if m.name in registers:
                tree = etree.fromstring(
                    src.extractfile(m).read(), etree.XMLParser(no_network=True, resolve_entities=False)
                )
                paths.extend(tree.xpath("./" + registers[m.name] + "/item[@type='resource']/@value"))
    return paths


def native_text(node, name):
    values = node.xpath("./" + name + "/@value")
    return values[0] if values else None


def expected_rows(tree):
    actors, bands, attacks = [], [], []
    for index, item in enumerate(tree.xpath("./*/item")):
        kind = item.get("type")
        if kind not in RANK_TYPES:
            continue
        v = [native_text(item, f) for f in FIELDS]
        actors.append((index, v[0], kind, *v[1:]))
        add_actions(item, index, bands, attacks)
    return actors, bands, attacks


def add_actions(item, index, bands, attacks):
    program = "Apple::StaticDatabase::Npc::ActionCondition"
    for i, cond in enumerate(item.xpath("./ActionConditions/item")):
        if cond.get("type") != program:
            continue
        bands.append((index, i, native_text(cond, "Distance")))
        children = cond.xpath("./ProbabilityTables/item")
        matches = [(j, c) for j, c in enumerate(children) if c.get("type") == program + "::ProbabilityTable"]
        attacks.extend(
            (index, i, j, native_text(c, "ActionId"), native_text(c, "Probability")) for j, c in matches
        )


def compare(db, path, data, scope):
    tree = etree.fromstring(data, etree.XMLParser(no_network=True, resolve_entities=False))
    if tree.getroottree().docinfo.doctype:
        raise ValueError("expected a standalone NPC document: " + path)
    actors, bands, attacks = expected_rows(tree)
    base = " FROM {table} WHERE source=? ORDER BY {order}"
    queries = (
        ("ord,id,kind,rank,action_list,default_action,sight,radius,height,base_id", "npc", "ord", actors),
        ("npc_ord,ord,distance", "band", "npc_ord,ord", bands),
        ("npc_ord,band_ord,ord,action_id,probability", "choice", "npc_ord,band_ord,ord", attacks),
    )
    for fields, table, order, expected in queries:
        actual = list(db.execute("SELECT " + fields + base.format(table=table, order=order), (path,)))
        if actual != expected:
            raise ValueError("XPath and production disagree: " + path + " " + table)
        scope[table] += len(actual)
    entry = db.execute(
        "SELECT bytes,sha256 FROM source WHERE path=? AND match='exact' AND parse='parsed'", (path,)
    ).fetchone()
    if entry != (len(data), hashlib.sha256(data).hexdigest()):
        raise ValueError("source byte witness differs: " + path)


def loose_path(base, native):
    parts = PurePosixPath(native).parts
    if len(parts) < 3 or parts[:2] != ("/", "Database") or ".." in parts:
        raise ValueError("expected a registered Database path: " + native)
    local = base.joinpath(*parts[2:]).resolve()
    if not local.is_relative_to(base):
        raise ValueError("NPC registration is outside selected directory: " + native)
    exact = "/Database/" + local.relative_to(base).as_posix()
    return local if exact == native and local.is_file() else None


def loose_registrations(base, group):
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    root = etree.parse(str(base / "DBList.xml"), parser)
    pointers = root.xpath("./DatabaseList/" + group + "FilePath/@value")
    if pointers != ["/Database/" + group + ".xml"]:
        raise ValueError("DBList must select exactly one " + group)
    tree = etree.parse(str(base / (group + ".xml")), parser)
    return set(tree.xpath("./" + group + "/item[@type='resource']/@value"))


def sample_java(args, directory=None):
    prefix = [str(args.java), "-cp", args.classpath, CLAZZ, str(args.index), args.index_sha256]
    call = subprocess.run(
        prefix + ["Goblin", "GoblinInfantry", "GoblinThrower"], capture_output=True, text=True, check=True
    )
    result = json.loads(call.stdout)
    registered = set()
    if directory is not None:
        registered = {name.partition("|")[0] for name in loose_registrations(directory, "ActionList")}
    for actor, dist in zip(result, ["5.5", "2.8", "8"], strict=True):
        if len(actor["options"]) != 1 or actor["options"][0]["distance"] != dist:
            raise ValueError("native NPC decision distance differs: " + actor["id"])
        if actor["options"][0]["probability"] != "1" or actor["sight"] != "15":
            raise ValueError("native NPC options or sight differ: " + actor["id"])
        if (actor["radius"], actor["height"], actor["verified_damage_windows"]) != ("0.4", "0.5", []):
            raise ValueError("native NPC dimensions or evidence scope differ: " + actor["id"])
        refs = actor["action_file_registrations"]
        if len(refs) != 1:
            raise ValueError("expected one original action file registration: " + actor["id"])
        path = refs[0]["path"]
        if directory is not None and path not in registered:
            raise ValueError("action reference is absent from the original registry: " + path)
        expected = directory is not None and loose_path(directory, path) is not None
        if refs[0]["loose_exact"] != expected:
            raise ValueError("action file availability differs: " + path)
    duplicate = subprocess.run(prefix + ["RgRd05_St15_Ice"], capture_output=True, text=True)
    if not duplicate.returncode or "ambiguous native NPC" not in duplicate.stderr:
        raise ValueError("native reader silently chose an ambiguous NPC")
    return result


def compare_loose(db, base, counts):
    expected = loose_registrations(base, "NpcList") | loose_registrations(base, "NamedNpcList")
    indexed = {row[0] for row in db.execute("SELECT path FROM source")}
    if not expected or indexed != expected:
        raise ValueError("published NPC source set differs from the two original registries")
    for name in sorted(expected):
        path = loose_path(base, name)
        if path is None:
            raise ValueError("registered NPC source is missing or differs in case: " + name)
        compare(db, name, path.read_bytes(), counts)
    return len(expected)


def compare_archive(db, args, counts):
    raw = args.archive.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.archive_sha256:
        raise ValueError("archive differs from the independent SHA-256")
    paths = set(exact_registrations(raw))
    expected = len(paths)
    with archive(raw) as src:
        for row in src:
            path = row.name.removeprefix(PREFIX)
            if path in paths:
                compare(db, path, src.extractfile(row).read(), counts)
                paths.remove(path)
    if paths:
        raise ValueError("a registered original test source was absent")
    return expected


def proof(args):
    start = monotonic()
    directory = args.database_dir.resolve(strict=True) if args.database_dir is not None else None
    counts = {"npc": 0, "band": 0, "choice": 0}
    with closing(sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        exact = compare_loose(db, directory, counts) if directory is not None else compare_archive(db, args, counts)
    result = {
        "independent_exact_sources": exact,
        "rows_equal_in_native_order": counts,
        "actual_java_profiles": sample_java(args, directory),
        "ambiguous_duplicate_rejected": True,
        "live_combat_or_physical_device": False,
    }
    result["wall_seconds"] = round(monotonic() - start, 3)
    return result


def main():
    ap = argparse.ArgumentParser()
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--database-dir", type=Path)
    ap.add_argument("--archive-sha256")
    for k in ("java", "index", "output"):
        ap.add_argument("--" + k, type=Path, required=True)
    for k in ("classpath", "index-sha256"):
        ap.add_argument("--" + k, required=True)
    args = ap.parse_args()
    if (args.archive is not None) != (args.archive_sha256 is not None):
        ap.error("--archive and --archive-sha256 must be supplied together")
    result = proof(args)
    with args.output.open("x", encoding="utf8") as f:
        f.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "actual_java_profiles"}))


if __name__ == "__main__":
    main()
