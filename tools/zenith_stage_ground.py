# 【模块职责】把服务端逐行认证的关卡、原件清单和本地高度包按摘要连接，输出只读相机选择索引。
# 【上游入口与下游输出】上游为 StageList、NpcList 和构建者钉住的三份本地清单；下游为相机、摄影轨道和练习回放。
# 【线程模型与不变量】单线程冷构建；路径指纹、原图字节摘要和高度包摘要不可互换。禁止缺图回退或按文件名猜图。
# 【安全修改指南（供人类与轻量 AI 阅读）】先运行 test_zenith_stage_ground.py，再用实际装机清单构建。仅证明地面高度，不含动态物体和水体。

import argparse
import hashlib
import json
from os import fstat
from pathlib import Path
import re
import sqlite3
import sys

from zenith_preload_graph import ROOT, resource_key
from zenith_preload_ground import GroundKey
from zenith_preload_schedule import token
from zenith_preload_sdb import require, stage_identity
from zenith_preload_store import INDEX, reader, rows, sha, single_file


VERSION = "stage-ground-v1"
LIMIT = 16 * 1024 * 1024


def unique(items):
    out = {}
    for key, value in items:
        require(key not in out, "repeated object key in evidence")
        out[key] = value
    return out


def pinned(path, expected):
    require(path.is_file() and not path.is_symlink(), "regular file required")
    with path.open("rb") as source:
        size = fstat(source.fileno()).st_size
        require(size <= LIMIT, "bad index size or checksum")
        data = source.read(size + 1)
    require(len(data) == size and hashlib.sha256(data).hexdigest() == expected, "bad index size or checksum")
    document = json.loads(data, object_pairs_hook=unique)
    require(type(document) is dict, "expected an object")
    return document


def logical_name(path):
    name = resource_key(path).removeprefix(ROOT)
    require(name.startswith("maps/") and name.endswith(".exportedmap"), "not a map path")
    require(all(part not in ("", ".", "..") for part in name.split("/")), "noncanonical map path")
    return name


def map_catalog(path, expected):
    require(path.is_file() and not path.is_symlink(), "missing inventory")
    digest = hashlib.sha256()
    entries = {}
    with path.open("rb") as stream:
        for sequence, line in enumerate(iter(lambda: stream.readline(16385), b"")):
            require(sequence < 500000 and len(line) <= 16384, "unexpected inventory size")
            digest.update(line)
            row = json.loads(line, object_pairs_hook=unique)
            full = resource_key(row["path"])
            if not full.startswith(ROOT + "maps/") or not full.endswith(".exportedmap"):
                continue
            key = token(logical_name(full))
            require(key not in entries and row["roundtrip"] is True, "ambiguous or nonreversible map")
            entries[key] = row
    require(entries and digest.hexdigest() == expected, "wrong inventory")
    return entries


def check_packet(folder, identity, original):
    raw, digest = identity.split(":")
    require(original["sha256"] == raw, "map bytes not from pinned inventory")
    values, source = GroundKey(folder, identity).load()
    require(source == raw and list(values[1:]) == original["grid"], "wrong grid")
    return digest


def link_maps(cache, entries, want):
    inventory = pinned(cache / "ground.json", want)
    keyed = {}
    for path, identity in inventory["keys"].items():
        key = token(logical_name(path))
        require(key not in keyed and key in entries, "duplicate or foreign map")
        original = entries[key]
        actual = check_packet(cache, identity, original)
        metadata = inventory["catalog"][original["sha256"]]
        require(actual == metadata["payload_sha256"], "different ground sample bytes")
        require(metadata["grid"] == original["grid"], "wrong ground catalog")
        keyed[key] = identity
    require(keyed, "empty height pack")
    return keyed


def stage_rows(db, handoff, keys):
    stages = {}
    for key, blob in rows(db, INDEX):
        _, name, start = stage_identity(key, blob)
        row = handoff[name]
        require(row["key"] == key and row["start"] == start, "stage label or start mismatch")
        require(hashlib.sha256(blob).hexdigest() == row["sha256"], "different native stage")
        zones = row["sectors"]
        require(start in zones and name not in stages, "ambiguous stage")
        sectors = {}
        for label, zone in zones.items():
            require(label and zone["map"] in keys, "missing sector terrain")
            sectors[label] = keys[zone["map"]]
        stages[name] = dict(start=start, sectors=sectors, sha256=row["sha256"])
    require(stages.keys() == handoff.keys(), "extra or missing native stage")
    return stages


def compile_index(args):
    handoff = pinned(args.handoff, args.handoff_sha256)
    require(handoff["scope"] == "stage-prefix+npc-model-prefix-v1", "unsupported handoff")
    files = [single_file(args.sdb / name) for name in ("StageList.db", "NpcList.db")]
    before = {f.name: sha(f) for f in files}
    require(all(digest == handoff["inputs"][name] for name, digest in before.items()), "wrong SDB")
    raw = map_catalog(args.inventory, args.inventory_sha256)
    keys = link_maps(args.ground_cache, raw, args.catalog_sha256)
    with reader(files[0], (INDEX,)) as db:
        stages = stage_rows(db, handoff["stages"], keys)
    require(before == {f.name: sha(f) for f in files}, "data changed during build")
    inputs = dict(before, inventory=args.inventory_sha256, handoff=args.handoff_sha256,
                  catalog=args.catalog_sha256)
    return dict(version=VERSION, inputs=inputs, stages=stages)


def stage_key(path, expected, name, sector):
    data = pinned(path, expected)
    require(data["version"] == VERSION and name in data["stages"], "bad index or unknown stage")
    stage = data["stages"][name]
    zone = stage["start"]
    if sector is not None:
        zone = sector
    require(zone and zone in stage["sectors"], "unknown sector")
    identity = stage["sectors"][zone]
    require(re.fullmatch("[0-9a-f]{64}:[0-9a-f]{64}", identity), "bad content key")
    return identity


def options(cli):
    for name in ("sdb", "handoff", "inventory", "ground-cache", "output"):
        cli.add_argument("--" + name, required=True, type=Path)
    for key in ("handoff", "catalog", "inventory"):
        cli.add_argument("--" + key + "-sha256", required=True)
    cli.set_defaults(handler=run)


def register(subparsers):
    options(subparsers.add_parser("stage-ground", help="index verified camera terrain by stage and sector"))


def main():
    cli = argparse.ArgumentParser(description="Compile a camera index from local, pinned inputs")
    options(cli)
    return run(cli.parse_args())


def run(args):
    try:
        data = compile_index(args)
        encoded = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
        require(len(encoded) <= LIMIT, "too many sectors")
        with args.output.open("xb") as stream:
            stream.write(encoded)
        signature = hashlib.sha256(encoded).hexdigest()
        require(pinned(args.output, signature) == data, "failed to verify index")
        print(json.dumps(dict(stages=len(data["stages"]), index_sha256=signature)))
        return 0
    except (OSError, sqlite3.Error, ArithmeticError, ValueError, TypeError, KeyError, RuntimeError) as error:
        print(f"stage-ground: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
