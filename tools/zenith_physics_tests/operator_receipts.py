# 【模块职责】从原生实跑的距离、轨迹和湖面分块极值重算前三项算子数值契约。
# 【上游入口与下游输出】verify.py 在同一轮编译与实测后调用；输出带原始证据摘要的局部对账表。
# 【线程模型与不变量】无网络、无共享状态，用严格有限数与覆盖计数拒绝截断、空测和污染输入。
# 【安全修改指南（供人类与轻量 AI 阅读）】双精度接口和房间浮点路径分列。禁止把数学子项冒充终验。

from hashlib import sha256
import json
import math


def require(ok, message):
    if not ok:
        raise ValueError(message)


def real(value):
    require(type(value) in (int, float) and math.isfinite(value), "finite measurement required")
    return value


def vector(values, count):
    require(isinstance(values, list) and len(values) == count, "sample count")
    return [real(x) for x in values]


def coincides(left, right, tolerance=0.):
    require(math.isclose(real(left), real(right), rel_tol=1.e-12, abs_tol=tolerance), "inconsistent summary")


def discrete_stop(speed, coefficient, step):
    # 平面滑动以恒定库仑力减速。最后一个速度不足一整步，仍按相同的梯形采样时刻积分。
    delta = coefficient * 9.81 * step
    full = math.floor(speed / delta)
    residual = speed - full * delta
    return step * ((speed + residual) * full + residual) / 2


def anisotropy(data, label):
    values = vector(data[label + "_distances_m"], 360)
    require(min(values) > 0, "missing stopping distance")
    mean = math.fsum(values) / len(values)
    relative = max(abs(d - mean) for d in values) / mean
    reported = real(data[label + "_relative_error"])
    # C++ 按角度顺序累加，fsum 以多部分和复算，不把加法最后几位当作定性差异。
    coincides(reported, relative, 64 * math.ulp(1.))
    require(reported >= 0, "negative error")
    return dict(angles=len(values), mean_m=mean, recomputed=relative, reported=reported,
                below_limit=max(reported, relative) < 1.e-12)


def corner_receipt(data):
    energy = vector(data["corner_energy_J"], 5001)
    require(energy[0] > energy[-1] >= 0, "corner not dissipative")
    growth = max(after - before for before, after in zip(energy, energy[1:]))
    require(growth == real(data["corner_max_gain_J"]) and growth <= 0, "corner energy increased")
    counts = ("corner_contact_count", "corner_contact_steps", "corner_warm", "corner_order_rollbacks")
    require(all(type(data[k]) is int and data[k] >= 0 for k in counts), "bad corner counter")
    total, steps, warm, order = [data[k] for k in counts]
    require(0 < steps <= 5000 and total >= steps and total > 100, "empty corner")
    require(0 < warm <= total and order <= 2 * steps, "missing corner cache")
    require(data["corner_unresolved"] == 0, "unresolved corner")
    return dict(steps=steps, hits=total, warm=warm, order_retries=order, largest_growth_J=growth)


def translation_receipt(data, exact):
    translation = anisotropy(data, "translation")
    require(abs(translation["mean_m"] - exact) < 1.e-4, "translation displacement")
    require(data["translation_ticks"] == 240, "partial scalar comparison")
    lanes = data["translation_lanes"]
    require(type(lanes) is int and lanes in (1, 8, 16), "unknown integration backend")
    return dict(translation, lanes=lanes, ticks=240)


def contact(data):
    counts = [data[name] for name in ("stick", "apart", "slip")]
    require(all(type(n) is int and n > 0 for n in counts), "missing contact region")
    require(sum(counts) == data["seeds"] == 10000, "projection count")
    require(0 <= real(data["worst_relative_kkt"]) < 1.e-12, "projection residual")
    bridge = anisotropy(data, "bridge")
    box = anisotropy(data, "box_limit")
    room = anisotropy(data, "room_float")
    solid = {plane: anisotropy(data, "solid_" + plane) for plane in ("horizontal", "inclined")}
    require(box["recomputed"] > .08, "box model negative control")
    exact = discrete_stop(6.125, .55, 1 / 120)
    coincides(bridge["mean_m"], exact)
    for measured in solid.values():
        require(abs(measured["mean_m"] - exact) < 1.e-4, "centered contact displacement")
    return dict(bridge=bridge, room_float=room, solid=solid, negative_control=box, discrete_stop_m=exact,
                translation=translation_receipt(data, exact), corner=corner_receipt(data),
                solid_isotropic=all(plane["below_limit"] for plane in solid.values()),
                double_interface=bridge["below_limit"], both_paths=bridge["below_limit"] and room["below_limit"])


def checkpoint_momentum(state):
    # 用两次向量叉积旋转体坐标角动量，与生成器的 3×3 矩阵乘法独立。
    from gauss_reference import MOMENTUM
    scalar, x, y, z, a, b, c = state
    u = y * c - z * b
    v = z * a - x * c
    w = x * b - y * a
    world = (a + 2 * (scalar * u + y * w - z * v),
             b + 2 * (scalar * v + z * u - x * w),
             c + 2 * (scalar * w + x * v - y * u))
    return math.dist(world, MOMENTUM) / math.hypot(*MOMENTUM)


