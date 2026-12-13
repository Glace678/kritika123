"""Topology-safe Garland–Heckbert simplification for skinned triangle meshes.

Positions are meters at this API; internal coordinates use the input AABB
diagonal as unit length. Plane quadrics score squared distance. Half-edge
links, topology counts, positive normal dot products, and UV orientation
are independent acceptance gates, not soft penalties. Tune candidate costs
in build_quadrics; never loosen the acceptance gates to hit a triangle budget.

Material IDs optionally describe each input face, and reduce() keeps the
matching IDs in lod_materials. Native one-primitive inputs need no face IDs.
"""

from collections import Counter
from dataclasses import dataclass

import numpy as np
from p10_assets_guard import ShapeGuard, WitnessMoves
from p10_assets_surface import directed
from p10_assets_topology import (
    HalfEdgeMesh,
    edge_key,
    geometric_groups,
    split_bowties,
    triangle_normals,
)

__all__ = ["QEM", "directed"]

NORMAL_COSINE_FLOOR = 0.07
TOPOLOGY_INVARIANTS = ("euler", "components", "boundaryLoops")
MIN_NORMAL_MAGNITUDE = 1e-12


def uv_orientation(triangles):
    left = triangles[:, 1] - triangles[:, 0]
    right = triangles[:, 2] - triangles[:, 0]
    return left[:, 0] * right[:, 1] - left[:, 1] * right[:, 0]


def normalize_weights(weight):
    # Equal weights retain stable bone order; only the four exported joints survive.
    leading = np.argsort(-weight, kind="stable")[:4]
    retained = weight[leading]
    result = np.zeros_like(weight)
    result[leading] = retained / retained.sum()
    return result


def validate_input(mesh):
    positions, faces, texture_uv, weights = mesh
    if positions.ndim != 2 or positions.shape[1] != 3 or len(positions) < 3:
        raise ValueError("expected at least three finite 3D points")
    if texture_uv.shape != (len(positions), 2):
        raise ValueError("expected two UV coordinates per point")
    if weights.ndim != 2 or len(weights) != len(positions) or weights.shape[1] < 1:
        raise ValueError("expected bone weights per point")
    if not all(np.isfinite(array).all() for array in (positions, texture_uv, weights)):
        raise ValueError("positions, UV and weights must be finite")
    if np.any(weights < 0) or np.any(weights.sum(axis=1) <= 0):
        raise ValueError("bone weights must be nonnegative and nonempty")
    if not len(faces) or faces.min() < 0 or faces.max() >= len(positions):
        raise ValueError("face index out of range")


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


def preserve_normals(before, original, after):
    before_size = np.linalg.norm(before, axis=1)
    original_size = np.linalg.norm(original, axis=1)
    size = np.linalg.norm(after, axis=1)
    if np.any(np.minimum(size, before_size) <= MIN_NORMAL_MAGNITUDE):
        return False, None
    cosine_previous = np.sum(before * after, axis=1) / (before_size * size)
    cosine_original = np.sum(original * after, axis=1) / (original_size * size)
    smallest_cosine = float(np.clip(min(cosine_previous.min(), cosine_original.min()), -1.0, 1.0))
    return smallest_cosine > NORMAL_COSINE_FLOOR, smallest_cosine


def preserve_uv(before, after):
    orientation = uv_orientation(before)
    next_orientation = uv_orientation(after)
    nonzero = np.abs(orientation) > 1e-12
    return bool(np.all(orientation[nonzero] * next_orientation[nonzero] > 0))


def same_topology(previous, following):
    return all(previous[key] == following[key] for key in TOPOLOGY_INVARIANTS)


@dataclass(slots=True)
class Collapse:
    remove: np.ndarray
    remapped_faces: np.ndarray
    partners: dict
    positions: np.ndarray
    texture_uv: np.ndarray
    min_cosine: float
    min_export_cosine: float
    chart: HalfEdgeMesh
    geometry: HalfEdgeMesh
    witnesses: WitnessMoves | None


