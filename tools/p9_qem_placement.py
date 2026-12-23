"""【模块职责】计算蒙皮网格的边折叠候选、代价与 UV 接缝配对。
【上游入口与下游输出】p9_qem 的逐级 LOD 简化器传入几何/材质，按稳定顺序返回候选。
【线程模型与不变量】无共享状态；钉扎特征、材质边与接缝拓扑，不改业务预算。
【安全修改指南】改变候选前复跑整数/浮点等价、材质和拓扑自测。
"""

from dataclasses import dataclass

import numpy as np
from p10_assets_topology import HalfEdgeMesh, edge_key, triangle_normals

MIN_NORMAL_MAGNITUDE = 1e-12


def plane_outer(normals, points):
    offset = -np.sum(normals * points, axis=-1)
    planes = np.concatenate((normals, offset[..., None]), axis=-1)
    return planes[..., :, None] * planes[..., None, :]


def feature_edges(geometry, chart_faces, materials):
    features = {}
    for edge, halfedge_id in geometry.edges.items():
        halfedge = geometry.halfedges[halfedge_id]
        if halfedge.twin < 0:
            features[edge] = ("boundary",)
            continue
        other = geometry.halfedges[halfedge.twin]
        face = chart_faces[halfedge.face]
        twin_face = chart_faces[other.face]
        edge_offset = halfedge_id % 3
        twin_offset = halfedge.twin % 3
        same_origin = face[edge_offset] == twin_face[(twin_offset + 1) % 3]
        same_destination = face[(edge_offset + 1) % 3] == twin_face[twin_offset]
        seam = not (same_origin and same_destination)
        material = materials[halfedge.face] != materials[other.face]
        if seam or material:
            # Material pair identity prevents collapsing through a junction of material regions.
            material_pair = edge_key(materials[halfedge.face], materials[other.face])
            features[edge] = ("interface", bool(seam), material_pair)
    return features


def features_at_vertices(features):
    by_vertex = {}
    for (first, second), category in features.items():
        by_vertex.setdefault(first, []).append(category)
        by_vertex.setdefault(second, []).append(category)
    return by_vertex


def penalty_plane(direction, face_normal, start):
    normal = np.cross(direction, face_normal)
    magnitude = np.linalg.norm(normal)
    if magnitude <= MIN_NORMAL_MAGNITUDE:
        raise ValueError("cannot form feature plane from a zero-length edge")
    return plane_outer(normal / magnitude, start)


def build_quadrics(points, faces, geometry, features):
    triangles = points[faces]
    normals = triangle_normals(triangles)
    areas_twice = np.linalg.norm(normals, axis=1)
    if np.any(areas_twice <= MIN_NORMAL_MAGNITUDE):
        raise ValueError("input contains degenerate or numerically unresolvable triangles")
    unit_normals = normals / areas_twice[:, None]
    face_quadrics = plane_outer(unit_normals, triangles[:, 0]) * (0.5 * areas_twice[:, None, None])
    quadrics = np.zeros((len(points), 4, 4))
    for corner in range(3):
        np.add.at(quadrics, faces[:, corner], face_quadrics)
    for (first, second), category in features.items():
        halfedge = geometry.halfedges[geometry.edges[first, second]]
        direction = points[second] - points[first]
        adjacent_faces = [halfedge.face]
        if halfedge.twin >= 0:
            adjacent_faces.append(geometry.halfedges[halfedge.twin].face)
        feature_quadric = np.zeros((4, 4))
        for face_id in adjacent_faces:
            feature_quadric += penalty_plane(direction, unit_normals[face_id], points[first])
        strength = 2.0
        if category != ("boundary",):
            strength = 4.0
        feature_quadric *= strength * np.dot(direction, direction)
        quadrics[first] += feature_quadric
        quadrics[second] += feature_quadric
    return quadrics


def stable_optimizers(quadrics, midpoint):
    # Solve for a displacement from the midpoint; the homogeneous coordinate is always one.
    spatial = quadrics[:, :3, :3]
    gradient = np.einsum("bij,bj->bi", spatial, midpoint) + quadrics[:, :3, 3]
    left, values, right = np.linalg.svd(spatial, full_matrices=False)
    ridge = np.maximum(1e-12, 1e-7 * values[:, :1])
    inverse_values = 1.0 / (values + ridge)
    modes = np.einsum("bji,bj->bi", left, -gradient) * inverse_values
    return midpoint + np.einsum("bji,bj->bi", right, modes)


def segment_optimizers(quadrics, first, second):
    # Restrict the same regularized problem to p(t) = p0 + t * (p1 - p0), 0 <= t <= 1.
    vector = second - first
    spatial = quadrics[:, :3, :3]
    projected = np.einsum("bji,bj->bi", spatial, vector)
    midpoint = (first + second) * 0.5
    ridge = 1e-7 * np.linalg.norm(spatial, axis=(1, 2)) + 1e-12
    numerator = np.sum((first * projected) + vector * quadrics[:, :3, 3], axis=1)
    numerator += ridge * np.sum(vector * (first - midpoint), axis=1)
    denominator = np.sum(vector * projected, axis=1) + ridge * np.sum(vector**2, axis=1)
    fraction = np.clip(-numerator / denominator, 0.0, 1.0)
    return first + fraction[:, None] * vector


