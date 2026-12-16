# 【模块职责】从离线门表生成四组公开且可重放的对照输入，绝不读取目标关卡的缓存或计时。
# 【上游入口与下游输出】接收已固定 SHA-256 的门表和要复核的副本清单；输出合成 JSONL，供 preload 读取。
# 【线程模型与不变量】同源低血量及未触发组的位置相同，不参考目的门。四组之间清空历史。不得作为玩家分布。
# 【安全修改指南（供人类与轻量 AI 阅读）】改变事件集或先导时间须保存新摘要；零先导与不触发组不得记为提前到货。

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

from zenith_preload_sdb import require

KINDS = ("near", "clearing", "late", "no_signal")


def observation(routes, selected, kind):
    origin, _, _, _, x, z = selected
    require(kind in KINDS, "unknown control")
    if kind == "near":
        return (x + 7.0, z, 0.8, 150)
    if kind == "late":
        return (x, z, 0.12, 0)
    points = [(a, b) for start, _, _, _, a, b in routes if start == origin]
    common_x = max(a for a, _ in points) + 35.0
    common_z = math.fsum(b for _, b in points) / len(points)
    if kind == "clearing":
        return (common_x, common_z, 0.24, 150)
    return (common_x, common_z, 0.25, 0)


def controls(table, names):
    require(0 < len(names) <= 181 and len(names) == len(set(names)), "bad test selection")
    require(table["scope"] == "native-door-pair-suggestion-v1", "wrong portal schema")
    count = sum(len(table["stages"][s]["routes"]) for s in names)
    require(0 < count <= 400, "select 1 to 400 routes per 120-second fixture")
    for index, kind in enumerate(KINDS):
        if index:
            yield dict(kind="new_session")
        for name in names:
            routes = table["stages"][name]["routes"]
            yield from enter(name, routes, kind)


def enter(stage, routes, kind):
    for row in routes:
        origin, gate, destination, entrance, _, _ = row
        x, z, hp, lead = observation(routes, row, kind)
        yield dict(kind="open", stage=stage, sector=origin)
        yield dict(kind="observe", ms=0, x=x, z=z, hp_fraction=hp)
        yield dict(kind="cross", ms=lead, gate=gate, destination=destination, entrance=entrance)


def main():
    parser = argparse.ArgumentParser(description="Build deterministic synthetic portal controls")
    parser.add_argument("--table", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--exercise", required=True, action="append")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    require(args.table.is_file() and not args.table.is_symlink(), "bad door table")
    require(0 < args.table.stat().st_size < 8 << 20, "unsupported door table size")
    raw = args.table.read_bytes()
    require(sha256(raw).hexdigest() == args.sha256, "different door table")
    events = controls(json.loads(raw), args.exercise)
    lines = []
    for event in events:
        line = json.dumps(event, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
        encoded = line.encode("utf-8")
        require(len(encoded) <= 4096, "event too large")
        lines.append(encoded)
    body = b"".join(lines)
    require(len(body) <= 8 << 20, "unsupported scenario size")
    with args.output.open("xb") as f:
        f.write(body)
    print(json.dumps(dict(scope="synthetic-control", groups=KINDS, events=len(lines),
                          sha256=sha256(body).hexdigest()), sort_keys=True))


if __name__ == "__main__":
    main()