class QEM:
    """Build a progressive LOD sequence. Unsafe target counts are reported, not forced."""

    def __init__(self, mesh, materials=None, enforce_phase9_budgets=True):
        validate_input(mesh)
        clean, self.split_fans = split_bowties(mesh)
        world, self.faces, self.texture_uv, self.weights = clean
        self.origin = world.min(axis=0)
        self.span = float(np.linalg.norm(np.ptp(world, axis=0)))
        if not np.isfinite(self.span) or self.span <= 0:
            raise ValueError("invalid mesh AABB diagonal")
        self.world = world.copy()
        self.positions = (world - self.origin) / self.span
        self.chart = HalfEdgeMesh(self.faces)
        self.groups, self.seam_pairs, self.rejected_seam_pairs = geometric_groups(clean, self.chart)
        self.geometry = HalfEdgeMesh(self.groups[self.faces])
        self.materials = self.prepare_materials(materials)
        self.lod_materials = self.materials.copy()
        self.original_faces = len(self.faces)
        self.original_uv = uv_orientation(self.texture_uv[self.faces])
        original_triangles = self.positions[self.faces]
        self.original_normals = triangle_normals(original_triangles)
        self.shape_guard = None
        self.shape_budget = None
        if enforce_phase9_budgets:
            self.shape_guard = ShapeGuard(original_triangles)
        self.initial_chart = self.chart.summary()
        self.initial_geometry = self.geometry.summary()
        self.features = feature_edges(self.geometry, self.faces, self.materials)
        self.initial_material_edges = self.count_material_edges()
        self.quadrics = build_quadrics(
            self.positions, self.groups[self.faces], self.geometry, self.features
        )
        self.rejections = Counter()
        self.merges = 0
        self.paired_uv = 0
        self.min_cosine = 1.0
        self.min_export_cosine = 1.0

    def prepare_materials(self, materials):
        if materials is None:
            return np.zeros(len(self.faces), dtype=np.int64)
        labels = np.asarray(materials)
        if labels.shape != (len(self.faces),) or not np.issubdtype(labels.dtype, np.integer):
            raise ValueError("expected one integer material ID per triangle")
        return labels.copy()

    def count_material_edges(self):
        return sum(
            1 for feature in self.features.values() if len(feature) == 3 and feature[2][0] != feature[2][1]
        )

    def plan(self, candidate):
        source = int(candidate.source)
        destination = int(candidate.destination)
        if not self.geometry.link_condition(source, destination):
            self.rejections["geometricLink"] += 1
            return None
        partners = wedge_partners(source, destination, self.faces, self.groups, self.chart, self.geometry)
        if not partners:
            self.rejections["chartLink"] += 1
            return None
        return self.plan_attributes(candidate, partners)

    def plan_attributes(self, candidate, partners):
        source = int(candidate.source)
        destination = int(candidate.destination)
        involved = self.geometry.fans[source] | self.geometry.fans[destination]
        shared = self.geometry.fans[source] & self.geometry.fans[destination]
        surviving = sorted(involved - shared)
        if not surviving:
            self.rejections["emptyFan"] += 1
            return None
        positions = self.positions.copy()
        positions[self.groups == destination] = candidate.point
        remap = np.arange(len(positions))
        texture_uv = self.texture_uv.copy()
        for source_wedge, destination_wedge in partners.items():
            remap[source_wedge] = destination_wedge
            texture_uv[destination_wedge] = self.blend(
                texture_uv, source_wedge, destination_wedge, candidate
            )
        orientations = self.check_orientations(candidate, surviving, positions, texture_uv, remap)
        if orientations is None:
            return None
        minimum, export_minimum = orientations
        remove = np.zeros(len(self.faces), dtype=bool)
        remove[sorted(shared)] = True
        remapped_faces = remap[self.faces[~remove]]
        witnesses = self.plan_shape(positions, remapped_faces, remove, involved, surviving)
        if self.shape_guard is not None and witnesses is None:
            return None
        if np.unique(self.materials[~remove]).size != np.unique(self.materials).size:
            self.rejections["vanishedMaterial"] += 1
            return None
        topology_pair = self.validate_transition(remapped_faces)
        if topology_pair is None:
            return None
        chart, geometry = topology_pair
        return Collapse(
            remove,
            remapped_faces,
            partners,
            positions,
            texture_uv,
            minimum,
            export_minimum,
            chart,
            geometry,
            witnesses,
        )

    def check_orientations(self, candidate, surviving, positions, texture_uv, remap):
        before = self.faces[surviving]
        after = remap[before]
        safe, minimum = preserve_normals(
            triangle_normals(self.positions[before]),
            self.original_normals[surviving],
            triangle_normals(positions[after]),
        )
        if not safe:
            self.rejections["normal"] += 1
            return None
        export_safe, export_minimum = self.check_export_normals(candidate, before, after, surviving)
        if not export_safe:
            self.rejections["float32Normal"] += 1
            return None
        previous_uv = self.texture_uv[before]
        next_uv = texture_uv[after]
        float_uv_ok = preserve_uv(
            previous_uv.astype(np.float32).astype(float), next_uv.astype(np.float32).astype(float)
        )
        if not preserve_uv(previous_uv, next_uv) or not float_uv_ok:
            self.rejections["uvOrientation"] += 1
            return None
        return minimum, export_minimum

    def check_export_normals(self, candidate, before, after, surviving):
        # glTF positions are float32. Do not accept a geometrically sound double candidate
        # that folds or degenerates when serialized.
        first = self.world[before]
        second = self.world[after]
        second[self.groups[after] == candidate.destination] = self.to_world(candidate)
        first = (first.astype(np.float32).astype(float) - self.origin) / self.span
        second = (second.astype(np.float32).astype(float) - self.origin) / self.span
        return preserve_normals(
            triangle_normals(first), self.original_normals[surviving], triangle_normals(second)
        )

    def plan_shape(self, positions, faces, remove, involved, surviving):
        if self.shape_guard is None:
            return None
        affected = np.zeros(len(self.faces), dtype=bool)
        affected[sorted(involved)] = True
        new_face_ids = np.cumsum(~remove) - 1
        changed = new_face_ids[surviving]
        witnesses = self.shape_guard.plan(affected, positions[faces], changed, self.shape_budget)
        if witnesses is None:
            self.rejections["sampledShapeBudget"] += 1
        return witnesses

    def validate_transition(self, faces):
        try:
            chart = HalfEdgeMesh(faces)
            geometry = HalfEdgeMesh(self.groups[faces])
        except ValueError:
            self.rejections["invalidTopology"] += 1
            return None
        if not same_topology(self.initial_chart, chart.summary()):
            self.rejections["chartTopology"] += 1
            return None
        if not same_topology(self.initial_geometry, geometry.summary()):
            self.rejections["geometricTopology"] += 1
            return None
        return chart, geometry

    @staticmethod
    def blend(attribute, source, destination, candidate):
        fraction = candidate.fraction
        return (1.0 - fraction) * attribute[source] + fraction * attribute[destination]

    def seam_weights(self, candidate, partners):
        updated = {}
        same_skin = {}
        for destination in np.flatnonzero(self.groups == candidate.destination):
            old_weight = tuple(self.weights[destination])
            same_skin.setdefault(old_weight, []).append(destination)
        for source, destination in partners.items():
            mixed = self.blend(self.weights, source, destination, candidate)
            updated[destination] = normalize_weights(mixed)
        for members in same_skin.values():
            proposals = [updated.get(member, self.weights[member]) for member in members]
            if any(not np.array_equal(proposals[0], proposal) for proposal in proposals[1:]):
                # Keep pre-existing equal-skin wedges together even when only one got a partner.
                for member in members:
                    updated[member] = self.weights[member]
        return updated

    def commit(self, candidate, collapse):
        next_world = self.to_world(candidate)
        next_weights = self.seam_weights(candidate, collapse.partners)
        self.faces = collapse.remapped_faces
        self.positions = collapse.positions
        self.texture_uv = collapse.texture_uv
        self.chart = collapse.chart
        self.geometry = collapse.geometry
        self.original_normals = self.original_normals[~collapse.remove]
        self.original_uv = self.original_uv[~collapse.remove]
        self.materials = self.materials[~collapse.remove]
        self.features = feature_edges(self.geometry, self.faces, self.materials)
        self.quadrics[candidate.destination] += self.quadrics[candidate.source]
        destination = self.groups == candidate.destination
        self.world[destination] = next_world
        for wedge, weights in next_weights.items():
            self.weights[wedge] = weights
        if collapse.witnesses is not None:
            self.shape_guard.commit(collapse.witnesses, collapse.remove)
        self.merges += 1
        self.paired_uv += int(len(collapse.partners) > 1)
        self.min_cosine = min(self.min_cosine, collapse.min_cosine)
        self.min_export_cosine = min(self.min_export_cosine, collapse.min_export_cosine)

    def to_world(self, candidate):
        for vertex in (candidate.source, candidate.destination):
            if np.array_equal(candidate.point, self.positions[vertex]):
                return self.world[vertex].copy()
        return candidate.point * self.span + self.origin

    def step(self, target):
        deferred = []
        for candidate in candidate_positions(self.geometry, self.features, self.positions, self.quadrics):
            removed = len(self.geometry.fans[candidate.source] & self.geometry.fans[candidate.destination])
            if len(self.faces) - removed < target:
                deferred.append(candidate)
                continue
            if self.try_placement(candidate):
                return True
        # Interior contractions remove two faces. If no safe exact parity is possible, use
        # at most one fewer face. Never relax a topology, orientation, or shape guard.
        return any(self.try_placement(candidate) for candidate in deferred)

    def try_placement(self, candidate):
        collapse = self.plan(candidate)
        if collapse is None:
            return False
        self.commit(candidate, collapse)
        return True

    def uv_density_change(self):
        old_uv = np.abs(self.original_uv)
        new_uv = np.abs(uv_orientation(self.texture_uv[self.faces]))
        valid = (old_uv > 1e-9) & (new_uv > 1e-9)
        old_area = np.linalg.norm(self.original_normals[valid], axis=1)
        new_area = np.linalg.norm(triangle_normals(self.positions[self.faces[valid]]), axis=1)
        if not np.any(valid):
            return {"measuredFaces": 0, "excludedUvDegenerate": len(valid)}
        factor = (new_uv[valid] / old_uv[valid]) * (old_area / new_area)
        octaves = np.abs(np.log2(factor))
        return {
            "measuredFaces": int(valid.sum()),
            "excludedUvDegenerate": int((~valid).sum()),
            "meanAbsLog2DensityChange": float(np.mean(octaves)),
            "p95AbsLog2DensityChange": float(np.percentile(octaves, 95)),
        }

    def reduce(self, target):
        target = int(target)
        if not 1 <= target <= self.original_faces:
            raise ValueError("triangle target must be between one and original triangle count")
        if self.shape_guard is not None:
            self.shape_budget = self.shape_guard.budget(target / self.original_faces)
        while len(self.faces) > target:
            if not self.step(target):
                break
        used, inverse = np.unique(self.faces, return_inverse=True)
        mesh = self.world[used], inverse.reshape(-1, 3), self.texture_uv[used], self.weights[used]
        self.lod_materials = self.materials.copy()
        info = self.chart.summary()
        info.update(
            geometricTopology=self.geometry.summary(),
            inputChartTopology=self.initial_chart,
            inputGeometricTopology=self.initial_geometry,
            targetTriangles=target,
            targetReached=len(self.faces) <= target,
            merges=self.merges,
            pairedUV=self.paired_uv,
            rejections=sum(self.rejections.values()),
            rejectionBreakdown=dict(self.rejections),
            nativeBowtieVerticesSplit=int(self.split_fans),
            inputSeamPairs=self.seam_pairs,
            rejectedInputSeamPairs=self.rejected_seam_pairs,
            inputMaterialEdges=self.initial_material_edges,
            materialEdges=self.count_material_edges(),
            sampledShapeBudgetNormalized=self.shape_budget,
            normalFlips=0,
            uvOrientationFlips=0,
            degenerateFaces=0,
            overfullEdges=0,
            duplicates=0,
            collapsed=0,
            minAcceptedNormalCosine=self.min_cosine,
            minAcceptedFloat32NormalCosine=self.min_export_cosine,
            uvAreaDensity=self.uv_density_change(),
        )
        return mesh, info
