# 【模块职责】按关卡、扇区、条件、资源路径四层合并直连依赖，分别计量总量和出生扇区。
# 【上游入口与下游输出】上游为原始 ALP 目录和逐字节验证的条目；输出去重索引测量，不以直连字节数代替首帧耗时。
# 【线程模型与不变量】别名歧义时不取第一项；空引用、空格、外部资源保留原文，作为未知量独立统计。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_preload.py。若接入模型的子依赖，保留原直连测量，另行证明帧零访问条件。

import json
from collections import Counter
from pathlib import Path

from zenith_preload_sdb import require

ROOT = "kritika_test/resource/applemain/"


def resource_key(path):
    require(isinstance(path, str) and "\0" not in path, "invalid path text")
    text = path.replace("\\", "/").casefold()
    if text.startswith("/"):
        text = text[1:]
    require(not text.startswith("/"), "absolute path")
    require(":" not in text and ".." not in text.split("/"), "nonvirtual path")
    return text


def catalog(path):
    sizes = {}
    with Path(path).open("rb") as stream:
        for n, line in enumerate(stream):
            require(n < 500000 and len(line) <= 16384, "unexpected inventory size")
            row = json.loads(line)
            whole = resource_key(row["path"])
            if not whole.startswith(ROOT):
                continue
            key = whole[len(ROOT):]
            size = row["size"]
            require(type(size) is int and 0 <= size < (1 << 40), "invalid logical size")
            if key in sizes:
                sizes[key] = None
            else:
                sizes[key] = size
    require(sizes, "empty asset inventory")
    return sizes


def add_sector(graph, sector):
    for path in sector.resources():
        if not path:
            graph["blank"] += 1
        else:
            graph["edges"] += 1
            try:
                key = resource_key(path)
            except ValueError:
                # 原表确有双前导斜线。只计异常，不猜它与单斜线同义，更不能按操作系统路径打开。
                graph["invalid"] += 1
                continue
            graph["names"].add(key)


def measure(names, sizes):
    total = Counter()
    for key in names:
        if key not in sizes:
            total["unresolved"] += 1
        elif sizes[key] is None:
            total["ambiguous"] += 1
        else:
            total["resolved"] += 1
            total["bytes"] += sizes[key]
    return {k: total[k] for k in ("resolved", "unresolved", "ambiguous", "bytes")}


def graph_bytes(sectors, start, sizes):
    active = set()
    all_paths = set()
    counts = Counter()
    for sector in sectors:
        graph = dict(names=set(), blank=0, edges=0, invalid=0)
        add_sector(graph, sector)
        counts["edges"] += graph["edges"]
        counts["blank"] += graph["blank"]
        counts["invalid"] += graph["invalid"]
        all_paths.update(graph["names"])
        if sector.name == start:
            active.update(graph["names"])
    rest = all_paths.difference(active)
    return {
        "direct_path_totals": dict(counts),
        "entry_known_and_unknown": measure(active, sizes),
        "deferred_only_known_and_unknown": measure(rest, sizes),
    }
