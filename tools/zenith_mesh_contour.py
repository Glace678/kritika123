"""【模块职责】对 Blender 使用过的私有真网格测独立正交轮廓折角，不冒充高模艺术真值。
【上游入口与下游输出】两份几何 NPZ，12 方向共同投影框；输出像素 IoU 和实测轮廓角分布。
【线程模型与不变量】逐帧只占一层二值缓存；闭合线由像素边界计算，不用法线或比较图倒推结论。
【安全修改指南（供人类与轻量 AI 阅读）】固定同一投影尺度和观察角，不能把轮廓变化或位移视作误差改进。
"""

import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_fill_holes, gaussian_filter1d

SIDES = ((0, 1), (1, 2), (2, 3), (3, 0))


def triangles(path):
    with np.load(path, allow_pickle=False) as data:
        points = data["positions"]
        indices = data["indices"]
    if not np.isfinite(points).all() or indices.max() >= len(points) or indices.min() < 0:
        raise ValueError("Invalid isolated mesh arrays")
    return points, indices


def silhouette(mesh, center, viewpoint, scale, pixels):
    points, faces = mesh
    local = points - center
    spin = math.radians(viewpoint)
    width = local[:, 0] * math.cos(spin) + local[:, 2] * math.sin(spin)
    depth = -local[:, 0] * math.sin(spin) + local[:, 2] * math.cos(spin)
    height = local[:, 1] * math.cos(.14) - depth * math.sin(.14)
    image_coords = np.column_stack((width, -height)) / scale * pixels * .85 + pixels * .5
    source = Image.new("1", (pixels, pixels))
    canvas = ImageDraw.Draw(source)
    for triangle in image_coords[faces]:
        canvas.polygon([tuple(vertex) for vertex in triangle], fill=1)
    return binary_fill_holes(np.asarray(source, dtype=bool))


def line_segments(mask):
    data = np.pad(mask, 1).astype(np.uint8)
    key = data[:-1, :-1] | (data[:-1, 1:] << 1) | (data[1:, 1:] << 2) | (data[1:, :-1] << 3)
    graph = defaultdict(list)
    for row, column in np.argwhere((key != 0) & (key != 15)).tolist():
        shape = int(key[row, column])
        bits = [int((shape >> position) & 1) for position in range(4)]
        edges = [i for i, (left, right) in enumerate(SIDES) if bits[left] != bits[right]]
        row2, column2 = 2 * row, 2 * column
        points = ((row2, column2 + 1), (row2 + 1, column2 + 2),
                  (row2 + 2, column2 + 1), (row2 + 1, column2))
        if len(edges) == 2:
            connect(graph, points[edges[0]], points[edges[1]])
        elif len(edges) == 4:
            for corner in (i for i, bit in enumerate(bits) if bit):
                connect(graph, points[corner], points[(corner - 1) % 4])
        else:
            raise ValueError("Invalid marching-squares edge count")
    return graph


def connect(graph, start, finish):
    graph[start].append(finish)
    graph[finish].append(start)


def rings(graph):
    visited = set()
    components = []
    for vertex in graph:
        if vertex in visited:
            continue
        previous, current = None, vertex
        chain = []
        while current not in visited:
            visited.add(current)
            chain.append(current)
            adjacent = graph[current]
            if len(adjacent) != 2:
                raise ValueError("Raster contour does not form a loop")
            following = adjacent[1] if adjacent[0] == previous else adjacent[0]
            previous, current = current, following
        if current != vertex:
            raise ValueError("Raster contour lost its start")
        components.append(np.asarray(chain + [vertex], dtype=np.float64) * .5)
    return components


def turning(ring):
    length = np.r_[0, np.cumsum(np.linalg.norm(np.diff(ring, axis=0), axis=1))]
    count = max(4, round(length[-1] / 4.0))
    samples = np.arange(count) * length[-1] / count
    polyline = np.column_stack((np.interp(samples, length, ring[:, 1]), np.interp(samples, length, ring[:, 0])))
    smooth = gaussian_filter1d(polyline, sigma=1.25, axis=0, mode="wrap")
    first = smooth - np.roll(smooth, 1, axis=0)
    second = np.roll(smooth, -1, axis=0) - smooth
    dot = (first * second).sum(axis=1)
    cross = first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]
    return length[-1], np.abs(np.degrees(np.arctan2(cross, dot)))


def metrics(mask):
    result = [turning(group) for group in rings(line_segments(mask))]
    supported = [row for perimeter, row in result if perimeter >= 24]
    if not supported:
        raise ValueError("Projected model is too small or empty")
    all_turns = np.concatenate(supported)
    return {"pixels": int(mask.sum()), "loops": len(result), "samples": len(all_turns),
            "p50TurnDegrees": float(np.quantile(all_turns, .5)),
            "p95TurnDegrees": float(np.quantile(all_turns, .95)),
            "meanTurnDegrees": float(all_turns.mean())}


def run(options):
    source, output = triangles(options.source), triangles(options.refined)
    vertices = source[0]
    center = (vertices.max(axis=0) + vertices.min(axis=0)) * .5
    scale = float(np.linalg.norm(np.ptp(vertices, axis=0)))
    result = []
    for degree in range(0, 360, 30):
        begin = time.perf_counter_ns()
        left = silhouette(source, center, degree, scale, 960)
        right = silhouette(output, center, degree, scale, 960)
        elapsed = time.perf_counter_ns() - begin
        base, actual = metrics(left), metrics(right)
        intersection = np.count_nonzero(left & right)
        union = np.count_nonzero(left | right)
        result.append({"viewDegrees": degree, "source": base, "refined": actual, "iou": intersection / union,
                       "p95TurnReduction": 1.0 - actual["p95TurnDegrees"] / base["p95TurnDegrees"],
                       "rasterNs": elapsed})
    label = {"pid": os.getpid(), "scope": "960 px orthographic front silhouette; no authored reference mesh",
             "samples": result}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(label, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("Views", len(result), "p95 fold angle reductions", [round(row["p95TurnReduction"], 3) for row in result])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "refined", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
