"""【模块职责】在显式选择的闭合网格上约束余切 Taubin 的有向体积，同时保持固定顶点与面朝向。
【上游入口与下游输出】使用闭合拓扑、线性细分参考和冻结余切算子；输出位置及每轮实际误差。
【线程模型与不变量】只校验单个闭合有向连通体；从不封口、不重缩放顶点、不开关原默认路径。
【安全修改指南（供人类与轻量 AI 阅读）】投影是加约束的新路径，不能当成纯 Taubin 公式通过或补造实机证明。
"""

from dataclasses import dataclass

import numpy as np
from p10_assets_topology import HalfEdgeMesh

from .cotangent import smooth

RELATIVE_VOLUME = 1e-10
CORRECTION_ALTITUDE_FRACTION = 1 / 8
NORMAL_COSINE_FLOOR = .07


def check(condition, message):
    if not condition:
        raise ValueError(message)


def triangles(points, faces):
    raw = points[faces]
    edge_first, edge_second = raw[:, 1] - raw[:, 0], raw[:, 2] - raw[:, 0]
    return raw, np.cross(edge_first, edge_second)


def volume(points, faces):
    hood = points[faces]
    triple = np.einsum("fi,fi->f", hood[:, 0], np.cross(hood[:, 1], hood[:, 2]))
    return float(np.sum(triple, dtype=np.float64) / 6)


def gradient(points, faces):
    positions = points[faces]
    derivative = np.zeros_like(points)
    for corner in range(3):
        cross = np.cross(positions[:, (corner + 1) % 3], positions[:, (corner + 2) % 3]) / 6
        np.add.at(derivative, faces[:, corner], cross)
    return derivative


def correction_radius(points, faces, absolute_normals):
    mesh = points[faces]
    limits = np.full(len(points), np.inf)
    opposite = np.linalg.norm(mesh - np.roll(mesh, -1, axis=1), axis=2)
    heights = absolute_normals[:, None] / np.roll(opposite, -1, axis=1)
    for corner in range(3):
        np.minimum.at(limits, faces[:, corner], heights[:, corner])
    return limits * CORRECTION_ALTITUDE_FRACTION


@dataclass(frozen=True, slots=True)
class Domain:
    faces: np.ndarray
    origin: np.ndarray
    scale: float
    target: float
    normals: np.ndarray
    altitude_limit: np.ndarray

    def normal_cosine(self, points):
        _, normals = triangles(points, self.faces)
        norm = np.linalg.norm(normals, axis=1)
        if np.any(norm <= 1e-14):
            return -1.0
        directions = np.einsum("fi,fi->f", normals, self.normals) / norm
        return float(np.min(directions))

    def normalize(self, positions):
        return (positions - self.origin) / self.scale


def closed_domain(reference, indices):
    points = np.asarray(reference, dtype=np.float64)
    faces = np.asarray(indices)
    check(points.ndim == 2 and points.shape[1] == 3 and np.isfinite(points).all(), "Finite reference required")
    indices_ok = faces.ndim == 2 and faces.shape[1] == 3 and len(faces) >= 4 and faces.dtype.kind in "iu"
    check(indices_ok and faces.min() >= 0 and faces.max() < len(points), "Invalid triangular shell")
    topology = HalfEdgeMesh(faces)
    check(not topology.boundary, "Signed volume requires a closed shell; original boundaries were not welded")
    one_shell = topology.summary()["components"] == 1
    check(one_shell and len(topology.fans) == len(points), "Single complete shell required")
    origin = points.mean(axis=0)
    scale = float(np.linalg.norm(np.ptp(points, axis=0)))
    check(scale > 0 and np.isfinite(scale), "Invalid closed-shell scale")
    normalized = (points - origin) / scale
    _, normals = triangles(normalized, faces)
    norms = np.linalg.norm(normals, axis=1)
    check(np.all(norms > 1e-14), "Near-zero shell triangle")
    target = volume(normalized, faces)
    check(target > 1e-13, "Expected outward-oriented shell with resolvable signed volume")
    radius = correction_radius(normalized, faces, norms)
    return Domain(faces.copy(), origin, scale, target, normals / norms[:, None], radius)


