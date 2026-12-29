"""【模块职责】以角余切组装稀疏拉普拉斯，执行 Taubin 光顺与带钉扎的双调和权重扩散。
【上游入口与下游输出】离线网格编译器传入有向三角面和真实骨骼行；返回位置、收敛证据和 Top-4 权重。
【线程模型与不变量】每轮只读同一稀疏算子；输入边界与钉扎行不移动，不把事后缩放算作零漂移。
【安全修改指南（供人类与轻量 AI 阅读）】检查非均匀解析球面、均匀负对照、锐边与权重约束。
"""

import numpy as np
from scipy import sparse

COT_FLOOR = 1e-4
PB = .075


def cotangent(positions, faces, lower=COT_FLOOR):
    vertices = np.asarray(positions, dtype=np.float64)
    faces = np.asarray(faces)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all():
        raise ValueError("Expected finite mesh positions")
    if faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("Expected indexed triangles")
    if faces.min() < 0 or faces.max() >= len(vertices) or not np.isfinite(lower) or lower <= 0:
        raise ValueError("Invalid triangle indices or lower clamp")
    with np.errstate(over="ignore", invalid="ignore"):
        span = float(np.linalg.norm(np.ptp(vertices, axis=0)))
        if not np.isfinite(span):
            raise ValueError("Mesh extent exceeds finite cotangent arithmetic")
        xyz = vertices[faces]
        double_area = np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
    if not np.isfinite(double_area).all():
        raise ValueError("Triangle area exceeds finite cotangent arithmetic")
    if not span > 0 or np.any(double_area <= span * span * 1e-14):
        raise ValueError("Near-degenerate triangles cannot define cotangents")
    matrix = edge_weights(xyz, faces, double_area, len(vertices), lower)
    degree = np.asarray(matrix.sum(axis=1)).ravel()
    mass = np.bincount(faces.ravel(), weights=np.repeat(double_area / 6.0, 3), minlength=len(vertices))
    if not np.isfinite(degree).all() or not np.isfinite(mass).all():
        raise ValueError("Accumulated cotangent weights or masses exceed finite arithmetic")
    if np.any(degree <= 0) or np.any(mass <= 0):
        raise ValueError("Remove unreferenced vertices before cotangent assembly")
    return matrix, degree, mass


def edge_weights(xyz, faces, double_area, count, lower):
    rows, columns, measures = [], [], []
    for corner in range(3):
        first = (corner + 1) % 3
        second = (corner + 2) % 3
        sides = (xyz[:, first] - xyz[:, corner]) * (xyz[:, second] - xyz[:, corner])
        values = .5 * sides.sum(axis=1) / double_area
        rows.extend((faces[:, first], faces[:, second]))
        columns.extend((faces[:, second], faces[:, first]))
        measures.extend((values, values))
    weights = sparse.coo_matrix((np.concatenate(measures), (np.concatenate(rows), np.concatenate(columns))),
                                shape=(count, count)).tocsr()
    weights.data = np.maximum(lower, weights.data)
    return weights


def smooth(positions, adjacency, degree, pinned, rounds=20, strength=.5, passband=PB, taubin=True):
    if not (isinstance(rounds, int) and 0 <= rounds <= 100 and 0 < strength < 1 and 0 < passband < 1):
        raise ValueError("Invalid filter control")
    base = np.asarray(positions, dtype=np.float64)
    points = base.copy()
    fixed = np.asarray(pinned, dtype=bool)
    if fixed.shape != (len(points),):
        raise ValueError("Need one pin flag per vertex")
    counter = strength / (strength * passband - 1.0)
    for _ in range(rounds):
        points += strength * ((adjacency @ points) / degree[:, None] - points)
        points[fixed] = base[fixed]
        if taubin:
            points += counter * ((adjacency @ points) / degree[:, None] - points)
            points[fixed] = base[fixed]
    return points


