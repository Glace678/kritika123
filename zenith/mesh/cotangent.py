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
    xyz = vertices[faces]
    double_area = np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
    span = float(np.linalg.norm(np.ptp(vertices, axis=0)))
    if not span > 0 or np.any(double_area <= span * span * 1e-14):
        raise ValueError("Near-degenerate triangles cannot define cotangents")
    matrix = edge_weights(xyz, faces, double_area, len(vertices), lower)
    degree = np.asarray(matrix.sum(axis=1)).ravel()
    mass = np.bincount(faces.ravel(), weights=np.repeat(double_area / 6.0, 3), minlength=len(vertices))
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
    rows = np.asarray(values, dtype=np.float64)
    if rows.ndim != 2 or rows.shape[0] == 0 or rows.shape[1] == 0 or not np.isfinite(rows).all():
        raise ValueError("Expected finite non-empty 2D simplex input")
    shifted = rows - np.max(rows, axis=1, keepdims=True)
    sorted_rows = np.sort(shifted, axis=1)[:, ::-1]
    cumulative = np.cumsum(sorted_rows, axis=1)
    indices = np.arange(1, shifted.shape[1] + 1)
    sizes = np.sum(sorted_rows * indices > cumulative - 1.0, axis=1)
    if np.any(sizes <= 0):
        raise ValueError("Simplex projection failed to find positive support")
    levels = (cumulative[np.arange(len(shifted)), sizes - 1] - 1.0) / sizes
    projected = np.maximum(0.0, shifted - levels[:, None])
    if not np.isfinite(levels).all() or not np.isfinite(projected).all():
        raise ValueError("Simplex projection produced non-finite weights")
    return projected


def top_four(weights):
    values = np.asarray(weights, dtype=np.float64)
    if (values.ndim != 2 or values.shape[0] == 0 or values.shape[1] == 0
            or not np.isfinite(values).all() or np.any(values < 0.0)):
        raise ValueError("Expected finite non-negative 2D weights")
    strongest = np.argsort(-values, axis=1, kind="stable")[:, :4]
    output = np.zeros_like(values)
    rows = np.arange(len(values))[:, None]
    output[rows, strongest] = values[rows, strongest]
    retained = output.sum(axis=1, keepdims=True)
    if not np.all(np.isfinite(retained) & (retained > 0.0)):
        raise ValueError("Weights must retain positive finite mass in every row")
    return output / retained, float(np.max(1.0 - retained))


def _validated_biharmonic_inputs(adjacency, degree, mass, weights, pinned, steps):
    values = np.asarray(weights, dtype=np.float64)
    if (values.ndim != 2 or values.shape[0] == 0 or values.shape[1] == 0
            or not np.isfinite(values).all() or np.any(values < 0.0)
            or not np.allclose(values.sum(axis=1), 1.0)):
        raise ValueError("Weights must be unit-simplex rows")
    if isinstance(steps, bool) or not isinstance(steps, (int, np.integer)) or not 1 <= steps <= 2000:
        raise ValueError("Invalid weight iteration budget")
    count = len(values)
    pins = np.asarray(pinned, dtype=bool)
    if pins.shape != (count,) or not np.any(pins) or np.all(pins):
        raise ValueError("Weight diffusion requires fixed and new vertices")
    degree_arr = np.asarray(degree, dtype=np.float64)
    mass_arr = np.asarray(mass, dtype=np.float64)
    if degree_arr.shape != (count,) or not np.isfinite(degree_arr).all():
        raise ValueError("Expected finite vertex degrees matching weights")
    if mass_arr.shape != (count,) or not np.isfinite(mass_arr).all() or not np.all(mass_arr > 0.0):
        raise ValueError("Expected finite strictly positive vertex masses matching weights")
    if sparse.issparse(adjacency):
        adj = adjacency.tocsr()
        if adj.shape != (count, count) or not np.isfinite(adj.data).all():
            raise ValueError("Expected finite square adjacency matrix")
    else:
        dense = np.asarray(adjacency, dtype=np.float64)
        if dense.shape != (count, count) or not np.isfinite(dense).all():
            raise ValueError("Expected finite square adjacency matrix")
        adj = sparse.csr_matrix(dense)
    return adj, degree_arr, mass_arr, values, pins, int(steps)


def biharmonic(adjacency, degree, mass, weights, pinned, steps=300):
    adj, degree_arr, mass_arr, values, pins, budget = _validated_biharmonic_inputs(
        adjacency, degree, mass, weights, pinned, steps)
    mass_scale = float(np.max(mass_arr))
    norm_mass = mass_arr / mass_scale
    laplacian = sparse.diags(degree_arr) - adj
    weighted = sparse.diags(1.0 / np.sqrt(norm_mass)) @ laplacian
    free = weighted[:, ~pins].tocsr()
    shift = weighted[:, pins] @ values[pins]
    if not np.isfinite(free.data).all() or not np.isfinite(shift).all():
        raise ValueError("Biharmonic operator overflowed to non-finite values")
    candidate, diagnostics = projected_energy(free, shift, values[~pins], budget)
    result = values.copy()
    result[~pins], discarded = top_four(candidate)
    diagnostics["maxDiscardedWeight"] = discarded
    diagnostics["maxPinnedChange"] = float(np.max(np.abs(result[pins] - values[pins])))
    return result, diagnostics


def projected_energy(operator, shift, initial, steps):
    hessian = (operator.T @ operator).tocsr()
    constant = operator.T @ shift
    if not np.isfinite(hessian.data).all() or not np.isfinite(constant).all():
        raise ValueError("Non-finite biharmonic Hessian or linear term")
    lipschitz = float(np.max(np.asarray(np.abs(hessian).sum(axis=1))))
    if not (np.isfinite(lipschitz) and lipschitz > 0.0):
        raise ValueError("No finite positive weight stiffness")
    projected, previous, tau = initial.copy(), initial.copy(), 1.0
    for _ in range(steps):
        gradient = hessian @ projected + constant
        next_iterate = simplex(projected - gradient / lipschitz)
        next_tau = .5 + np.sqrt(.25 + tau * tau)
        projected = next_iterate + ((tau - 1.0) / next_tau) * (next_iterate - previous)
        previous, tau = next_iterate, next_tau
    if not np.isfinite(previous).all():
        raise ValueError("Weight solve produced non-finite iterates")
    energy_initial = float(np.sum((operator @ initial + shift)**2))
    energy_final = float(np.sum((operator @ previous + shift)**2))
    objective_step = simplex(previous - (hessian @ previous + constant) / lipschitz)
    residual = float(np.max(np.abs(previous - objective_step)))
    if not (np.isfinite(energy_initial) and np.isfinite(energy_final) and np.isfinite(residual)):
        raise ValueError("Weight solve produced non-finite diagnostics")
    if energy_final > energy_initial * (1.0 + 1e-9) + 1e-12:
        raise ValueError("Weight solve did not improve the initial feasible energy")
    return previous, {"steps": steps, "energyInitial": energy_initial, "energyFinal": energy_final,
                      "scaledProjectedResidual": residual}