def improving_step(domain, current, initial, fixed, residual):
    direction = gradient(current, domain.faces)
    direction[fixed] = 0
    derivative = float(np.einsum("ij,ij->", direction, direction))
    check(derivative > 1e-24, "Insufficient free signed-volume gradient")
    delta = -residual * direction / derivative
    for exponent in range(9):
        trial = current + delta * (2.0 ** -exponent)
        moved = np.linalg.norm(trial - initial, axis=1)
        if np.any(moved > domain.altitude_limit) or domain.normal_cosine(trial) <= NORMAL_COSINE_FLOOR:
            continue
        if abs(volume(trial, domain.faces) - domain.target) < abs(residual):
            return trial
    raise ValueError("Closed-shell volume projection could not improve within orientation and correction bounds")


def project(domain, proposed, fixed):
    source = np.asarray(proposed, dtype=np.float64)
    fixed = np.asarray(fixed)
    check(source.shape == (len(domain.altitude_limit), 3), "Projection point count")
    check(fixed.shape == (len(source),) and fixed.dtype == np.bool_, "Explicit Boolean projection pins needed")
    current = domain.normalize(source)
    check(np.isfinite(current).all(), "Invalid candidate")
    check(domain.normal_cosine(current) > NORMAL_COSINE_FLOOR, "Candidate reverses a source shell face")
    initial = current.copy()
    for count in range(12):
        residual = volume(current, domain.faces) - domain.target
        if abs(residual) <= domain.target * RELATIVE_VOLUME:
            actual = current * domain.scale + domain.origin
            actual[fixed] = source[fixed]
            return checked_result(domain, source, actual, count)
        current = improving_step(domain, current, initial, fixed, residual)
    raise ValueError("Closed-shell volume projection exhausted its iteration budget")


def checked_result(domain, source, actual, count):
    normalized = domain.normalize(actual)
    signed = volume(normalized, domain.faces)
    error = signed / domain.target - 1.0
    tolerance = 2 * RELATIVE_VOLUME
    check(abs(error) <= tolerance, "Precision loss after restoring source coordinates")
    cosine = domain.normal_cosine(normalized)
    check(cosine > NORMAL_COSINE_FLOOR, "Restored shell loses source orientation")
    return actual, {"relativeSignedVolumeDrift": error, "projectionIterations": count,
                    "minOriginalNormalCosine": cosine,
                    "maxCorrectionSourceUnits": float(np.max(np.linalg.norm(actual - source, axis=1)))}


def float32_volume_drift(domain, current):
    with np.errstate(over="ignore"):
        quantized32 = current.astype(np.float32)
    if not np.isfinite(quantized32).all():
        return None
    quantized = domain.normalize(quantized32.astype(np.float64))
    drift = volume(quantized, domain.faces) / domain.target - 1.0
    return drift if np.isfinite(drift) else None


def world_target_volume(domain):
    with np.errstate(over="ignore"):
        scaled = float(np.float64(domain.target) * (np.float64(domain.scale) ** 3))
    return scaled if np.isfinite(scaled) else None


def fair(reference, positions, faces, adjacency, degree, pins, rounds=20):
    ref = np.asarray(reference, dtype=np.float64)
    domain = closed_domain(ref, faces)
    fixed = np.asarray(pins, dtype=bool)
    values = np.asarray(positions, dtype=np.float64)
    check(values.shape == ref.shape and fixed.shape == (len(ref),), "Invalid closed-shell shapes")
    check(type(rounds) is int and 0 <= rounds <= 100, "Invalid iteration request")
    check(np.array_equal(values[fixed], ref[fixed]), "Pinned positions differ before volume projection")
    frames = []
    current, initial = project(domain, values, fixed)
    for _ in range(rounds):
        proposed = smooth(current, adjacency, degree, fixed, rounds=1)
        current, state = project(domain, proposed, fixed)
        frames.append(state)
    check(np.isfinite(current).all(), "Volume projection produced non-finite coordinates")
    check(np.array_equal(current[fixed], ref[fixed]), "Volume projection moved an immutable vertex")
    return current, {"mode": "opt-in projected Taubin, not plain formula",
                     "initialProjection": initial, "perRound": frames,
                     "relativeFloat32SignedVolumeDrift": float32_volume_drift(domain, current),
                     "pinnedChanged": 0,
                     "targetSignedVolumeSourceUnitsCubed": world_target_volume(domain)}
