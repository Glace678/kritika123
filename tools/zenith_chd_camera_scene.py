# 【模块职责】将已授权、经过 CHD 和 FE126 校验的摆件供本机原生相机碰撞使用。
# 【上游入口与下游输出】本地缓存、作者绑定与相机控制；输出既有 owned-duel-camera-scene-v1。
# 【线程模型与不变量】独立单次只读；不换源、不猜变换，跨摆件顶点索引分别偏移。
# 【安全修改指南】只处理同图同摘要的小网格，不代表游戏碰撞资产或零售机位。

import argparse
from functools import partial
import json
from math import isfinite
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "model_viewer_upgrade")]
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache
from zenith_stream_mesh import attach, entries
from zenith_streamed_map import read_layout_in_cache


def scene(cache, key, digest, manifest, origin, view):
    profiles = entries(manifest, ((key, digest),))

    with ResourceCache(cache) as reader:
        decorate = partial(attach, reader=reader, profiles=profiles)
        layout = read_layout_in_cache(reader, key, digest, spatial=True, decorate=decorate)
    vertices, triangles = [], []
    for mesh in layout.get("authoredMeshes", ()):
        offset = len(vertices)
        indices = mesh["indices"]
        for start in range(0, len(indices), 3):
            triangles.append([offset + i for i in indices[start:start + 3]])
        vertices.extend(mesh["vertices"])
    if not 3 <= len(vertices) <= 4096 or not 1 <= len(triangles) <= 4096:
        raise ValueError("selected map has no authorized camera mesh or exceeds scene limits")
    return dict(schema="zenith-owned-duel-camera-scene-v1", origin=origin,
                positions=vertices, triangles=triangles, view=view)


def main():
    parser = argparse.ArgumentParser(description="Compile authorized CHD placements for the local camera")
    parser.add_argument("cache", type=Path)
    parser.add_argument("map")
    parser.add_argument("sha256")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--origin", type=float, nargs=3, required=True)
    parser.add_argument("--view", type=float, nargs=7, required=True,
                        metavar=("YAW", "PITCH", "LENGTH", "MIN", "MAX", "FOV_X", "FOCUS"))
    args = parser.parse_args()
    yaw, pitch, length, lowest, highest, fov, focus = args.view
    if not all(isfinite(v) and abs(v) <= 1.e6 for v in args.origin + args.view):
        parser.error("camera view outside numeric bounds")
    if not 0 < lowest < length <= highest <= 30 or not .22 <= focus <= .38 or not .2 <= fov <= 2.5:
        parser.error("camera view outside scene limits")
    view = dict(yaw=yaw, pitch=pitch, length=length, minimum=lowest, maximum=highest, fov_x=fov, focus=focus)
    try:
        record = scene(args.cache, args.map, args.sha256, args.manifest, args.origin, view)
    except (ValueError, OSError, LookupError, RuntimeError, struct.error) as exc:
        parser.exit(2, f"camera scene refused: {exc}\n")
    print(json.dumps(record, allow_nan=False))


if __name__ == "__main__":
    main()
