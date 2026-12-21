"""【模块职责】用独立 XPath 逐表对照 NPC 原版字段、行动条件与 Java 实际查询结果。
【上下游】接收原始小明文包、私有派生索引与真实编译好的 Java classpath，不需运行游戏。
【不变量】只读输入、每次一份 NPC XML、无网络，校验全部登记明表而非仅挑几个截图。
【修改指南】明确区分动作选择、原始打击帧与道场教学规则。
"""

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tarfile
from time import monotonic
from lxml import etree
import zstandard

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
    assert not tree.getroottree().docinfo.doctype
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


def sample_java(args):
    prefix = [str(args.java), "-cp", args.classpath, CLAZZ, str(args.index), args.index_sha256]
    call = subprocess.run(
        prefix + ["Goblin", "GoblinInfantry", "GoblinThrower"], capture_output=True, text=True, check=True
    )
    result = json.loads(call.stdout)
    for actor, dist in zip(result, ["5.5", "2.8", "8"], strict=True):
        assert len(actor["options"]) == 1 and actor["options"][0]["distance"] == dist
        assert actor["options"][0]["probability"] == "1" and actor["sight"] == "15"
        assert (
            actor["radius"] == "0.4" and actor["height"] == "0.5" and actor["verified_damage_windows"] == []
        )
        assert [x["loose_exact"] for x in actor["action_file_registrations"]] == [False]
    duplicate = subprocess.run(prefix + ["RgRd05_St15_Ice"], capture_output=True, text=True)
    assert duplicate.returncode and "ambiguous native NPC" in duplicate.stderr
    return result


def proof(args):
    start = monotonic()
    raw = args.archive.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == args.archive_sha256
    paths = set(exact_registrations(raw))
    expected = set(paths)
    counts = {"npc": 0, "band": 0, "choice": 0}
    with sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db, archive(raw) as src:
        for row in src:
            path = row.name.removeprefix(PREFIX)
            if path in paths:
                compare(db, path, src.extractfile(row).read(), counts)
                paths.remove(path)
    if paths:
        raise ValueError("a registered original test source was absent")
    result = {
        "independent_exact_sources": len(expected),
        "rows_equal_in_native_order": counts,
        "actual_java_profiles": sample_java(args),
        "ambiguous_duplicate_rejected": True,
        "live_combat_or_physical_device": False,
    }
    result["wall_seconds"] = round(monotonic() - start, 3)
    return result


def main():
    ap = argparse.ArgumentParser()
    for k in ("java", "index", "archive", "output"):
        ap.add_argument("--" + k, type=Path, required=True)
    for k in ("classpath", "index-sha256", "archive-sha256"):
        ap.add_argument("--" + k, required=True)
    args = ap.parse_args()
    result = proof(args)
    with args.output.open("x", encoding="utf8") as f:
        f.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "actual_java_profiles"}))


if __name__ == "__main__":
    main()
