# 【模块职责】生成仅供离线预热器读取的双层 SDB，保持原表结构、字节序、任务条件和未知资源；绝不安装。
# 【上游入口与下游输出】输入离线导出及原索引；生成隔离 preview/Preload.db、later/Preload.db，以及逐行往返摘要。
# 【线程模型与不变量】只接受不存在的新目录。必须从两份新库重读并恢复原行 SHA；不存在完整清单时禁止消费。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 test_zenith_preload.py 和 compile / verify / sector。不可替换原库或把直连去重当作帧零实测。

import argparse
import json
import os
from pathlib import Path

from combat_feel_install import atomic_write
from zenith_preload_graph import catalog, graph_bytes
from zenith_preload_sdb import decode_stage, encode_stage, joined, require, split_by_entry, stage_hash
from zenith_preload_sdb import verify_class
from zenith_preload_store import CLASSES, IDLE, PRELOAD, STAGES, add, by_key, fresh, index_data, reader
from zenith_preload_store import rows, sha, signature

HEAD = "preview/Preload.db"
TAIL = "later/Preload.db"
READY = "preload-check.json"


def bindings(source, stages, inventory):
    result = {"source": sha(source), "stages": sha(stages)}
    if inventory:
        result["inventory"] = sha(inventory)
    return result


def copy_unmodified(source, head):
    for table in (CLASSES, IDLE):
        for key, blob in rows(source, table):
            if table == CLASSES:
                verify_class(blob)
            add(head, table, key, blob)


def split_rows(source, head, tail, identities):
    copy_unmodified(source, head)
    for key, blob in rows(source, STAGES):
        require(key in identities, "unmatched stage key")
        start = identities[key][2]
        sectors = decode_stage(blob)
        require(encode_stage(sectors) == blob, "original row is not reproducible")
        now, later = split_by_entry(sectors, start)
        add(head, STAGES, key, encode_stage(now))
        add(tail, STAGES, key, encode_stage(later))


def produce(source, target, ids):
    target.mkdir(mode=0o700)
    (target / HEAD).parent.mkdir(mode=0o700)
    (target / TAIL).parent.mkdir(mode=0o700)
    with reader(source, PRELOAD) as db, fresh(target / HEAD, PRELOAD) as head:
        with fresh(target / TAIL, (STAGES,)) as tail:
            split_rows(db, head, tail, ids)


def verify_unmodified(db, head, table):
    entries = []
    for key, blob in rows(db, table):
        require(by_key(head, table, key) == blob, "non-stage content changed")
        if table == CLASSES:
            verify_class(blob)
        entries.append(signature(key, blob))
    require(sum(1 for _ in rows(head, table)) == len(entries), "non-stage count changed")
    return entries


def checked_stage(rows_pair, key, identity, blob, sizes):
    kind, name, start = identity
    a = by_key(rows_pair[0], STAGES, key)
    b = by_key(rows_pair[1], STAGES, key)
    sectors = joined(decode_stage(a), decode_stage(b), start)
    require(encode_stage(sectors) == blob, "restored stage bytes differ")
    entry = [s.name for s in sectors].index(start)
    item = {
        "id": name, "kind": kind, "entry": start, "entry_index": entry,
        "sectors": len(sectors), "quests": sum(len(s.quests) for s in sectors),
        "original": signature(key, blob), "preview": signature(key, a), "later": signature(key, b),
    }
    if sizes:
        item.update(graph_bytes(sectors, start, sizes))
    return item


def audit_rows(db, head, tail, ids, sizes):
    items = []
    used = set()
    for key, blob in rows(db, STAGES):
        require(key in ids, "unmatched stage key")
        items.append(checked_stage((head, tail), key, ids[key], blob, sizes))
        used.add(key)
    for store in (head, tail):
        require(len(items) == sum(1 for _ in rows(store, STAGES)), "extra rows")
    return {
        "classes": verify_unmodified(db, head, CLASSES),
        "idle_opaque": verify_unmodified(db, head, IDLE),
        "index_without_preload": sorted(ids[key][1] for key in ids.keys() - used),
        "stages": items,
    }


def validate(source, stages, target, inventory, before):
    ids = index_data(stages)
    sizes = {}
    if inventory:
        sizes = catalog(inventory)
    with reader(source, PRELOAD) as db, reader(target / HEAD, PRELOAD) as head:
        with reader(target / TAIL, (STAGES,)) as tail:
            report = audit_rows(db, head, tail, ids, sizes)
    require(before == bindings(source, stages, inventory), "original changed during audit")
    report["preview_sha256"] = sha(target / HEAD)
    report["later_sha256"] = sha(target / TAIL)
    report["inputs"] = before
    report["scope"] = "offline sector data only; no visibility, child assets, HUD, avatar or frame time"
    return report


def compile_layers(source, stages, target, inventory=None):
    before = bindings(source, stages, inventory)
    produce(source, target, index_data(stages))
    report = validate(source, stages, target, inventory, before)
    manifest = json.dumps(report, indent=2, ensure_ascii=False)
    atomic_write(target / READY, manifest.replace("\n", os.linesep).encode("utf-8"))
    return report


def verify_layers(source, stages, target, inventory=None):
    manifest = json.loads((target / READY).read_bytes())
    report = validate(source, stages, target, inventory, manifest["inputs"])
    require(report == manifest, "stored report does not match restored records")
    return report


def resolve_sector(target, name, sector):
    manifest = json.loads((target / READY).read_bytes())
    key = stage_hash(name)
    matches = [s for s in manifest["stages"] if s["id"] == name]
    require(len(matches) == 1, "unknown stage")
    row = matches[0]
    layer, filename, tables = "later", TAIL, (STAGES,)
    if row["entry"] == sector:
        layer, filename, tables = "preview", HEAD, PRELOAD
    with reader(target / filename, tables) as db:
        blob = by_key(db, STAGES, key)
    require(signature(key, blob) == row[layer], "stored row integrity")
    exact = [s for s in decode_stage(blob) if s.name == sector]
    require(len(exact) == 1, "unknown sector")
    return exact[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    for operation in ("compile", "verify"):
        p = sub.add_parser(operation)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--stages", type=Path, required=True)
        p.add_argument("--inventory", type=Path)
        p.add_argument("--preview-out", type=Path, required=True)
    p = sub.add_parser("sector")
    p.add_argument("--preview-out", type=Path, required=True)
    p.add_argument("--stage", required=True)
    p.add_argument("--sector", required=True)
    args = ap.parse_args()
    if args.command == "sector":
        section = resolve_sector(args.preview_out, args.stage, args.sector)
        print(json.dumps({"resources": sum(1 for _ in section.resources()), "quests": len(section.quests)}))
        return
    action = compile_layers
    if args.command == "verify":
        action = verify_layers
    report = action(args.source, args.stages, args.preview_out, args.inventory)
    print(json.dumps({"records": len(report["stages"]), "scope": report["scope"]}))


if __name__ == "__main__":
    main()
