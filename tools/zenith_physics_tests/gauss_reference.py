# 【模块职责】独立求解四元数余切丛上的自由刚体哈密顿方程，得到八阶隐式配点真值。
# 【上游入口与下游输出】rotation_check.py 读取各采样时刻的姿态和体角动量，不链接 C++ 离散算子。
# 【线程模型与不变量】仅在本地 mpmath 80 位上下文中计算；隐式阶段未收敛就报错。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更步长后须复核配点辛条件、加密步长误差及守恒量。
from mpmath import mp


INERTIA = (1.25, 1.75, 2.25)
MOMENTUM = (0.75, -0.625, 1.125)
INITIAL = (1.0, 0.0, 0.0, 0.0, *MOMENTUM)


def quadrature():
    points, weights = mp.gauss_quadrature(4, "legendre")
    nodes = [(value + 1) / 2 for value in points]
    weights = [value / 2 for value in weights]
    matrix = mp.matrix(4, 4)
    for column, node in enumerate(nodes):
        coefficients = [mp.one]
        for other, value in enumerate(nodes):
            if column == other:
                continue
            polynomial = [mp.zero] * (len(coefficients) + 1)
            for degree, coefficient in enumerate(coefficients):
                factor = coefficient / (node - value)
                polynomial[degree] -= value * factor
                polynomial[degree + 1] += factor
            coefficients = polynomial
        for row, limit in enumerate(nodes):
            terms = (c * limit ** (d + 1) / (d + 1) for d, c in enumerate(coefficients))
            matrix[row, column] = mp.fsum(terms)
    for row, left in enumerate(weights):
        for column, right in enumerate(weights):
            identity = left * matrix[row, column] + right * matrix[column, row] - left * right
            if abs(identity) > mp.mpf("1e-74"):
                raise ArithmeticError("Gauss-Legendre tableau is not symplectic")
    return matrix, weights


def body_momentum(state):
    # 正则坐标 q 与共轭动量 p，体角动量为 Im(conj(q) p)/2 [kg·m²/s]。
    real, x, y, z, scalar, px, py, pz = state
    return (
        (real * px - x * scalar - y * pz + z * py) / 2,
        (real * py - y * scalar - z * px + x * pz) / 2,
        (real * pz - z * scalar - x * py + y * px) / 2,
    )


def generator(quat, omega):
    # 角速度 omega [rad/s]；正则哈密顿量 1/2 ΠᵀJ⁻¹Π 使 q 与 p 都右乘纯虚四元数 omega/2。
    scalar, x, y, z = quat
    east, up, north = omega
    return (
        -(x * east + y * up + z * north) / 2,
        (scalar * east + y * north - z * up) / 2,
        (scalar * up + z * east - x * north) / 2,
        (scalar * north + x * up - y * east) / 2,
    )


def derivative(state):
    omega = tuple(value / axis for value, axis in zip(body_momentum(state), INERTIA))
    return generator(state[:4], omega) + generator(state[4:], omega)


def weighted_state(state, row, slopes):
    result = list(state)
    for stage, weight in enumerate(row):
        for index, value in enumerate(slopes[stage]):
            result[index] += weight * value
    return tuple(result)


def collocation(state, matrix, weights):
    slopes = [derivative(state)] * 4
    for iteration in range(60):
        updated = []
        error = mp.zero
        for stage, row in enumerate(matrix):
            slope = derivative(weighted_state(state, row, slopes))
            updated.append(slope)
            error = max(error, max(abs(a - b) for a, b in zip(slope, slopes[stage])))
        if error < mp.mpf("1e-72"):
            return weighted_state(state, weights, updated), iteration + 1
        slopes = updated
    raise ArithmeticError("implicit stage did not converge")


def trajectory(substeps):
    # 每 1/16 秒取同一组物理时刻；两档真值分别 64、128 个完整时间步，末时刻 2 秒。
    matrix, weights = quadrature()
    step = mp.one / (16 * substeps)
    rows = []
    for row in range(4):
        rows.append([step * matrix[row, column] for column in range(4)])
    weights = [step * value for value in weights]
    state = tuple(mp.mpf(x) for x in (1, 0, 0, 0, 0, *[2 * v for v in MOMENTUM]))
    samples = []
    iterations = []
    for tick in range(32 * substeps):
        state, count = collocation(state, rows, weights)
        iterations.append(count)
        if (tick + 1) % substeps == 0:
            samples.append(tuple(state[:4]) + body_momentum(state))
    return samples, iterations


def reference():
    with mp.workdps(80):
        coarse, coarse_iterations = trajectory(2)
        fine, fine_iterations = trajectory(4)
        discrepancies = []
        strings = []
        for first, second in zip(coarse, fine):
            discrepancies.append(max(abs(a - b) for a, b in zip(first, second)))
            strings.append([mp.nstr(number, 80) for number in second])
        peak = max(discrepancies)
        if not peak < mp.mpf("1e-15"):
            raise ArithmeticError(f"independent reference has not converged: {peak}")
        return {
            "reference": "canonical quaternion Hamiltonian, four-stage symplectic Gauss-Legendre",
            "order": 8,
            "dps": 80,
            "max_reference_difference": mp.nstr(peak, 45),
            "coarse_iterations": coarse_iterations,
            "fine_iterations": fine_iterations,
            "fine_states": strings,
        }
