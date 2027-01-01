"""【模块职责】用曲率选择共边细分，在可靠光滑边采用 PN 控制点并沿折角保护带执行余切光顺。
【上游入口与下游输出】Surface 的原位、UV、皮肤属性输入；输出局部细分网格、来源映射与二面角统计。
【线程模型与不变量】同一结构边的两侧一起分裂，硬边一环不移动；法向劣化时保守拒绝结果。
【安全修改指南（供人类与轻量 AI 阅读）】复跑真网格和折角/接缝反例，不记非法拓扑或未知材质为通过。
"""

from collections import defaultdict
from dataclasses import replace

import numpy as np
from p10_assets_topology import HalfEdgeMesh, edge_key, geometric_groups, split_bowties, triangle_normals

from .cotangent import area_taubin, biharmonic, cotangent, top_four
from .oct import triangle_directions, unit
from .qem8 import crease_edges
from .volume import fair


def _as_float_array(values, label):
    try:
        array = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid surface {label}") from exc
    if not np.isfinite(array).all():
        raise ValueError(f"Surface {label} must be finite")
    return array


def _validate_surface(model):
    positions = _as_float_array(model.positions, "positions")
    if positions.ndim != 2 or positions.shape[1] != 3 or len(positions) == 0:
        raise ValueError("Surface positions must be a non-empty (N, 3) array")
    vertex_count = len(positions)
    normals = _as_float_array(model.normals, "normals")
    if normals.shape != (vertex_count, 3):
        raise ValueError("Surface normals must match positions shape (N, 3)")
    uv = _as_float_array(model.uv, "uv")
    if uv.shape != (vertex_count, 2):
        raise ValueError("Surface uv must have shape (N, 2)")
    faces = np.asarray(model.faces)
    if faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0:
        raise ValueError("Surface faces must be a non-empty (M, 3) integer array")
    if faces.dtype == np.bool_ or not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("Surface faces must use integer indices")
    if int(faces.min()) < 0 or int(faces.max()) >= vertex_count:
        raise ValueError("Surface face index out of bounds")
    faces = faces.astype(np.int64, copy=False)
    materials = np.asarray(model.materials)
    if materials.ndim != 1 or len(materials) != len(faces):
        raise ValueError("Surface materials must be 1D with one entry per face")
    weights = _as_float_array(model.weights, "weights")
    if weights.ndim != 2 or weights.shape[0] != vertex_count:
        raise ValueError("Surface weights must be 2D with one row per vertex")
    return replace(model, positions=positions, normals=normals, uv=uv,
                   faces=faces, materials=materials, weights=weights)


def chart_data(model):
    model = _validate_surface(model)
    count = len(model.positions)
    ids = np.arange(count, dtype=np.int64)[:, None]
    split, fan_count = split_bowties((model.positions, model.faces, model.uv, ids))
    chart = HalfEdgeMesh(split[1])
    follow = split[3].ravel()
    clean = replace(model, positions=split[0], faces=split[1], uv=split[2],
                    normals=model.normals[follow], weights=model.weights[follow])
    groups, paired, rejected = geometric_groups(clean.for_qem(), chart)
    geometry = HalfEdgeMesh(groups[chart.faces])
    if rejected:
        raise ValueError("Ambiguous coincident chart edges; no guessed weld")
    return clean, chart, geometry, groups, fan_count, paired


def restricted_faces(model, geometry):
    creases = crease_edges(model.positions, geometry)
    restricted = set()
    for edge, index in geometry.edges.items():
        half = geometry.halfedges[index]
        if half.twin < 0:
            continue
        other = geometry.halfedges[half.twin]
        if edge in creases or model.materials[half.face] != model.materials[other.face]:
            restricted.update((half.face, other.face))
    return creases, restricted


def group_edges(chart, groups):
    edges = defaultdict(list)
    for first, second in sorted(chart.edges):
        key = edge_key(int(groups[first]), int(groups[second]))
        edges[key].append((first, second))
    return edges


