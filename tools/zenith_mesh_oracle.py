"""【模块职责】用独立暴力与解析几何验证余切、双 16 位方向和精确二维距离，输出每次原始计时。
【上游入口与下游输出】zenith_mesh_verify.py 在独立进程启动本脚本，自定义种子只能用于工位私有证据。
【线程模型与不变量】输入姿态无第三方资产；没有替代码补数据，负例不被误当作快速成功。
【安全修改指南（供人类与轻量 AI 阅读）】修改测试时保持所有原始样本、不同 PID、粗细网格及负对照。
"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import time

import numpy as np
from scipy.spatial import ConvexHull

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.mesh.analytic import equal_area_directions, sphere
from zenith.mesh.cotangent import cotangent, smooth
from zenith.mesh.edt import parabola_row, phase_sample, signed, squared
from zenith.mesh.face import bake
from zenith.mesh.oct import decode, degrees, encode


def require(value, note):
    if not value:
        raise AssertionError(note)


def rejects(function, *args):
    try:
        function(*args)
    except ValueError:
        return
    raise AssertionError("Invalid fixture accepted: " + function.__name__)


def weighted_row_oracle(random):
    for length in range(2, 129, 3):
        source = [int(x) for x in random.integers(-1, 1000, size=length)]
        source[3::4] = [-1] * len(source[3::4])
        sites = [(vertex, offset) for vertex, offset in enumerate(source) if offset >= 0]
        expected = [min((point - vertex)**2 + offset for vertex, offset in sites)
                    for point in range(length)]
        require(parabola_row(source) == expected, "Wrong weighted lower envelope")
    return len(range(2, 129, 3))


def brute_squared(mask):
    coordinates = np.argwhere(mask)
    query = np.argwhere(np.ones_like(mask))
    if not len(coordinates):
        raise ValueError("No brute-force sites")
    result = np.empty(len(query), dtype=np.int32)
    for begin in range(0, len(result), 96):
        end = begin + 96
        delta = query[begin:end, None] - coordinates[None, :]
        result[begin:end] = np.min(np.sum(delta * delta, axis=-1), axis=1)
    return result.reshape(mask.shape)


def distance_checks(random, timings):
    head, masks, fields = bake(48)
    require(np.array_equal(fields > 0, masks) and np.any(head), "Face masks changed")
    require(np.array_equal(phase_sample(fields, -180), phase_sample(fields, 180)), "Full turn changed")
    require(np.array_equal(phase_sample(fields, 359), phase_sample(fields, -1)), "Wrap changed")
    dimensions = ((1, 35), (35, 1), (7, 11), (11, 7), (13, 17), (43, 29), (29, 43))
    cases = [random.random(shape) > .51 for shape in dimensions]
    cases.extend(masks)
    worst = 0.0
    pixels = 0
    for mask in cases:
        before = time.perf_counter_ns()
        actual = signed(mask)
        timings["faceEdt" if mask.shape == (48, 48) else "rectangularEdt"].append(time.perf_counter_ns() - before)
        outer = brute_squared(~mask)
        inner = brute_squared(mask)
        expected = np.where(mask, np.sqrt(outer), -np.sqrt(inner))
        require(np.array_equal(actual, expected), "Signed EDT differs from all-site oracle")
        worst = max(worst, float(np.max(np.abs(actual - expected))))
        pixels += mask.size
    edge = np.zeros((33, 41), dtype=bool)
    edge[0, -1] = True
    require(np.array_equal(squared(edge), brute_squared(edge)), "Single corner seed")
    rejects(signed, np.ones((4, 5), dtype=bool))
    rejects(signed, np.zeros((4, 5), dtype=bool))
    rejects(squared, np.zeros((0, 5), dtype=bool))
    rejects(squared, np.zeros((4, 5), dtype=np.int8))
    # 3x3 无传播的局部近邻会在这点截断为 1；真实欧氏距离约 51。
    require(squared(edge)[-1, 0] == 32**2 + 40**2, "Local-blur negative control did not detect")
    return {"samples": len(cases), "weightedRows": weighted_row_oracle(random), "pixels": pixels,
            "maxAbsolutePx": worst, "signMismatches": 0, "terminalBlendError": 0.0}


def shader_reference(codes):
    xy = codes.astype(np.float32) / np.float32(32767)
    height = 1 - np.abs(xy[..., 0]) - np.abs(xy[..., 1])
    bottom = (1 - np.abs(xy[..., ::-1])) * np.where(xy < 0, -np.float32(1), np.float32(1))
    fixed = np.where(height[..., None] < 0, bottom, xy)
    full = np.concatenate((fixed, height[..., None]), axis=1)
    return full / np.linalg.norm(full, axis=1)[:, None]


def direction_checks(random, timings):
    samples = equal_area_directions(100_000, random.random())
    codes = []
    references = []
    timings["oct1000"] = []
    for block in np.array_split(samples, 100):
        start = time.perf_counter_ns()
        code = encode(block)
        result = decode(code)
        timings["oct1000"].append(time.perf_counter_ns() - start)
        codes.append(code)
        references.append(result)
    encoded = np.concatenate(codes)
    decoded = np.concatenate(references)
    changes = degrees(samples, decoded)
    shader = degrees(samples, shader_reference(encoded))
    coarse = np.rint(encoded.astype(np.float64) / 32767 * 127)
    coarse = np.rint(coarse / 127 * 32767).astype(np.int16)
    noisy = degrees(samples, decode(coarse))
    axial = np.concatenate((np.eye(3), -np.eye(3)))
    require(np.array_equal(decode(encode(axial)), axial), "Axis sign and fold mismatch")
    rejects(encode, [[0, 0, 0]])
    rejects(decode, np.array([[0, -32768]], dtype=np.int16))
    require(max(changes) < .045 and max(shader) < .045 and max(noisy) > .045, "Oct16 angular accuracy")
    return {"directions": len(samples), "packedBytesPerVector": encoded.dtype.itemsize * 2,
            "maxDegrees": float(np.max(changes)), "p99Degrees": float(np.quantile(changes, .99)),
            "softwareShaderFloat32MaxDegrees": float(np.max(shader)),
            "oct8x2NegativeMaxDegrees": float(max(noisy))}


def orient_hull(points):
    faces = ConvexHull(points).simplices.astype(np.int64)
    triangles = points[faces]
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    rev = (normal * triangles[:, 0]).sum(axis=1) < 0.0
    faces[rev] = faces[rev, ::-1]
    return faces


def radii(points):
    vals = np.linalg.norm(points, axis=1)
    errors = np.abs(vals - 1.0)
    return {"meanRadius": float(vals.mean()), "meanDriftPct": abs(float(vals.mean()) - 1.0) * 100,
            "meanAbsolutePct": float(errors.mean()) * 100,
            "p99DeviationPct": float(np.quantile(errors, .99)) * 100,
            "worstDeviationPct": float(max(errors)) * 100}


def sphere_case(points, faces, strength, timings):
    before = time.perf_counter_ns()
    adjacency, degree, mass = cotangent(points, faces)
    timings["cotAssembly"].append(time.perf_counter_ns() - before)
    unweighted = adjacency.copy()
    unweighted.data[:] = 1.0
    sum_unweighted = np.asarray(unweighted.sum(axis=1)).ravel()
    pins = np.zeros(len(points), dtype=bool)
    before = time.perf_counter_ns()
    cotan = smooth(points, adjacency, degree, pins, strength=strength)
    timings["taubin20"].append(time.perf_counter_ns() - before)
    umbrella = smooth(points, unweighted, sum_unweighted, pins, strength=strength, taubin=False)
    control = smooth(points, unweighted, sum_unweighted, pins, strength=strength)
    return {"points": len(points), "faces": len(faces), "lambda": strength, "iterations": 20,
            "maxMinMassRatio": float(mass.max() / mass.min()), "cotangent": radii(cotan),
            "uniformOnePass": radii(umbrella), "uniformTaubin": radii(control)}


def geometry_checks(random, timings):
    records = []
    for rows in (8, 9, 10, 11, 12):
        phase = random.random() * 2 * np.pi
        points, faces, _ = sphere(rows, rows * 2, azimuth_bias=phase)
        records.append(sphere_case(points, faces, .15, timings))
    for count in (4096, 16_384):
        points = equal_area_directions(count, random.random())
        angle = np.arctan2(points[:, 1], points[:, 0])
        offset = .25 * np.sin(angle * 3)
        cosine, sine = np.cos(offset), np.sin(offset)
        points[:, :2] = np.stack((points[:, 0] * cosine - points[:, 1] * sine,
                                  points[:, 0] * sine + points[:, 1] * cosine), axis=1)
        records.append(sphere_case(points, orient_hull(points), .5, timings))
    for result in records[:5]:
        require(result["cotangent"]["meanDriftPct"] < .05, "Mean unit radius drift exceeded .05%")
        require(result["uniformOnePass"]["meanDriftPct"] > 8.0, "Uniform shrink control too weak")
    return records


def run(seed, output):
    random = np.random.default_rng(seed)
    timings = defaultdict(list)
    data = {"pid": os.getpid(), "seed": seed, "oct16": direction_checks(random, timings),
            "edt": distance_checks(random, timings), "sphere": geometry_checks(random, timings),
            "samplesNs": timings}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
        stream.write("\n")
    print(json.dumps({"pid": os.getpid(), "seed": seed, "octMax": data["oct16"]["maxDegrees"],
                      "pixels": data["edt"]["pixels"], "edtError": data["edt"]["maxAbsolutePx"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    options = parser.parse_args()
    run(options.seed, options.output)


if __name__ == "__main__":
    main()
