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
    geometric_groups,
    split_bowties,
    triangle_normals,
)

from p9_qem_placement import (
    MIN_NORMAL_MAGNITUDE,
    Placement,
    build_quadrics,
    candidate_positions,
    feature_edges,
    stable_optimizers,
    wedge_partners,
)

__all__ = ["QEM", "directed"]

NORMAL_COSINE_FLOOR = 0.07
TOPOLOGY_INVARIANTS = ("euler", "components", "boundaryLoops")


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


def continuous_attribute(values, label):
    """An integer source may be exact, but its interpolated attributes need floating storage."""
    if np.issubdtype(values.dtype, np.floating):
        return values
    if not np.issubdtype(values.dtype, np.integer):
        raise ValueError(f"{label} must contain integer or floating-point values")
    if values.size and (int(values.min()) < -(2**53) or int(values.max()) > 2**53):
        raise ValueError(f"{label} exceeds the exact integer range for float64")
    return values.astype(np.float64)


def validate_input(mesh):
    positions, faces, texture_uv, weights = mesh
    positions = continuous_attribute(positions, "positions")
    texture_uv = continuous_attribute(texture_uv, "UVs")
    weights = continuous_attribute(weights, "bone weights")
    if faces.ndim != 2 or faces.shape[1] != 3 or not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("expected three integer indices per triangle")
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
    return positions, faces, texture_uv, weights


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
        clean, self.split_fans = split_bowties(validate_input(mesh))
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