def split_edges(model, chart, geometry, groups, restricted, fraction):
    if not 0 < fraction < 1:
        raise ValueError("Invalid refinement fraction")
    adjacency, degree, mass = cotangent(model.positions, model.faces)
    laplacian = model.positions * degree[:, None] - adjacency @ model.positions
    curvature = np.linalg.norm(laplacian, axis=1) / (2.0 * mass)
    batches = group_edges(chart, groups)
    frozen = set(chart.boundary_vertices)
    frozen.update(model.faces[sorted(restricted)].ravel().tolist())
    ranked = []
    for group, sides in batches.items():
        first, second = sides[0]
        length = np.linalg.norm(model.positions[first] - model.positions[second])
        score = length * (curvature[first] + curvature[second]) / 2.0
        ranked.append((float(score), group))
    ranked.sort(reverse=True)
    number = max(1, int(len(ranked) * fraction))
    chosen = []
    for _, group in ranked[:number]:
        sides = batches[group]
        hard = len(sides) > 1 or group in geometry.boundary
        for edge in sides:
            chosen.append((edge, hard or edge[0] in frozen or edge[1] in frozen))
    return chosen, frozen


def midpoint_geometry(model, chosen):
    source = np.asarray([edge for edge, _ in chosen], dtype=np.int64)
    boundary = np.asarray([protected for _, protected in chosen], dtype=bool)
    start, end = source.T
    left, right = model.positions[start], model.positions[end]
    start_normal, end_normal = model.normals[start], model.normals[end]
    direction = right - left
    tangent_left = direction - (direction * start_normal).sum(axis=1)[:, None] * start_normal
    tangent_right = direction - (direction * end_normal).sum(axis=1)[:, None] * end_normal
    linear = (left + right) * .5
    candidate = linear + (tangent_left - tangent_right) * .125
    candidate[boundary] = linear[boundary]
    return source, boundary, candidate, linear


def refine_indices(faces, mapped):
    result, origins = [], []
    for number, (first, second, third) in enumerate(faces.tolist()):
        edges = [(first, second), (second, third), (third, first)]
        children = [(first, second, third)]
        splits = [mapped.get(edge_key(*edge)) for edge in edges]
        if all(index is not None for index in splits):
            one, two, three = splits
            children = [(first, one, three), (one, second, two), (three, two, third), (one, two, three)]
        else:
            for edge, at in zip(edges, splits):
                if at is not None:
                    children = cut_triangle(children, edge, at)
        result.extend(children)
        origins.extend([number] * len(children))
    return np.asarray(result, dtype=np.int64), np.asarray(origins, dtype=np.int64)


def cut_triangle(children, edge, midpoint):
    output = []
    for child in children:
        if edge[0] not in child or edge[1] not in child:
            output.append(child)
            continue
        for start in range(3):
            first, second, third = child[start], child[(start + 1) % 3], child[(start + 2) % 3]
            if edge_key(first, second) == edge_key(*edge):
                output.extend(((first, midpoint, third), (midpoint, second, third)))
                break
    return output


def _unit_triangle_normals(positions, faces):
    _, areas, good = triangle_directions(positions, faces)
    if not np.all(good):
        raise ValueError("Degenerate triangle cannot define a unit normal")
    return unit(areas)


