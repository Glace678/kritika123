# 【模块职责】把按原图散列封存的地图片段接入离线预热；不允许碰撞、重名或替代已有原图。
# 【上游入口与下游输出】preload 使用 --map-depot 和 --map-proof，逐个核对归档目录、图名、尺寸和原图摘要。
# 【线程模型与不变量】只读来源，解码限制在单张图；打包器和预取器不共享可写缓存或解压状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】新目录先运行 test_zenith_map_depot.py。不能用仓内自写表替代归档清单。

from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from zenith_preload_graph import resource_key, ROOT
from zenith_preload_sdb import require
from zenith_preload_store import sha


# 只在模块初始化间切入源码树。读取线程不得修改 sys.path。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from kritika_client_toolkit.fast_streaming.chd_terrain import MapSource
finally:
    sys.path.pop(0)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "ambiguous map field")
    return obj


def checked_table(folder, expected):
    table = folder / "selection.jsonl"
    require(table.is_file() and not table.is_symlink(), "missing map receipt")
    require(0 < table.stat().st_size <= 12 << 20, "map receipt length")
    with table.open("rb") as source:
        raw = source.read((12 << 20) + 1)
    require(0 < len(raw) <= 12 << 20, "map receipt changed")
    require(sha256(raw).hexdigest() == expected, "wrong map receipt")
    lines = raw.splitlines()
    require(0 < len(lines) <= 20000, "map receipt count")
    selected = {}
    for line in lines:
        require(0 < len(line) <= 16384, "map receipt record size")
        item = json.loads(line, object_pairs_hook=unique)
        require(isinstance(item, dict) and isinstance(item.get("logical"), str), "missing map name")
        key = item["logical"]
        require(key.startswith("maps/") and key.endswith(".exportedmap"), "terrain only")
        require(key == resource_key(key) and key not in selected, "duplicate or noncanonical map")
        require(0 < len(key) <= 2048 and all(ord(c) >= 32 for c in key), "map name length or control")
        require(all(part and part.strip(" .") == part for part in key.split("/")), "map alias")
        selected[key] = item
    return selected


def check_origin(record, proof, root):
    require(record.get("roundtrip") is True, "unverified source")
    raw = proof["sha256"]
    stored = proof["storage_sha256"]
    require(isinstance(raw, str) and isinstance(stored, str), "map identity")
    require(all(re.fullmatch(r"[0-9a-f]{64}", h) for h in [raw, stored]), "invalid digest")
    require(proof["source"] == record["path"] and proof["sha256"] == record["sha256"], "map replaced")
    require(type(proof["bytes"]) is int and type(record["size"]) is int, "invalid byte count")
    require(proof["bytes"] == record["size"] and 0 < proof["bytes"] <= 64 << 20, "size mismatch")
    require(type(proof["stored"]) is int and 0 < proof["stored"] <= 68 << 20, "frame size")
    relative = "refs/" + raw + ".zst"
    require(proof["local"] == relative, "incorrect object name")
    path = root / relative
    require(path.is_file() and path.resolve(strict=True) == path, "map reference is not local")
    require(path.stat().st_size == proof["stored"], "compressed size mismatch")
    return path


def open_maps(folder, expected, inventory, manifest):
    require(folder.resolve(strict=True) == folder.absolute() and folder.is_dir(), "map folder alias")
    chosen = checked_table(folder, expected)
    before = inventory.stat()
    require(sha(inventory) == manifest, "archive identity mismatch")
    results = {}
    consumed = sha256()
    with inventory.open("rb") as stream:
        for number, line in enumerate(stream):
            consumed.update(line)
            require(number < 500000 and 0 < len(line) <= 16384, "invalid inventory length")
            row = json.loads(line, object_pairs_hook=unique)
            whole = resource_key(row["path"])
            if not whole.startswith(ROOT) or whole[len(ROOT):] not in chosen:
                continue
            key = whole[len(ROOT):]
            require(key not in results, "ambiguous archive key")
            proof = chosen[key]
            path = check_origin(row, proof, folder.absolute())
            results[key] = MapSource(path, proof["stored"], proof["bytes"], proof["storage_sha256"],
                                       proof["sha256"])
    after = inventory.stat()
    stable = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    require(results.keys() == chosen.keys() and stable and consumed.hexdigest() == manifest,
            "map inventory changed")
    return results


def supplied(args):
    folder = getattr(args, "map_depot", None)
    if folder is None:
        return {}
    pair = json.loads((args.preview_out / "preload-check.json").read_bytes(), object_pairs_hook=unique)
    return open_maps(folder, args.map_proof, args.inventory, pair["inputs"]["inventory"])


def merge(index, extra):
    if extra:
        require(index.keys().isdisjoint(extra), "a map is present in both source sets")
        index.update(extra)


def original_sha(source):
    if isinstance(source, Path):
        return sha(source)
    require(isinstance(source, MapSource), "expected map source")
    return sha256(source.read()).hexdigest()


def physical(source):
    if isinstance(source, Path):
        return source
    require(isinstance(source, MapSource), "expected map source")
    return source.path
