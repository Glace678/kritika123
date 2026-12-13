"""Measure distances between entire triangle surfaces, not just their vertices.

Units follow the input vertices (native rigs: meters). Euclidean distance
to a fixed target set is 1-Lipschitz. The Hausdorff queue subdivides only
patches that can still beat the best witness. RMS is area-weighted, reports
separate lower/upper bounds, and never treats vertices as area samples.
Floating-point bounds include scaling guards; see the proof for limitations.
"""

from dataclasses import dataclass
from heapq import heappop, heappush

import numpy as np
from p10_assets_topology import triangle_normals
from scipy.spatial import cKDTree


def dot(left, right):
    return np.sum(left * right, axis=-1)


def point_segment_squared(points, first, second):
    direction = second - first
    length_squared = dot(direction, direction)
    relative = points - first
    fraction = np.zeros_like(dot(relative, direction))
    np.divide(dot(relative, direction), length_squared, out=fraction, where=length_squared > 0.0)
    fraction = np.clip(fraction, 0.0, 1.0)
    difference = relative - fraction[..., None] * direction
    return dot(difference, difference)


def interior_projection_squared(points, triangles):
    first = triangles[..., 0, :]
    second = triangles[..., 1, :]
    third = triangles[..., 2, :]
    normal = np.cross(second - first, third - first)
    norm_squared = dot(normal, normal)
    height_times_norm = dot(points - first, normal)
    interior = norm_squared > 0.0
    # A component parallel to n vanishes when testing the signed projected edge-side.
    for start, end in ((first, second), (second, third), (third, first)):
        orientation = dot(np.cross(end - start, points - start), normal)
        interior = interior & (orientation >= 0.0)
    result = np.full(interior.shape, np.inf)
    np.divide(height_times_norm**2, norm_squared, out=result, where=interior)
    return result


def point_triangle_squared(points, triangles):
    """Vectorized Voronoi decomposition: plane inside, otherwise nearest segment."""
    result = interior_projection_squared(points, triangles)
    for corner in range(3):
        next_corner = (corner + 1) % 3
        segment = point_segment_squared(points, triangles[..., corner, :], triangles[..., next_corner, :])
        result = np.minimum(result, segment)
    return result


def closest_convex_witness(points, triangles):
    """Construct an actual point in each triangle independently of in/out predicates."""
    first = triangles[:, 0]
    second = triangles[:, 1]
    third = triangles[:, 2]
    along = second - first
    across = third - first
    normal = np.cross(along, across)
    normal_squared = dot(normal, normal)
    relative = points - first
    # Clamp a numerically computed plane projection to valid barycentric coordinates.
    left = safe_fraction(dot(np.cross(relative, across), normal), normal_squared)
    right = safe_fraction(dot(np.cross(along, relative), normal), normal_squared)
    right = np.minimum(right, np.maximum(0.0, 1.0 - left))
    closest = first + left[:, None] * along + right[:, None] * across
    best = dot(points - closest, points - closest)
    for start, end in ((first, second), (second, third), (third, first)):
        edge = end - start
        offset = points - start
        fraction = safe_fraction(dot(offset, edge), dot(edge, edge))
        candidate = start + fraction[:, None] * edge
        squared = dot(points - candidate, points - candidate)
        improves = squared < best
        best[improves] = squared[improves]
        closest[improves] = candidate[improves]
    return closest


def safe_fraction(numerator, denominator):
    result = np.zeros_like(numerator)
    np.divide(numerator, denominator, out=result, where=denominator > 0.0)
    return np.clip(result, 0.0, 1.0)


def triangle_intervals(points, triangles, rounding):
    # Any approximate closest point is fine: upper uses the convex witness,
    # lower uses the supporting half-space perpendicular to that proposed displacement.
    closest = closest_convex_witness(points, triangles)
    direction = points - closest
    radius = np.linalg.norm(direction, axis=1)
    unit = np.divide(
        direction, radius[:, None], out=np.zeros_like(direction), where=radius[:, None] > 1e-100
    )
    gaps = dot(points[:, None, :] - triangles, unit[:, None, :])
    lower = np.maximum(0.0, np.min(gaps, axis=1) - rounding)
    return lower, radius + rounding


