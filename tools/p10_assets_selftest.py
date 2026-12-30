#!/usr/bin/env python3
"""【模块职责】交叉核对离线拓扑和高精度颜色计算。
【上游入口与下游输出】固定自有样本与明确标准参考；输出结构化误差。
【线程模型与不变量】本地独立计算，非法数据不能产生数值通过。
【安全修改指南】保留原精确控制并校验色域边界。"""

import argparse
import json
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import numpy as np
from p9_qem import QEM, stable_optimizers
from p10_assets_color import ciede2000, color_metrics
from p10_assets_mipmap import (
    box_filter,
    downsample,
    kaiser_taps,
    linear_to_srgb,
    mipmap_chain,
    srgb_to_linear,
)
from p10_assets_surface import SurfaceIndex, symmetric_surface_error, triangle_intervals
from p10_assets_topology import HalfEdgeMesh, split_bowties


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def subtract(left, right):
    return tuple(first - second for first, second in zip(left, right))


def exact_dot(left, right):
    return sum(first * second for first, second in zip(left, right))


def exact_cross(left, right):
    return tuple(
        left[(axis + 1) % 3] * right[(axis + 2) % 3] - left[(axis + 2) % 3] * right[(axis + 1) % 3]
        for axis in range(3)
    )


def exact_segment_squared(point, first, second):
    direction = subtract(second, first)
    relative = subtract(point, first)
    squared = exact_dot(direction, direction)
    if squared == 0:
        return exact_dot(relative, relative)
    fraction = max(0, min(1, exact_dot(relative, direction) / squared))
    difference = subtract(relative, tuple(fraction * value for value in direction))
    return exact_dot(difference, difference)


def exact_triangle_squared(point, triangle):
    point = tuple(map(Fraction, point))
    corners = [tuple(map(Fraction, corner)) for corner in triangle]
    first, second, third = corners
    relative = subtract(point, first)
    along, across = subtract(second, first), subtract(third, first)
    normal = exact_cross(along, across)
    normal_squared = exact_dot(normal, normal)
    if normal_squared:
        left = exact_dot(exact_cross(relative, across), normal)
        right = exact_dot(exact_cross(along, relative), normal)
        if left >= 0 and right >= 0 and left + right <= normal_squared:
            return exact_dot(relative, normal) ** 2 / normal_squared
    return min(exact_segment_squared(point, corners[start - 1], corners[start]) for start in range(3))


def adversarial_triangles():
    generator = np.random.default_rng(102901)
    triangles = generator.random((1200, 3, 3))
    points = generator.random((1200, 3))
    for index, (triangle, point) in enumerate(zip(triangles, points)):
        family = index % 4
        if family == 1:
            triangle[2] = (triangle[0] + triangle[1]) * 0.5 + np.asarray(
                [0.0, 0.0, 10.0 ** (-5 - index % 10)]
            )
        if family == 2:
            triangle[1] = triangle[0]
        if family == 3:
            point[:] = (triangle[0] + triangle[1]) * 0.5 + [0.0, 0.0, (-1) ** index * 1e-15]
    return triangles, points


def test_rational_distances():
    triangles, points = adversarial_triangles()
    padding = 2048 * np.finfo(float).eps
    lower, upper = triangle_intervals(points, triangles, padding)
    exact = [exact_triangle_squared(point, face) for point, face in zip(points, triangles)]
    for index, (bottom, truth_squared, top) in enumerate(zip(lower, exact, upper)):
        inside = Fraction(float(bottom)) ** 2 <= truth_squared <= Fraction(float(top)) ** 2
        require(inside, f"rational point-triangle distance fell outside interval at case {index}")
    # Search pruning is cross-checked against all-target rational minimum, not its own candidates.
    group_size = 8
    search_cases = 64
    max_search_gap = 0.0
    for index in range(search_cases):
        group = triangles[index * group_size : (index + 1) * group_size]
        queries = points[index : index + 2]
        nearest_lower, nearest_upper, _ = SurfaceIndex(group).intervals(queries, padding)
        for query, bottom, top in zip(queries, nearest_lower, nearest_upper):
            truth_squared = min(exact_triangle_squared(query, face) for face in group)
            require(
                Fraction(float(bottom)) ** 2 <= truth_squared <= Fraction(float(top)) ** 2,
                "AABB nearest interval",
            )
            max_search_gap = max(max_search_gap, top - bottom)
    return {
        "exactSingleTriangleCases": len(triangles),
        "exactMultiTriangleQueries": search_cases * 2,
        "maxIntervalWidth": float(np.max(upper - lower)),
        "maxAabbSearchIntervalWidth": float(max_search_gap),
    }