def area_taubin(positions, adjacency, degree, mass, pinned, rounds=20):
    # M^{-1}(D-A) 对薄小三角最敏感。全局时间尺度令每行对角不超过 1，
    # 保留真实面积配比，同时使显式滤波的谱落在 [0, 2]。
    scaled_mass = mass * float(np.max(degree / mass))
    operator = adjacency + sparse.diags(scaled_mass - degree)
    centered = positions - np.average(positions, weights=mass, axis=0)
    derivative = centered - (operator @ centered) / scaled_mass[:, None]
    energy = float(np.sum(scaled_mass[:, None] * centered * derivative))
    if not energy > 0.0:
        raise ValueError("No finite cotangent deformation energy")
    spectral_energy = float(np.sum(scaled_mass[:, None] * derivative * derivative))
    # 取坐标场的谱矩商，约束低频主体；不把尖峰频率误当成要保留的主体尺度。
    passband = min(PB, spectral_energy / energy)
    return smooth(positions, operator, scaled_mass, pinned, rounds=rounds, passband=passband)


def simplex(values):
    sorted_rows = np.sort(values, axis=1)[:, ::-1]
    cumulative = np.cumsum(sorted_rows, axis=1)
    indices = np.arange(1, values.shape[1] + 1)
    sizes = np.sum(sorted_rows * indices > cumulative - 1.0, axis=1)
    levels = (cumulative[np.arange(len(values)), sizes - 1] - 1.0) / sizes
    return np.maximum(0.0, values - levels[:, None])


def top_four(weights):
    strongest = np.argsort(-weights, axis=1, kind="stable")[:, :4]
    output = np.zeros_like(weights)
    rows = np.arange(len(weights))[:, None]
    output[rows, strongest] = weights[rows, strongest]
    retained = output.sum(axis=1, keepdims=True)
    return output / retained, float(np.max(1.0 - retained))


def biharmonic(adjacency, degree, mass, weights, pinned, steps=300):
    values = np.asarray(weights, dtype=np.float64)
    if not np.isfinite(values).all() or np.any(values < 0) or not np.allclose(values.sum(axis=1), 1):
        raise ValueError("Weights must be unit-simplex rows")
    if not 1 <= steps <= 2000:
        raise ValueError("Invalid weight iteration budget")
    pins = np.asarray(pinned, dtype=bool)
    if len(pins) != len(values) or not np.any(pins) or np.all(pins):
        raise ValueError("Weight diffusion requires fixed and new vertices")
    laplacian = sparse.diags(degree) - adjacency
    weighted = sparse.diags(1.0 / np.sqrt(mass)) @ laplacian
    free = weighted[:, ~pins].tocsr()
    shift = weighted[:, pins] @ values[pins]
    candidate, diagnostics = projected_energy(free, shift, values[~pins], steps)
    result = values.copy()
    result[~pins], discarded = top_four(candidate)
    diagnostics["maxDiscardedWeight"] = discarded
    diagnostics["maxPinnedChange"] = float(np.max(np.abs(result[pins] - values[pins])))
    return result, diagnostics


def projected_energy(operator, shift, initial, steps):
    hessian = (operator.T @ operator).tocsr()
    constant = operator.T @ shift
    lipschitz = float(np.max(np.asarray(np.abs(hessian).sum(axis=1))))
    if not lipschitz > 0:
        raise ValueError("No weight stiffness")
    projected, previous, tau = initial.copy(), initial.copy(), 1.0
    for _ in range(steps):
        gradient = hessian @ projected + constant
        next_iterate = simplex(projected - gradient / lipschitz)
        next_tau = .5 + np.sqrt(.25 + tau * tau)
        projected = next_iterate + ((tau - 1.0) / next_tau) * (next_iterate - previous)
        previous, tau = next_iterate, next_tau
    energy_initial = float(np.sum((operator @ initial + shift)**2))
    energy_final = float(np.sum((operator @ previous + shift)**2))
    objective_step = simplex(previous - (hessian @ previous + constant) / lipschitz)
    residual = float(np.max(np.abs(previous - objective_step)))
    if energy_final > energy_initial * (1.0 + 1e-9) + 1e-12:
        raise ValueError("Weight solve did not improve the initial feasible energy")
    return previous, {"steps": steps, "energyInitial": energy_initial, "energyFinal": energy_final,
                      "scaledProjectedResidual": residual}
