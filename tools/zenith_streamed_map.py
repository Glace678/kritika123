#!/usr/bin/env python3
# 【模块职责】按显式图名读取一个本地预热包槽位，向实际 FE126 布局解析器提供验过的地图原始字节。
# 【上游入口与下游输出】P9 --zenith-stream 生成私有缓存；本入口输出当前地图的对象布局与环境覆盖。
# 【线程模型与不变量】只读、单图当次单次缓存解码；不扫描其他资源、不写原图或原版进程、不回源补读。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留原图摘要门和 CHD/CRC；缺图不使用同名裸图补位。

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

from p9_map_water_unlocker import Map
from zenith_effect_map import effect_coverage


# 独立执行 tools 下的入口也使用同一个仓库构建的只读缓存实现。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kritika_client_toolkit.fast_streaming.chd_hash import canonical
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache


def read_layout(cache, key, expected):
    if key != canonical(key) or not key.endswith(".exportedmap"):
        raise ValueError("select a canonical .exportedmap resource key")
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError("provide the trusted original map SHA-256")
    with ResourceCache(cache) as reader:
        raw = reader.read(key)
    actual = sha256(raw).hexdigest()
    if actual != expected:
        raise ValueError("original map SHA-256 mismatch")
    view = Map(raw)
    objects = [
        {"index": index, "resource": resource, "position": position}
        for index, resource, position, _ in view.objects()
    ]
    return {
        "schema": "zenith-streamed-map-layout-v1",
        "map": key,
        "sourceSha256": actual,
        "sourceBytes": len(raw),
        "objects": objects,
        "environmentCoverage": effect_coverage(view),
        "installed": False,
    }


def main():
    parser = argparse.ArgumentParser(description="Open one map layout from a private P9 streaming cache.")
    parser.add_argument("cache", type=Path, help="directory containing fast_vfs_chd.idx and warmup.blk")
    parser.add_argument("map", help="exact resource key, such as maps/workshop.exportedmap")
    parser.add_argument("--map-sha256", required=True, help="original map digest from a separate trusted source")
    args = parser.parse_args()
    try:
        layout = read_layout(args.cache, args.map, args.map_sha256)
        payload = json.dumps(layout, ensure_ascii=True, allow_nan=False, sort_keys=True)
    except (OSError, ValueError, LookupError, OverflowError, RecursionError, struct.error) as exc:
        parser.exit(2, f"map load refused: {exc}\n")
    print(payload)


if __name__ == "__main__":
    main()