@dataclass(frozen=True, slots=True)
class Placement:
    source: int
    destination: int
    point: np.ndarray
    fraction: float


def choose_direction(edge, features, incident):
    first, second = edge
    left = incident.get(first, ())
    right = incident.get(second, ())
    category = features.get(edge)
    if category is None:
        if left and right:
            return None
        if left:
            return second, first, "pin"
        if right:
            return first, second, "pin"
        return first, second, "free"
    # A corner, junction, or short interface is pinned and may only be the destination.
    first_simple = len(left) == 2 and all(kind == category for kind in left)
    second_simple = len(right) == 2 and all(kind == category for kind in right)
    if first_simple and second_simple:
        return first, second, "segment"
    if first_simple:
        return first, second, "pin"
    if second_simple:
        return second, first, "pin"
    return None


def candidate_positions(geometry, features, points, quadrics):
    incident = features_at_vertices(features)
    choices = []
    for edge in sorted(geometry.edges):
        choice = choose_direction(edge, features, incident)
        if choice is not None:
            choices.append(choice)
    if not choices:
        return
    source = np.asarray([entry[0] for entry in choices])
    destination = np.asarray([entry[1] for entry in choices])
    first = points[source]
    second = points[destination]
    midpoint = (first + second) * 0.5
    matrices = quadrics[source] + quadrics[destination]
    segment = segment_optimizers(matrices, first, second)
    free = stable_optimizers(matrices, midpoint)
    direction = second - first
    lengths_squared = np.sum(direction**2, axis=1)
    empty = np.ones((len(first), 1))
    proposals = scored_placements(choices, first, second, midpoint, free, segment)
    all_candidates = []
    for valid, positions in proposals:
        fractions = np.sum((positions - first) * direction, axis=1) / lengths_squared
        fractions = np.clip(fractions, 0, 1)
        homogeneous = np.concatenate((positions, empty), axis=1)
        costs = np.einsum("bi,bij,bj->b", homogeneous, matrices, homogeneous)
        costs = np.maximum(costs, 0) + 0.00012 * lengths_squared
        for index in np.flatnonzero(valid):
            placement = Placement(source[index], destination[index], positions[index], fractions[index])
            all_candidates.append((costs[index], placement))
    for _, candidate in sorted(all_candidates, key=lambda item: item[0]):
        yield candidate


def scored_placements(choices, first, second, midpoint, free, segment):
    modes = np.asarray([entry[2] for entry in choices])
    # Do not use unstable far-away free optimizers in sliver neighborhoods.
    trust_region = np.linalg.norm(free - midpoint, axis=1) <= np.linalg.norm(second - first, axis=1)
    return [
        ((modes == "free") & trust_region, free),
        (modes != "pin", segment),
        (modes != "pin", midpoint),
        (modes != "pin", first),
        (np.ones(len(modes), dtype=bool), second),
    ]


def wedge_partners(source, destination, faces, groups, chart, geometric):
    partners = {}
    shared_faces = geometric.fans[source] & geometric.fans[destination]
    for face_id in shared_faces:
        face = faces[face_id]
        geometry_face = groups[face]
        source_wedge = int(face[geometry_face == source][0])
        destination_wedge = int(face[geometry_face == destination][0])
        if partners.get(source_wedge, destination_wedge) != destination_wedge:
            return None
        partners[source_wedge] = destination_wedge
    if len(set(partners.values())) != len(partners):
        return None
    used_source_wedges = {vertex for vertex in chart.fans if groups[vertex] == source}
    if used_source_wedges != partners.keys():
        return None
    if not all(chart.link_condition(first, second) for first, second in partners.items()):
        return None
    if not compatible_wedge_sequence(faces, partners):
        return None
    return partners


def compatible_wedge_sequence(faces, partners):
    # A geometric edge has at most two face wedges. When they are both present,
    # re-check the second link after the first chart contraction. Individual checks
    # on the old chart would not by themselves justify a simultaneous contraction.
    if len(partners) == 1:
        return True
    (first_source, first_destination), (second_source, second_destination) = sorted(partners.items())
    source_rows = np.any(faces == first_source, axis=1)
    destination_rows = np.any(faces == first_destination, axis=1)
    intermediate_faces = faces[~(source_rows & destination_rows)].copy()
    intermediate_faces[intermediate_faces == first_source] = first_destination
    try:
        intermediate = HalfEdgeMesh(intermediate_faces)
    except ValueError:
        return False
    return intermediate.link_condition(second_source, second_destination)