def _scaled_area_normals(positions, faces):
    points = np.asarray(positions, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("Expected finite mesh positions")
    lo = points.min(axis=0)
    hi = points.max(axis=0)
    span = float(np.max(hi - lo))
    if not np.isfinite(span):
        max_abs = float(np.max(np.abs(points)))
        if max_abs <= 0.0 or not np.isfinite(max_abs):
            return np.zeros_like(points)
        scaled = points / max_abs
    elif span <= 0.0:
        return np.zeros_like(points)
    else:
        scaled = (points - lo) / span
    areas = triangle_normals(scaled[faces])
    summed = np.zeros_like(scaled)
    for column in range(3):
        np.add.at(summed, faces[:, column], areas)
    return summed


def cosine_floor(positions, faces, before):
    if not np.isfinite(positions).all() or not np.isfinite(before).all():
        return -1.0
    _, new, _ = triangle_directions(positions, faces)
    sizes = np.linalg.norm(new, axis=1)
    if not np.isfinite(sizes).all() or np.any(sizes <= 0.0):
        return -1.0
    cosines = np.einsum("ni,ni->n", before, new) / sizes
    if not np.isfinite(cosines).all():
        return -1.0
    return float(np.min(cosines))


def hard_angles(model, result, creases, geometry, midpoints, origins, groups):
    start = _unit_triangle_normals(model.positions, model.faces)
    finish = _unit_triangle_normals(result.positions, result.faces)
    retained = []
    mates = children_by_face(origins)
    for edge in sorted(creases):
        half = geometry.halfedges[geometry.edges[edge]]
        other = geometry.halfedges[half.twin]
        old = edge_angle(start[half.face], start[other.face])
        directions = [decomposed_normals(model, result, number, edge, mates, midpoints, groups, finish)
                      for number in (half.face, other.face)]
        measured = [edge_angle(first, second) for first, second in zip(*directions)]
        if len(measured) != len(directions[0]) or len(measured) != len(directions[1]) or not measured:
            raise ValueError("Crease subdivision mismatch")
        retained.extend(min(value, old) / max(value, old) for value in measured)
    return retained


def children_by_face(origins):
    mapping = defaultdict(list)
    for index, parent in enumerate(origins.tolist()):
        mapping[parent].append(index)
    return mapping


def edge_angle(first, second):
    return float(np.arctan2(np.linalg.norm(np.cross(first, second)), np.dot(first, second)))


def decomposed_normals(source, result, parent, edge, mates, mids, groups, normals):
    by_group = {int(groups[index]): int(index) for index in source.faces[parent]}
    left, right = (by_group[vertex] for vertex in edge)
    center = mids.get(edge_key(left, right))
    segments = ((left, right),) if center is None else ((left, center), (center, right))
    result_rows = []
    for first, second in segments:
        choices = [index for index in mates[parent] if {first, second}.issubset(result.faces[index])]
        if len(choices) != 1:
            raise ValueError("Could not match each creased edge with its new face")
        result_rows.append(normals[choices[0]])
    return result_rows


def normal_field(positions, faces, fixed, previous):
    points = np.asarray(positions, dtype=np.float64)
    pinned = np.asarray(fixed, dtype=bool)
    if pinned.shape != (len(points),):
        raise ValueError("Need one pin flag per vertex")
    result = np.zeros_like(points, dtype=np.float64)
    free = ~pinned
    if np.any(free):
        summed = _scaled_area_normals(points, faces)
        free_norms = np.linalg.norm(summed[free], axis=1)
        if not np.isfinite(free_norms).all() or np.any(free_norms <= 1e-12):
            raise ValueError("Cannot recover a unique geometric normal")
        result[free] = unit(summed[free])
    if np.any(pinned):
        result[pinned] = unit(previous[pinned])
    return result


def _pinned_normals(model, ends, pins, positions, faces):
    count = len(model.positions)
    normals = np.zeros((len(positions), 3), dtype=np.float64)
    orig_pins = pins[:count]
    if np.any(orig_pins):
        normals[:count][orig_pins] = unit(model.normals[orig_pins])
    mid_pins = pins[count:]
    if not np.any(mid_pins):
        return normals
    mid_indices = np.flatnonzero(mid_pins) + count
    mid_avg = model.normals[ends[mid_pins]].mean(axis=1)
    mid_norms = np.linalg.norm(mid_avg, axis=1)
    good = np.isfinite(mid_norms) & (mid_norms > 1e-12)
    if np.any(good):
        normals[mid_indices[good]] = unit(mid_avg[good])
    if np.any(~good):
        summed = _scaled_area_normals(positions, faces)
        fallback = summed[mid_indices[~good]]
        fallback_norms = np.linalg.norm(fallback, axis=1)
        if not np.isfinite(fallback_norms).all() or np.any(fallback_norms <= 1e-12):
            raise ValueError("Cannot recover a unique pinned midpoint normal")
        normals[mid_indices[~good]] = unit(fallback)
    return normals


def constrain_motion(base, proposal, faces, reference):
    for factor in (1.0, .5, .25, .125, .0625, 0.0):
        positions = base.copy() if factor == 0.0 else base + (proposal - base) * factor
        cosine = cosine_floor(positions, faces, reference)
        if cosine > .07:
            return positions, factor, cosine
    raise ValueError("Refined mesh reverses a source triangle")


def sync_seam_weights(model, groups, ends, weights, count):
    # 只对有共边证明、源权重完全一致的一组细分点共享权重；不推断不同蒙皮层的边界语义。
    candidates = defaultdict(list)
    for index, edge in enumerate(ends):
        sorted_vertices = sorted(edge, key=lambda vertex: groups[vertex])
        key = tuple(int(groups[vertex]) for vertex in sorted_vertices)
        signature = tuple(model.weights[sorted_vertices].ravel())
        candidates[key, signature].append(count + index)
    pairs = 0
    discrepancy = 0.0
    for members in candidates.values():
        if len(members) < 2:
            continue
        average = weights[members].mean(axis=0, keepdims=True)
        weaker = float(np.max(np.abs(weights[members] - average)))
        discrepancy = max(discrepancy, weaker)
        common, _ = top_four(average)
        weights[members] = common
        pairs += len(members) - 1
    return pairs, discrepancy


def filter_positions(base, pn, adjacency, degree, mass, pins, faces, reference, rounds, conserve_volume):
    if not conserve_volume:
        smoothed = area_taubin(pn, adjacency, degree, mass, pins, rounds=rounds)
        positions, smoothing_factor, cosine = constrain_motion(pn, smoothed, faces, reference)
        return positions, smoothing_factor, cosine, None
    positions, report = fair(base, pn, faces, adjacency, degree, pins, rounds)
    cosine = cosine_floor(positions, faces, reference)
    if cosine <= .07:
        raise ValueError("Projected shell lost a source face orientation")
    return positions, 1.0, cosine, report


def refine(source, fraction=.35, rounds=20, *, conserve_volume=False):
    model, chart, geometry, groups, fan_count, paired = chart_data(source)
    if conserve_volume and chart.boundary:
        raise ValueError("Signed volume requires a closed indexed shell; refuses to bridge chart boundaries")
    creases, restricted = restricted_faces(model, geometry)
    selected, frozen = split_edges(model, chart, geometry, groups, restricted, fraction)
    count = len(model.positions)
    if count + len(selected) > 65535:
        raise ValueError("Refinement would exceed the verified 16-bit vertex bound")
    ends, fixed, candidate, linear = midpoint_geometry(model, selected)
    mapped = {edge: count + index for index, (edge, _) in enumerate(selected)}
    faces, origins = refine_indices(model.faces, mapped)
    reference = _unit_triangle_normals(model.positions, model.faces)[origins]
    base = np.concatenate((model.positions, linear))
    proposed = np.concatenate((model.positions, candidate))
    pn, pn_factor, _ = constrain_motion(base, proposed, faces, reference)
    pins = np.concatenate((np.isin(np.arange(count), sorted(frozen)), fixed))
    adjacency, degree, mass = cotangent(pn, faces)
    positions, smoothing_factor, cosine, volume_report = filter_positions(
        base, pn, adjacency, degree, mass, pins, faces, reference, rounds, conserve_volume)
    tex = np.concatenate((model.uv, model.uv[ends].mean(axis=1)))
    normal = _pinned_normals(model, ends, pins, positions, faces)
    normal = normal_field(positions, faces, pins, normal)
    weights = np.concatenate((model.weights, model.weights[ends].mean(axis=1)))
    weight_metrics = None
    if model.has_skin:
        previous = np.arange(len(positions)) < count
        weights, weight_metrics = biharmonic(adjacency, degree, mass, weights, previous)
        seam_pairs, unsynced = sync_seam_weights(model, groups, ends, weights, count)
        weight_metrics.update(verifiedEqualSkinSeamPairs=seam_pairs, maxPreSyncSeamWeightDelta=unsynced)
    refined = replace(model, positions=positions, faces=faces, uv=tex,
                      normals=normal, weights=weights, materials=model.materials[origins])
    angles = hard_angles(model, refined, creases, geometry, mapped, origins, groups)
    report = {"sourceVertices": count, "vertices": len(positions), "sourceTriangles": len(model.faces),
              "triangles": len(faces), "selectedWedges": len(selected), "refinementFraction": fraction,
              "unsafeFansSplitWithoutMoving": fan_count, "pairedSourceSeams": paired,
              "pinVertices": int(sum(pins)),
              "pnInfluence": pn_factor, "taubinInfluence": smoothing_factor, "minNormalCosine": cosine,
              "hardCreases": len(creases), "measuredCreaseSegments": len(angles),
              "minimumCreaseRetention": min(angles) if angles else None,
              "weightDiagnostics": weight_metrics}
    if volume_report is not None:
        report["closedShellVolume"] = volume_report
    return refined, report