def mesh_at(positions, faces, texture_uv=None):
    positions = np.asarray(positions, dtype=float)
    if texture_uv is None:
        texture_uv = positions[:, :2].copy()
    return positions, np.asarray(faces, dtype=int), texture_uv, np.ones((len(positions), 1))


def test_continuous_error():
    square = np.asarray([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], dtype=float)
    first = mesh_at(square, [(0, 1, 2), (0, 2, 3)])
    second = mesh_at(square + [0, 0, 0.01], [(0, 1, 3), (1, 2, 3)])
    error = symmetric_surface_error(first, second, relative_tolerance=1e-4, rms_depth=2)
    require(error["hausdorff"]["lower"] <= 0.01 <= error["hausdorff"]["upper"], "parallel surface bound")
    require(error["rms"]["lower"] <= 0.01 <= error["rms"]["upper"], "parallel surface RMS bound")
    require(abs(error["rms"]["value"] - 0.01) < 1e-13, "parallel RMS estimate")
    require(error["hausdorff"]["withinTolerance"], "requested bracket")
    flat = mesh_at(square, [(0, 1, 3), (1, 2, 3)])
    same = symmetric_surface_error(first, flat, relative_tolerance=2e-4, rms_depth=1)
    require(same["hausdorff"]["lower"] <= 0 <= same["hausdorff"]["upper"], "remeshed identical square")
    require(same["hausdorff"]["withinTolerance"], "identical square convergence")
    # A source triangle centered over a target ring: all three corners lie on the target,
    # but an interior point has a positive distance. A vertex-only evaluator fails this test.
    ring_positions = [
        (-1, -1, 0),
        (1, -1, 0),
        (1, 1, 0),
        (-1, 1, 0),
        (-0.4, -0.4, 0),
        (0.4, -0.4, 0),
        (0.4, 0.4, 0),
        (-0.4, 0.4, 0),
    ]
    ring_faces = [(0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    ring = mesh_at(ring_positions, ring_faces)
    infill = mesh_at(ring_positions[:4], [(0, 1, 2), (0, 2, 3)])
    hole = symmetric_surface_error(infill, ring, relative_tolerance=1e-4, rms_depth=4)
    require(
        hole["hausdorff"]["lower"] <= 0.4 <= hole["hausdorff"]["upper"],
        "interior maximum over a square hole",
    )
    require(hole["hausdorff"]["withinTolerance"], "interior maximum convergence")
    exact_rms = 0.4**2 / np.sqrt(12)
    require(
        hole["rms"]["lower"] <= exact_rms <= hole["rms"]["upper"], "interior-hole exact area RMS bracket"
    )
    require(abs(hole["rms"]["value"] - exact_rms) < 0.0005, "interior-hole area RMS estimate")
    hole["analyticalRms"] = float(exact_rms)
    return {"parallelSquares": error, "sameSurfaceDifferentDiagonal": same, "interiorSquareHole": hole}


def test_halfedge_counterexamples():
    tetrahedron = HalfEdgeMesh(np.asarray([(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]))
    require(not tetrahedron.link_condition(0, 1), "shared link edge in tetrahedron must block collapse")
    square = HalfEdgeMesh(np.asarray([(0, 1, 2), (0, 2, 3)]))
    require(not square.link_condition(0, 2), "interior chord must not collapse two boundary vertices")
    require(square.link_condition(0, 1), "genuine boundary edge should pass link")
    bowtie = mesh_at([(0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)], [(0, 1, 2), (0, 3, 4)])
    normalized, split = split_bowties(bowtie)
    require(split == 1, "indexed bowtie fan split")
    require(HalfEdgeMesh(normalized[1]).summary()["components"] == 2, "bowtie components")
    for unsafe in ([(0, 1, 2), (0, 1, 3)], [(0, 1, 2), (0, 2, 1)]):
        try:
            HalfEdgeMesh(np.asarray(unsafe))
        except ValueError:
            continue
        raise AssertionError("unsafe indexed topology was accepted")
    return {"specificCounterexamples": 6}


def grid(size, perturbation, seed):
    row, column = np.mgrid[:size, :size]
    generator = np.random.default_rng(seed)
    heights = generator.normal(0.0, perturbation, (size, size))
    vertices = np.stack((row / (size - 1), column / (size - 1), heights), axis=-1).reshape(-1, 3)
    triangles = []
    materials = []
    for row_index in range(size - 1):
        for col_index in range(size - 1):
            first = row_index * size + col_index
            triangles.extend(
                ((first, first + size, first + 1), (first + 1, first + size, first + size + 1))
            )
            materials.extend([row_index // 2] * 2)
    return mesh_at(vertices, triangles), np.asarray(materials, dtype=int)


def test_quantized_mesh():
    raw, _ = grid(5, 0.0, 0)
    world = np.rint(raw[0] * 4).astype(np.int64)
    faces = raw[1]
    chart = world[:, :2].copy()
    world[:, 2] = (world[:, 0] ** 2 + world[:, 1] ** 2) % 3
    bones = np.zeros((len(world), 2), dtype=np.int64)
    bones[np.arange(len(world)), (world[:, 0] + world[:, 1]) % 2] = 1
    integer_mesh = (world, faces, chart, bones)
    float_mesh = tuple(value if index == 1 else value.astype(np.float64)
                       for index, value in enumerate(integer_mesh))
    quantized, stats = QEM(integer_mesh, enforce_phase9_budgets=False).reduce(18)
    reference, _ = QEM(float_mesh, enforce_phase9_budgets=False).reduce(18)
    require(stats["merges"] > 0, "actually simplify the quantized mesh")
    require(all(np.array_equal(a, b) for a, b in zip(quantized, reference)),
            "integer and floating-point representations produce identical LOD attributes")
    require(np.allclose(quantized[3].sum(axis=1), 1), "interpolated skin remains normalized")
    invalid = [(world, faces.astype(float), chart, bones), (world, faces[:, :2], chart, bones)]
    too_large = world.copy()
    too_large[0, 0] = 2**53 + 1
    invalid.append((too_large, faces, chart, bones))
    for malformed in invalid:
        try:
            QEM(malformed, enforce_phase9_budgets=False)
        except ValueError:
            continue
        raise AssertionError("invalid face or inexact integer accepted")
    return {"merges": stats["merges"], "triangles": len(quantized[1]), "attributesMatched": 4}


def test_material_disks():
    cases = []
    for seed in range(12):
        random_mesh, materials = grid(7, 0.015 * (seed % 4), seed)
        simplifier = QEM(random_mesh, materials=materials, enforce_phase9_budgets=False)
        reduced, info = simplifier.reduce(40)
        require(
            info["inputMaterialEdges"] > 0 and info["materialEdges"] > 0, "preserve multi-material boundary"
        )
        require(set(simplifier.lod_materials) == set(materials), "each original material survives")
        require(info["euler"] == 1 and info["boundaryLoops"] == 1, "disk topology")
        require(info["normalFlips"] == 0 and info["minAcceptedNormalCosine"] > 0.0, "normal sign")
        require(info["merges"] > 0 and len(reduced[1]) <= 40, "actual simplification")
        cases.append((len(reduced[1]), info["merges"]))
    return {"seededMaterialDisks": len(cases), "acceptedCollapses": sum(row[1] for row in cases)}


def test_animated_seam_wedges():
    source, _ = grid(7, 0.002, 31)
    positions, faces, texture_uv, _ = source
    split = np.flatnonzero(positions[:, 0] == 0.5)
    wedges = {vertex: len(positions) + index for index, vertex in enumerate(split.tolist())}
    modified_faces = faces.copy()
    faces_above = positions[faces, 0].mean(axis=1) > 0.5
    for face_id in np.flatnonzero(faces_above):
        face = faces[face_id]
        modified_faces[face_id] = [wedges.get(vertex, vertex) for vertex in face]
    weights = np.column_stack((0.2 + 0.6 * positions[:, 1], 0.8 - 0.6 * positions[:, 1]))
    unstitched = (
        np.vstack((positions, positions[split])),
        modified_faces,
        np.vstack((texture_uv, texture_uv[split] + [2, 0])),
        np.vstack((weights, weights[split])),
    )
    simplifier = QEM(unstitched, enforce_phase9_budgets=False)
    reduced, info = simplifier.reduce(35)
    require(
        info["inputSeamPairs"] == 6 and info["pairedUV"] > 0, "exact UV seam had no paired contractions"
    )
    require(info["geometricTopology"]["components"] == 1, "geometry remains stitched")
    require(info["components"] == 2, "atlas charts remain separate")
    seen = {}
    co_located = 0
    for point, uv, skin in zip(reduced[0], reduced[2], reduced[3]):
        key = tuple(point)
        if key in seen:
            previous_uv, previous_skin = seen[key]
            require(abs(uv[0] - previous_uv[0]) > 1.5, "UV charts were blended across an atlas seam")
            require(np.array_equal(skin, previous_skin), "equal-skin seam began to separate in animation")
            co_located += 1
        seen[key] = uv, skin
    require(co_located > 0, "no atlas seam left to inspect")
    return {"pairedCollapses": info["pairedUV"], "remainingCoLocatedEqualSkinWedges": co_located}


def test_regularization():
    origins = np.asarray([(2, 3, 4), (-3, 8, 5)], dtype=float)
    quadrics = np.zeros((2, 4, 4), dtype=float)
    # A rank-one z=2 plane and an extremely weak y=8 plane.
    plane = np.asarray([0, 0, 1, -2])
    quadrics[0] = np.outer(plane, plane)
    weak_plane = np.asarray([0, 1, 0, -8])
    quadrics[1] = 1e-18 * np.outer(weak_plane, weak_plane)
    choices = stable_optimizers(quadrics, origins)
    with localcontext() as context:
        context.prec = 70
        regularized_height = (Decimal(2) + Decimal("1e-7") * Decimal(4)) / (Decimal(1) + Decimal("1e-7"))
    require(
        abs(choices[0, 2] - float(regularized_height)) < 2e-14, "regularized SVD rank-one analytic solution"
    )
    require(np.array_equal(choices[0, :2], origins[0, :2]), "unconstrained tangent stays at midpoint")
    require(np.array_equal(choices[1], origins[1]), "subnormal quadric does not induce nan")
    return {"solves": len(choices), "heightError": float(abs(choices[0, 2] - float(regularized_height)))}


def decimal_transfer(value, decoding):
    with localcontext() as context:
        context.prec = 70
        scalar = Decimal(float(value))
        if decoding:
            if scalar <= Decimal("0.04045"):
                return float(scalar / Decimal("12.92"))
            return float(((scalar + Decimal("0.055")) / Decimal("1.055")) ** Decimal("2.4"))
        if scalar <= Decimal("0.0031308"):
            return float(scalar * Decimal("12.92"))
        return float(Decimal("1.055") * scalar ** (Decimal(1) / Decimal("2.4")) - Decimal("0.055"))


def test_transfer():
    values = np.linspace(0, 1, 300)
    thresholds = np.asarray([0.04045, 0.0031308])
    values = np.concatenate(
        (values, thresholds, np.nextafter(thresholds, 0.0), np.nextafter(thresholds, 1.0))
    )
    decoded = np.asarray([decimal_transfer(value, True) for value in values])
    encoded = np.asarray([decimal_transfer(value, False) for value in values])
    # The supplied decimal breakpoints are treated as the published binary comparison constants.
    # The exact endpoint can differ by the tiny known published branch mismatch, not a wrong power.
    decoding_error = float(np.max(np.abs(decoded - srgb_to_linear(values))))
    encoding_error = float(np.max(np.abs(encoded - linear_to_srgb(values))))
    require(decoding_error < 3e-9 and encoding_error < 3e-8, "IEC transfer high-precision cross-check")
    return {
        "samplesPerDirection": len(values),
        "maxDecodeDifference": decoding_error,
        "maxEncodeDifference": encoding_error,
    }


def high_precision_taps(source, target, out_index, beta=6, lobes=4):
    import mpmath as mp

    with mp.workdps(70):
        scale = mp.mpf(source) / target
        radius = lobes * scale
        center = (mp.mpf(out_index) + mp.mpf("0.5")) * scale - mp.mpf("0.5")
        left = int(mp.ceil(center - radius))
        count = int(mp.ceil(2 * radius)) + 1
        weights = []
        for pixel in range(left, left + count):
            distance = mp.mpf(pixel) - center
            if abs(distance) > radius:
                weights.append(mp.mpf(0))
                continue
            window = mp.besseli(0, beta * mp.sqrt(1 - (distance / radius) ** 2)) / mp.besseli(0, beta)
            weights.append(mp.sinc(mp.pi * distance / scale) * window / scale)
        total = sum(weights)
        combined = np.zeros(source)
        for pixel, weight in zip(range(left, left + count), weights):
            combined[pixel % source] += float(weight / total)
        return combined


def test_kaiser():
    maximum = 0.0
    rows = 0
    for original, reduced in [(64, 32), (63, 31), (47, 16), (32, 8), (7, 2), (3, 1)]:
        taps = kaiser_taps(original, reduced, boundary="wrap")
        for row in (0, reduced // 2, reduced - 1):
            # Multiple wrapped taps may share a texel; compare the actual net weight of every texel.
            combined = np.zeros(original)
            np.add.at(combined, taps.indices[row], taps.weights[row])
            expected = high_precision_taps(original, reduced, row)
            difference = float(np.max(np.abs(combined - expected)))
            require(difference < 3e-14 and abs(combined.sum() - 1) < 1e-14, "Kaiser 70-digit cross-check")
            maximum = max(maximum, difference)
            rows += 1
    return {"referenceRows": rows, "maximumWeightError": maximum}


def test_filter_behaviors():
    odd_grid = np.broadcast_to([0.07, 0.39, 0.81], (9, 13, 3))
    for boundary in ("wrap", "clamp", "reflect"):
        for level in mipmap_chain(odd_grid, boundary=boundary):
            require(np.max(np.abs(level - odd_grid[0, 0])) < 2e-14, "odd-size DC preservation")
    rows, columns = np.mgrid[:16, :16]
    checker = np.repeat(((rows + columns) % 2)[..., None], 3, axis=2)
    filtered = downsample(checker, (8, 8), boundary="wrap")
    perceptual = linear_to_srgb(0.5)
    require(np.max(np.abs(filtered - perceptual)) < 2e-14, "linear-light black-white midpoint")
    require(np.max(np.abs(box_filter(checker, (8, 8)) - 0.5)) < 1e-14, "encoded-space box midpoint")
    alpha_pair = np.asarray([[[1, 0, 0, 0], [0, 1, 0, 1]]], dtype=float)
    output = downsample(alpha_pair, (1, 1), boundary="wrap")[0, 0]
    require(np.allclose(output, [0, 1, 0, 0.5], atol=1e-14), "transparent red cannot bleed into green")
    for invalid in [np.full((2, 2, 3), value) for value in (np.nan, np.inf, -0.01, 1.01, 255)] + [
        np.empty((0, 2, 3))
    ]:
        try:
            color_metrics(invalid, invalid)
        except ValueError:
            continue
        raise AssertionError("invalid encoded color was reported as a metric")
    metrics = color_metrics(filtered, filtered)
    require(metrics["psnrSrgbDb"] is None and metrics["ssimSrgb"] == 1, "identity color metric")
    require(metrics["deltaE00Mean"] == 0.0, "zero identical perceptual error")
    return {"caseFamilies": 4, "sRGBBoxMidpoint": 0.5, "physicalMidpoint": float(perceptual)}


def test_ciede2000(reference_path):
    if reference_path is None:
        return {"status": "External data absent; pass --sharma to test all 34 official pairs"}
    samples = np.loadtxt(reference_path)
    require(samples.shape == (34, 7), "expected 34 supplementary Sharma cases")
    observed = ciede2000(samples[:, :3], samples[:, 3:6])
    reverse = ciede2000(samples[:, 3:6], samples[:, :3])
    error = float(np.max(np.abs(observed - samples[:, 6])))
    require(error < 0.00005 and np.max(np.abs(observed - reverse)) < 1e-12, "Sharma published rounding")
    return {"referencePairs": len(samples), "maximumAbsoluteError": error}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sharma", type=Path, help="official Sharma et al. CIEDE2000 vectors")
    args = parser.parse_args()
    result = {
        "rationalDistances": test_rational_distances(),
        "continuousGeometry": test_continuous_error(),
        "halfEdge": test_halfedge_counterexamples(),
        "quantizedInputs": test_quantized_mesh(),
        "materialsAndTopology": test_material_disks(),
        "regularizedQem": test_regularization(),
        "animatedSeamWedges": test_animated_seam_wedges(),
        "transfer": test_transfer(),
        "kaiser": test_kaiser(),
        "filterBehaviors": test_filter_behaviors(),
        "ciede2000": test_ciede2000(args.sharma),
    }
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