class SurfaceIndex:
    """AABB lower bounds plus a convex upper witness exclude provably irrelevant targets."""

    def __init__(self, triangles):
        self.triangles = triangles
        self.lower = triangles.min(axis=1)
        self.upper = triangles.max(axis=1)
        self.vertices = triangles.reshape(-1, 3)
        self.tree = cKDTree(self.vertices)

    def search_pairs(self, points, rounding):
        _, vertex_ids = self.tree.query(points)
        vertex_radius = np.linalg.norm(points - self.vertices[vertex_ids], axis=1)
        pair_points = points[:, None, :]
        offsets = np.maximum(0.0, np.maximum(self.lower - pair_points, pair_points - self.upper))
        box_distance = np.linalg.norm(offsets, axis=-1)
        rows, targets = np.where(box_distance <= vertex_radius[:, None] + 2 * rounding)
        return rows, targets, vertex_radius, vertex_ids // 3

    def nearest(self, points):
        best_distances = np.empty(len(points))
        best_targets = np.empty(len(points), dtype=int)
        for offset, section in self.batches(points):
            rows, targets, best, indices = self.search_pairs(section, 1e-11)
            squared = point_triangle_squared(section[rows], self.triangles[targets])
            distances = np.sqrt(squared)
            best, indices = update_best(best, indices, rows, targets, distances)
            best_distances[offset : offset + len(section)] = best
            best_targets[offset : offset + len(section)] = indices
        return best_distances, best_targets

    def intervals(self, points, rounding):
        lowers = np.empty(len(points))
        uppers = np.empty(len(points))
        witnesses = np.empty(len(points), dtype=int)
        for offset, section in self.batches(points):
            rows, targets, radius, indices = self.search_pairs(section, rounding)
            lower, upper = triangle_intervals(section[rows], self.triangles[targets], rounding)
            # Any excluded triangle is strictly farther than the nearest-vertex witness.
            minimum = radius + rounding
            np.minimum.at(minimum, rows, lower)
            best, indices = update_best(radius + rounding, indices, rows, targets, upper)
            lowers[offset : offset + len(section)] = minimum
            uppers[offset : offset + len(section)] = best
            witnesses[offset : offset + len(section)] = indices
        return lowers, uppers, witnesses

    def batches(self, points):
        batch = max(1, min(256, 65536 // len(self.triangles)))
        for offset in range(0, len(points), batch):
            yield offset, points[offset : offset + batch]


def update_best(best, indices, rows, targets, distances):
    np.minimum.at(best, rows, distances)
    # np.minimum.at uses all duplicates; select the smallest matching triangle ID for stable ties.
    winners = distances == best[rows]
    replacement = np.full(len(best), np.iinfo(np.int64).max, dtype=np.int64)
    np.minimum.at(replacement, rows[winners], targets[winners])
    found = replacement < np.iinfo(np.int64).max
    indices[found] = replacement[found]
    return best, indices


def midpoints(triangles):
    return (triangles + np.roll(triangles, -1, axis=1)) * 0.5


def subdivide(triangles):
    edge_mids = midpoints(triangles)
    first = np.stack((triangles[:, 0], edge_mids[:, 0], edge_mids[:, 2]), axis=1)
    second = np.stack((triangles[:, 1], edge_mids[:, 1], edge_mids[:, 0]), axis=1)
    third = np.stack((triangles[:, 2], edge_mids[:, 2], edge_mids[:, 1]), axis=1)
    return np.concatenate((first, second, third, edge_mids), axis=0)


def broadcast_intervals(points, triangles, rounding):
    shape = np.broadcast_shapes(points.shape[:-1], triangles.shape[:-2])
    point_pairs = np.broadcast_to(points, shape + (3,)).reshape(-1, 3)
    target_pairs = np.broadcast_to(triangles, shape + (3, 3)).reshape(-1, 3, 3)
    lower, upper = triangle_intervals(point_pairs, target_pairs, rounding)
    return lower.reshape(shape), upper.reshape(shape)


def patch_bounds(triangles, index, rounding):
    centroids = triangles.mean(axis=1)
    probes = np.concatenate((triangles, centroids[:, None, :]), axis=1)
    lower_distance, upper_distance, witnesses = index.intervals(probes.reshape(-1, 3), rounding)
    distances = upper_distance.reshape(-1, 4)
    witnesses = index.triangles[witnesses].reshape(-1, 4, 3, 3)
    # A single convex target triangle bounds the entire patch by its three corner distances.
    _, witness_upper = broadcast_intervals(triangles[:, None, :, :], witnesses[:, :, None, :, :], rounding)
    convex_upper = np.min(np.max(witness_upper, axis=2), axis=1)
    # Each probe gives a second bound by adding its farthest distance to a source corner.
    far_corners = np.linalg.norm(probes[:, :, None, :] - triangles[:, None, :, :], axis=-1).max(axis=2)
    lipschitz_upper = np.min(distances + far_corners, axis=1)
    upper = np.minimum(convex_upper, lipschitz_upper) + rounding
    lower = lower_distance.reshape(-1, 4).max(axis=1)
    return lower, np.maximum(upper, lower)


@dataclass(slots=True)
class HausdorffState:
    queue: list
    lower: float = 0.0
    evaluated: int = 0
    pruned_upper: float = 0.0

    def add(self, patches, index, tolerance, rounding):
        lower, upper = patch_bounds(patches, index, rounding)
        self.lower = max(self.lower, float(lower.max()))
        for patch, ceiling in zip(patches, upper):
            self.evaluated += 1
            if ceiling > self.lower + tolerance:
                heappush(self.queue, (-float(ceiling), self.evaluated, patch))
            else:
                self.pruned_upper = max(self.pruned_upper, float(ceiling))

    def top_upper(self):
        pending = self.lower
        if self.queue:
            pending = -self.queue[0][0]
        return max(self.lower, self.pruned_upper, pending)


def directed_hausdorff(source, target_index, tolerance, max_patches, rounding):
    state = HausdorffState([])
    state.add(source, target_index, tolerance, rounding)
    while state.top_upper() - state.lower > tolerance and state.queue:
        budget = (max_patches - state.evaluated) // 4
        if budget <= 0:
            break
        batch = []
        while state.queue and len(batch) < min(24, budget):
            if -state.queue[0][0] <= state.lower + tolerance:
                break
            batch.append(heappop(state.queue)[2])
        if not batch:
            break
        state.add(subdivide(np.asarray(batch)), target_index, tolerance, rounding)
    return {
        "lower": state.lower,
        "upper": state.top_upper(),
        "evaluatedPatches": state.evaluated,
        "withinTolerance": state.top_upper() - state.lower <= tolerance,
    }


def witness_rms_upper(patches, index, witnesses, rounding):
    # Displacement to a convex witness interpolates by barycentric coordinates.
    point_pairs = np.broadcast_to(patches[:, None, :, :], (*witnesses.shape, 3, 3)).reshape(-1, 3)
    triangle_pairs = np.repeat(index.triangles[witnesses.ravel()], 3, axis=0)
    closest = closest_convex_witness(point_pairs, triangle_pairs)
    errors = (point_pairs - closest).reshape(*witnesses.shape, 3, 3)
    vertex_energy = np.sum(errors**2, axis=(-1, -2))
    sum_energy = np.sum(errors.sum(axis=2) ** 2, axis=-1)
    # On a triangle, E[λ_i²] = 1/6 and E[λ_iλ_j] = 1/12 for i != j.
    squared_upper = (vertex_energy + sum_energy) / 12.0
    return np.sqrt(np.min(squared_upper, axis=1)) + rounding


def global_support_lower(patches, centroids, index, witness_ids, rounding):
    targets = index.triangles[witness_ids]
    direction = centroids - closest_convex_witness(centroids, targets)
    magnitude = np.linalg.norm(direction, axis=1, keepdims=True)
    normals = np.divide(direction, magnitude, out=np.zeros_like(direction), where=magnitude > 1e-100)
    lower = np.empty(len(patches))
    for offset, section in index.batches(normals):
        end = offset + len(section)
        source_support = dot(patches[offset:end], section[:, None, :]).min(axis=1)
        target_support = (section @ index.vertices.T).max(axis=1)
        lower[offset:end] = np.maximum(0.0, source_support - target_support - rounding)
    return lower


def directed_rms(source, index, depth, rounding, hausdorff_upper):
    patches = source
    for _ in range(depth):
        patches = subdivide(patches)
    areas = np.linalg.norm(triangle_normals(patches), axis=1) * 0.5
    total = areas.sum()
    if total <= 0:
        raise ValueError("RMS requires positive area in both surfaces")
    centroids = patches.mean(axis=1)
    rms_radius = np.sqrt(np.sum((patches - centroids[:, None, :]) ** 2, axis=(-1, -2)) / 12.0)
    centroid_lower, centroid_upper, witnesses = index.intervals(centroids, rounding)
    # Jensen applied to (d(center) - r)_+², and Minkowski for the matching upper.
    lower = np.maximum(0.0, centroid_lower - rms_radius - rounding)
    lower = np.maximum(lower, global_support_lower(patches, centroids, index, witnesses, rounding))
    _, corner_ids = index.nearest(patches.reshape(-1, 3))
    candidate_witnesses = np.column_stack((witnesses, corner_ids.reshape(-1, 3)))
    witness_upper = witness_rms_upper(patches, index, candidate_witnesses, rounding)
    upper = np.minimum(centroid_upper + rms_radius + rounding, witness_upper)
    upper = np.minimum(upper, hausdorff_upper)
    quadrature = (3.0 * patches + patches.sum(axis=1)[:, None, :]) / 6.0
    node_distances, _ = index.nearest(quadrature.reshape(-1, 3))
    per_patch = (node_distances.reshape(-1, 3) ** 2).mean(axis=1)
    value = np.dot(areas, per_patch) / total
    interval = np.sqrt([np.dot(areas, lower**2) / total, np.dot(areas, upper**2) / total])
    return {
        "value": float(np.sqrt(value)),
        "lower": float(interval[0]),
        "upper": float(interval[1]),
        "patches": len(patches),
    }


def normalized_surfaces(source, target):
    source_triangles = source[0][source[1]]
    target_triangles = target[0][target[1]]
    if not len(source_triangles) or not len(target_triangles):
        raise ValueError("expected nonempty surfaces")
    origin = np.minimum(source_triangles.min(axis=(0, 1)), target_triangles.min(axis=(0, 1)))
    far = np.maximum(source_triangles.max(axis=(0, 1)), target_triangles.max(axis=(0, 1)))
    scale = float(np.linalg.norm(far - origin))
    if scale <= 0.0 or not np.isfinite(scale):
        raise ValueError("invalid surface scale")
    return (source_triangles - origin) / scale, (target_triangles - origin) / scale, scale


def combine_measurements(forward, reverse, forward_rms, reverse_rms, scale, tolerance):
    hausdorff = {key: scale * max(forward[key], reverse[key]) for key in ("lower", "upper")}
    hausdorff["withinTolerance"] = hausdorff["upper"] - hausdorff["lower"] <= tolerance
    rms = {
        key: scale * float(np.sqrt(0.5 * (forward_rms[key] ** 2 + reverse_rms[key] ** 2)))
        for key in ("value", "lower", "upper")
    }
    directions = []
    for distance, error in ((forward, forward_rms), (reverse, reverse_rms)):
        directions.append(
            {
                "hausdorffLower": scale * distance["lower"],
                "hausdorffUpper": scale * distance["upper"],
                "evaluatedPatches": distance["evaluatedPatches"],
                "rms": {key: scale * error[key] for key in ("value", "lower", "upper")},
                "rmsPatches": error["patches"],
            }
        )
    return {
        "hausdorff": hausdorff,
        "tolerance": tolerance,
        "rms": rms,
        "forward": directions[0],
        "reverse": directions[1],
    }


def symmetric_surface_error(source, target, relative_tolerance=5e-4, max_patches=50000, rms_depth=2):
    """Enclose the continuous symmetric maximum and estimate the area RMS with an interval."""
    first, second, scale = normalized_surfaces(source, target)
    if not 1e-10 <= relative_tolerance < 1 or not 0 <= rms_depth <= 4 or max_patches < 1:
        raise ValueError("invalid error tolerance or work budget")
    # Avoid domain-size-dependent comparisons; normalized coordinate magnitude is at most one.
    rounding = 2048.0 * np.finfo(float).eps
    target_index = SurfaceIndex(second)
    source_index = SurfaceIndex(first)
    forward = directed_hausdorff(first, target_index, relative_tolerance, max_patches, rounding)
    reverse = directed_hausdorff(second, source_index, relative_tolerance, max_patches, rounding)
    forward_rms = directed_rms(first, target_index, rms_depth, rounding, forward["upper"])
    reverse_rms = directed_rms(second, source_index, rms_depth, rounding, reverse["upper"])
    return combine_measurements(
        forward, reverse, forward_rms, reverse_rms, scale, relative_tolerance * scale
    )


def directed(source, target):
    """Legacy Phase 9 surface sample statistic (lower witness, never an upper bound)."""
    first, second, scale = normalized_surfaces(source, target)
    probes = np.concatenate((first, midpoints(first), first.mean(axis=1)[:, None, :]), axis=1)
    points = np.unique(probes.reshape(-1, 3), axis=0)
    distances, _ = SurfaceIndex(second).nearest(points)
    return float(distances.max() * scale), len(points)
