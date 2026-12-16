# 【模块职责】按结构解码原预热库的两种全局记录；把场景实例与 NPC 身份和模型路径逐一核对。
# 【上游入口与下游输出】离线预热调度器传入预览库、NPC 库和双库清单；返回按地图分组的模型请求和审计。
# 【线程模型与不变量】单线程，逐字段重编码，禁止用主键顺序猜类型；九个浮点数保留原序、符号与尺度。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_preload_idle.py。定位数据不等同可见性或服务器刷怪。

from collections import Counter
import math
from struct import Struct, pack

from zenith_preload_graph import resource_key
from zenith_preload_sdb import Reader, padded, require, stage_hash, write_element, write_string
from zenith_preload_store import IDLE, NPCS, by_key, reader, rows, sha, signature

TRANSFORM = Struct("<9f")


def path_key(raw, suffix):
    result = resource_key(raw)
    require(result.endswith(suffix) and bool(result[:-len(suffix)]), "unexpected virtual asset type")
    require(not any(ord(c) < 32 for c in result), "control character in asset")
    require(all(part not in ("", ".", "..") for part in result.split("/")), "bad asset segment")
    return result


def global_assets(groups):
    requests = set()
    audit = Counter()
    # 声音槽是事件名，不拼接扩展名。未识别的模型/贴图槽也不当作普通文件。
    preserved = [len(items) for items in groups]
    suffixes = {1: ".effectinfo", 2: ".anim"}
    for slot, paths in enumerate(groups):
        for raw in paths:
            if raw.replace("\\", "/").startswith("//"):
                audit["doubled_prefixes"] += 1
            if slot not in suffixes:
                audit["nonfile_or_unknown"] += 1
                continue
            try:
                name = path_key(raw, suffixes[slot])
            except ValueError:
                audit["invalid_path"] += 1
                continue
            if name in requests:
                audit["duplicates"] += 1
            requests.add(name)
    require(sum(preserved) > 0, "empty global reference set")
    return dict(audit, slot_counts=preserved, requests=requests)


def assets(binary):
    src = Reader(binary)
    groups = src.element()
    src.finish()
    out = bytearray()
    write_element(out, groups)
    require(padded(out) == binary, "global references did not round trip")
    return global_assets(groups)


def actors(src, out):
    count = src.count()
    out.extend(pack("<I", count))
    names = Counter()
    for _ in range(count):
        name = src.string()
        require(name, "missing placed NPC identity")
        values = TRANSFORM.unpack(src.take(TRANSFORM.size))
        require(all(map(math.isfinite, values)), "nonfinite placement")
        names[name] += 1
        write_string(out, name)
        out.extend(TRANSFORM.pack(*values))
    return names


def placements(binary):
    src = Reader(binary)
    count = src.count()
    require(count > 0, "empty map list")
    out = bytearray(pack("<I", count))
    placed = {}
    for _ in range(count):
        path = src.string()
        key = path_key(path, ".exportedmap")
        require(key not in placed, "ambiguous map name")
        write_string(out, path)
        placed[key] = actors(src, out)
    src.finish()
    require(padded(out) == binary, "placement bytes did not round trip")
    return placed


def classify(binary):
    found = []
    reasons = []
    for role, decode in (("assets", assets), ("placements", placements)):
        try:
            found.append((role, decode(binary)))
        except ValueError as problem:
            reasons.append(f"{role}: {problem}")
    require(len(found) == 1, "not a single valid idle shape: " + "; ".join(reasons))
    return found[0]


def read_roles(source, expected):
    roles = {}
    observed = []
    for key, binary in rows(source, IDLE):
        observed.append(signature(key, binary))
        role, payload = classify(binary)
        require(role not in roles, "duplicate idle row category")
        roles[role] = payload
    require(set(roles) == {"assets", "placements"}, "incomplete idle rows")
    require(observed == expected, "idle rows changed after split")
    return roles


def model(db, name):
    row = Reader(by_key(db, NPCS, stage_hash(name)))
    require(row.string() == name, "NPC name collision")
    for _ in range(3):
        row.string()
    return path_key(row.string(), ".modelinfo")


def connect(source, expected, npc_file, fingerprint, meta, global_queue=None):
    roles = read_roles(source, expected)
    mapped = roles["placements"]
    owners = set()
    for group in mapped.values():
        owners.update(group)
    with reader(npc_file, (NPCS,)) as db:
        paths = {name: model(db, name) for name in sorted(owners)}
    require(sha(npc_file) == fingerprint, "NPC source changed during idle resolution")
    lookup = {}
    for map_name, group in mapped.items():
        counts = Counter()
        for name, count in group.items():
            counts[paths[name]] += count
        lookup[map_name] = counts
    meta.update(maps=len(mapped), occupied=sum(map(bool, mapped.values())), names=len(paths))
    meta.update(unique_models=len(set(paths.values())), instances=sum(t.total() for t in lookup.values()))
    requests = roles["assets"].pop("requests")
    if global_queue is not None:
        global_queue.update(requests)
    meta.update(global_references=roles["assets"], roles_verified=2, idle_key_origin="unverified")
    return lookup


def bind_idle(models, zone, linked, known, counters):
    # 预热规模按唯一虚拟路径计，存在性和覆盖度按实例计。缺失模型不计入成功请求。
    placed = set()
    counters["idle_map_references"] += 1
    for path, count in models.items():
        counters["idle_instance_references"] += count
        if path not in linked:
            counters["idle_unresolved"] += count
            continue
        if path not in known:
            counters["idle_not_preloaded"] += count
        if path not in zone:
            counters["idle_new_to_initial"] += count
        placed.add(path)
    return placed