def invariant_peaks(data):
    checkpoints = data["checkpoints"]
    require(data["steps"] == 100000 and len(checkpoints) == 20, "angular momentum steps")
    drift = []
    for tick, row in enumerate(checkpoints, start=1):
        require(row["tick"] == tick * 5000, "angular momentum clock")
        state = vector(row["state"], 7)
        coincides(math.hypot(*state[:4]), 1.)
        drift.append(real(row["max_drift"]))
        require(checkpoint_momentum(state) <= drift[-1] + 24 * math.ulp(1.), "inconsistent checkpoint")
    require(min(drift) >= 0 and drift == sorted(drift), "non-cumulative angular momentum")
    coincides(drift[-1], data["max_world_momentum_drift"])
    return drift[-1]


def reference(oracle):
    require(oracle["dps"] == 80 and oracle["order"] == 8, "reference precision")
    require("Gauss-Legendre" in oracle["reference"], "unexpected reference")
    for key, size in (("coarse_iterations", 64), ("fine_iterations", 128)):
        counts = vector(oracle[key], size)
        require(all(type(k) is int and k > 0 for k in counts), "missing collocation steps")
    require(0 <= float(oracle["max_reference_difference"]) < 1.e-15, "reference refinement")
    states = oracle["fine_states"]
    require(len(states) == 32, "reference coverage")
    result = []
    for state in states:
        values = [float(x) for x in state]
        result.append(vector(values, 7))
    return result


def trajectory_error(row, truth, delta):
    coincides(row["seconds"], delta)
    require(len(row["samples"]) == len(truth), "incomplete trajectory")
    errors = vector(row["errors"], len(truth))
    for sample, expected, error in zip(row["samples"], truth, errors):
        coincides(math.dist(vector(sample, 7), expected), error)
    require(min(errors) >= 0 and max(errors) > 0, "zero convergence denominator")
    coincides(row["max_error"], max(errors))
    return max(errors)


def rotation(data):
    drift = invariant_peaks(data)
    truth = reference(data["oracle"])
    require(len(data["rows"]) == 3, "three meshes required")
    maxima = [trajectory_error(row, truth, 1 / (16 << i)) for i, row in enumerate(data["rows"])]
    orders = [math.log2(left / right) for left, right in zip(maxima, maxima[1:])]
    for measured, saved in zip(orders, vector(data["orders"], 2)):
        coincides(measured, saved)
    require(data["seeds"] == 10000 and data["partitions"]["taylor"] > 0, "small-angle control")
    return dict(orders=orders, peak_world_momentum_drift=drift, maxima=maxima, steps=data["steps"],
                within_limits=min(orders) >= 1.98 and min(data["orders"]) >= 1.98 and drift < 1.e-12)


def equilibrium(row):
    require(row["steps"] == 10000 and 0 < row["dry"] < 4096, "wet and dry lake coverage")
    series = vector(row["peak_each_100_steps"], 100)
    require(min(series) >= 0 and sorted(series) == series, "non-cumulative water speed")
    coincides(series[-1], row["peak_flow"])
    require(real(row["wrong_bed_flow"]) > .001, "lake negative control")
    require(0 <= real(row["mass_relative_drift"]) < 1.e-13, "lake mass")
    depth = real(row["min_h"])
    return dict(steps=row["steps"], peak_mps=series[-1], min_depth_m=depth, dry_cells=row["dry"],
                within_limits=max(series[-1], row["peak_flow"]) < 1.e-13 and depth >= 0)


def water(data):
    equal = equilibrium(data["lake"])
    decimal = equilibrium(data["nonbinary"])
    require(data["seeds"] == 10000 and real(data["moving_peak_flow"]) > .1, "moving flood control")
    require(0 <= real(data["moving_mass_drift"]) < 1.e-13, "moving flood mass")
    return dict(binary_lake=equal, nonbinary_lake=decimal,
                within_limits=equal["within_limits"] and decimal["within_limits"])


def contracts(contact_data, rotation_data, water_data):
    cone = contact(contact_data)
    orbit = rotation(rotation_data)
    lake = water(water_data)
    met = cone["double_interface"] and orbit["within_limits"] and lake["within_limits"]
    return {"EO-01": cone, "EO-02": orbit, "EO-03": lake,
            "numeric_bridge_limits": met, "including_room_float": met and cone["both_paths"],
            "solid_room_limits": met and cone["solid_isotropic"],
            "translation_limits": met and cone["translation"]["below_limit"],
            "scope": "three numerical checks only; neither the rest of EO nor clean-install acceptance",
            "formal_acceptance": False}


def read_numeric(output, digests):
    evidence = []
    for name in ("contact", "rotation", "water"):
        raw = (output / (name + ".json")).read_bytes()
        require(sha256(raw).hexdigest() == digests[name], "numeric input drift")
        evidence.append(json.loads(raw))
    report = contracts(*evidence)
    report["raw_sha256"] = dict(digests)
    return report
