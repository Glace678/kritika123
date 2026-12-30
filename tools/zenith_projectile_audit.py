# 【模块职责】独立解析整张原始投射表的碰撞与时序前缀，逐字段重算生产端指纹，保留静态源之间的差异。
# 【上游入口与下游输出】由 zenith_projectile_observations 或命令行启动，只读关闭的资料副本，输出统计与指纹。
# 【线程模型与不变量】按有符号哈希升序逐条读。每个声明都进摘要，遗漏、重名、截断或非有限数立即失败。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要把已解前缀叫作完整解码；没有投影值不代表二者一致。
"""Review observed native projectile prefixes separately from the deployed static projection."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zenith_skill_archive import Cursor, closed_table, require, signed_key


COLUMNS = (
    "Collision_Type", "Collision_Value", "Speed", "Duration", "ReHitInterval", "MaxReHitCount",
    "TimeToLive", "ActionListId", "DefaultActionId", "Scale", "FreezeInfo_FreezeTarget",
    "FreezeInfo_Duration", "FreezeInfo_AnimationSpeed",
)
ARITY = {"SPHERE": 1, "BOX": 3, "ARC": 5, "DONUT": 3}
ORDER = struct.Struct("<5fii")


def text(value):
    raw = value.encode("utf-8")
    return struct.pack(">I", len(raw)) + raw


def unpack(vector):
    if vector.startswith("(") and vector.endswith(")"):
        vector = vector[1:-1]
    return tuple(float(x) for x in vector.split(","))


def dimensions(name, raw):
    count = ARITY[name]
    scalar = r"-?\d{1,9}\.\d{6}"
    pattern = scalar if count == 1 else r"\(" + r", ".join([scalar] * count) + r"\)"
    require(re.fullmatch(pattern, raw, re.ASCII), "raw dimensions")
    return unpack(raw)


def stationary(kind, shape, size, speed, lifetime, repeat, count, ttl):
    if kind != "ATTACK" or shape not in ("BOX", "SPHERE") or min(size) <= 0 or speed != 0:
        return False
    return 0 < repeat <= lifetime <= 6 and 1 <= count <= 256 and (count - 1) * repeat < lifetime and ttl > 0


def native(key, data):
    reader = Cursor(data)
    require(0 < len(data) and len(data) % 1024 == 0, "block padding")
    name = reader.string()
    kind = reader.string()
    require(signed_key(name) == key and kind in {"ATTACK", "DUMMY"}, "identity")
    reader.string(optional=True)
    require(reader.take(6) == b"\1" + bytes(5), "scale header")
    xyz = struct.unpack("<3f", reader.take(12))
    require(reader.take(19) == b"\1" + bytes(18), "collision header")
    raw = reader.string()
    shape = reader.string()
    size = dimensions(shape, raw)
    require(reader.take(8) == bytes(8), "collision trailer")
    freeze = reader.string()
    require(freeze in {"NONE", "ATTACKER", "DEFENDER", "ALL"}, "freeze selector")
    fields = ORDER.unpack(reader.take(ORDER.size))
    seconds, animation, speed, lifetime, repeat, count, ttl = fields
    require(all(map(math.isfinite, xyz + fields)), "nonfinite projectile")
    group = reader.string()
    action = reader.string()
    supported = stationary(kind, shape, size, speed, lifetime, repeat, count, ttl)
    header = struct.pack(">iII", key, len(data), reader.offset) + text(name) + text(kind)
    scale = struct.pack(">3f", *xyz) + text(shape)
    geometry = struct.pack(">I" + "d" * len(size), len(size), *size)
    timing = text(freeze) + struct.pack(">5fii", *fields)
    encoded = header + scale + geometry + timing + text(group) + text(action) + bytes([supported])
    values = (shape, size, speed, lifetime, repeat, count, ttl, group, action, xyz, freeze, seconds, animation)
    return name, kind, values, reader.offset, encoded, supported


def check_field(expected, observed):
    if isinstance(expected, str):
        return expected == observed
    if isinstance(expected, tuple):
        values = unpack(observed)
        return len(values) == len(expected) and all(check_field(x, y) for x, y in zip(expected, values))
    return math.isclose(expected, float(observed), rel_tol=1e-5, abs_tol=6e-7)


def compare_projection_fields(expected_values, entries, mismatches, fields, missing):
    bad = False
    for column, expected, entry in zip(COLUMNS, expected_values, entries, strict=True):
        if entry is None:
            missing[column] += 1
            continue
        fields[column] += 1
        try:
            if not check_field(expected, entry):
                mismatches[column] += 1
                bad = True
        except ValueError:
            mismatches[column + "_malformed"] += 1
            bad = True
    return bad


def project(db, rows):
    mismatches = Counter()
    fields = Counter()
    missing = Counter()
    summary = Counter()
    seen = set()
    for name, *values in db.execute("SELECT Id," + ",".join(COLUMNS) + " FROM Projectile ORDER BY row_id"):
        summary["source_rows"] += 1
        if name not in rows:
            summary["without_peer"] += 1
            continue
        seen.add(name)
        bad = compare_projection_fields(rows[name], values, mismatches, fields, missing)
        summary["different" if bad else "agree_on_present_fields"] += 1
    summary["archive_without_peer"] = len(rows.keys() - seen)
    return dict(counts=dict(summary), differences=dict(mismatches), observed=dict(fields),
                unavailable=dict(missing))


def audit(folder, seed):
    shapes = Counter()
    kinds = Counter()
    sizes = Counter()
    rows = {}
    digest = hashlib.sha256()
    by_name = {}
    with closed_table(folder / "ProjectileList.db") as table:
        stream = table.execute("SELECT Hash, substr(SerializedBinary,1,65537) FROM ProjectileList ORDER BY Hash")
        for key, data in stream:
            name, kind, values, size, encoded, supported = native(key, data)
            require(name not in rows and key not in by_name, "row uniqueness")
            rows[name] = values
            by_name[key] = name
            shapes[values[0]] += 1
            kinds[kind] += 1
            sizes.update(total=len(data), prefix=size, rows=1, stationary=int(supported))
            digest.update(encoded)
    require(rows and sizes["prefix"] < sizes["total"], "incomplete archive")
    with closed_table(seed) as db:
        comparison = project(db, rows)
    return dict(identity=dict(sizes, sha256=digest.hexdigest()), comparison=comparison,
                shapes=dict(shapes), kinds=dict(kinds), opaque=sizes["total"] - sizes["prefix"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--seed", required=True, type=Path)
    inputs = parser.parse_args()
    report = audit(inputs.folder, inputs.seed)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
