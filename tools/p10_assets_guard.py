"""Phase 9's sampled shape budgets, retained as hard acceptance guards.

These are NOT the continuous Phase 10 Hausdorff bounds. Keep a supporting
triangle for every original probe, and reassign it only when its current
face changes. Check all new probes against the original surface as well.
Coordinates have already been normalized to the original AABB diagonal.
"""

from dataclasses import dataclass

import numpy as np
from p10_assets_surface import SurfaceIndex, midpoints, point_triangle_squared


def sample_points(triangles):
    points = np.concatenate((triangles, midpoints(triangles), triangles.mean(axis=1)[:, None, :]), axis=1)
    return points.reshape(-1, 3)


@dataclass(slots=True)
class WitnessMoves:
    probes: np.ndarray
    new_faces: np.ndarray


class ShapeGuard:
    def __init__(self, original):
        self.reference_points = sample_points(original)
        self.reference_surface = SurfaceIndex(original)
        self.anchors = np.arange(len(original)).repeat(7)

    @staticmethod
    def budget(ratio):
        if ratio > 0.4:
            return 0.00795
        if ratio > 0.2:
            return 0.01995
        return 0.055

    def plan(self, affected, live, changed, limit):
        changed_triangles = live[changed]
        reverse, _ = self.reference_surface.nearest(sample_points(changed_triangles))
        if np.any(reverse > limit):
            return None
        # Unaffected source witnesses still support their probes and require no new search.
        probes = np.flatnonzero(affected[self.anchors])
        positions = self.reference_points[probes]
        if not len(probes):
            return WitnessMoves(probes, np.empty(0, dtype=int))
        distance, witnesses = self.reassign(positions, live, changed, changed_triangles, limit)
        if np.any(distance > limit):
            return None
        return WitnessMoves(probes, witnesses)

    @staticmethod
    def reassign(points, live, changed, changed_triangles, limit):
        squared = point_triangle_squared(points[:, None, :], changed_triangles[None, ...])
        first_choice = np.argmin(squared, axis=1)
        distance = np.sqrt(squared[np.arange(len(points)), first_choice])
        witnesses = changed[first_choice]
        outside = distance > limit
        if np.any(outside):
            distance[outside], witnesses[outside] = SurfaceIndex(live).nearest(points[outside])
        return distance, witnesses

    def commit(self, moves, removed):
        replacement = np.cumsum(~removed) - 1
        self.anchors = replacement[self.anchors]
        self.anchors[moves.probes] = moves.new_faces
