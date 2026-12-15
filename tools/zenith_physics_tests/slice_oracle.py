# 【模块职责】以独立边计数和整数三重积求和检验两侧网格，不借用生产引擎的邻接表或体积函数。
# 【上游入口与下游输出】slice_check.py 和用户原件只读审计传入局部点、面及剖切结果。
# 【线程模型与不变量】保留顶点编号，禁止按容差合点掩盖开边；只有单独标注的同位诊断例外。
# 【安全修改指南（供人类与轻量 AI 阅读）】若调整阈值，需复核被删盖面、同向双边、退化三角形三类反例。
from collections import Counter
from itertools import chain
import math


def require(condition, label):
    if not condition:
        raise ValueError(label)


def topology(triangles):
    edges = Counter()
    for a, b, c in triangles:
        edges[a, b] += 1
        edges[b, c] += 1
        edges[c, a] += 1
    pairs = {(min(a, b), max(a, b)) for a, b in edges}
    counts = Counter(edges[a, b] + edges[b, a] for a, b in pairs)
    return dict(
        directed=len(edges), undirected=len(pairs), open=counts[1],
        overused=sum(count for degree, count in counts.items() if degree > 2),
        wrong_direction=sum(edges[a, b] != 1 or edges[b, a] != 1 for a, b in pairs),
    )


def triple(a, b, c):
    x, y, z = a
    u, v, w = b
    p, q, r = c
    return x * (v * r - w * q) + y * (w * p - u * r) + z * (u * q - v * p)


def volume(mesh):
    # 每个有限浮点数都有以二次幂为分母的精确表示。统一分母后用任意精度整数计算所有行列式，
    # 防止离原点较远的模型在每个三重积内部先丢失精度，最后 fsum 也无法挽回。
    ratios = [float(x).as_integer_ratio() for x in chain.from_iterable(mesh["positions"])]
    denominator = max(divisor for _, divisor in ratios)
    integers = [numerator * (denominator // divisor) for numerator, divisor in ratios]
    v = [integers[i:i + 3] for i in range(0, len(integers), 3)]
    six = sum(triple(v[i], v[j], v[k]) for i, j, k in mesh["triangles"])
    return six / (6 * denominator ** 3)


def attributes(mesh):
    peak = 0.
    for point, normal, tangent, uv in zip(mesh["positions"], mesh["normals"], mesh["tangents"], mesh["uv"]):
        expected_uv = [point[0] * .25 + point[2] * .1, point[1] * .5]
        peak = max(peak, math.dist(expected_uv, uv), math.dist(normal, [0, 0, 1]), math.dist(tangent, [1, 0, 0]))
    require(peak < 1.e-12, "attribute drift")
    return peak


def check_part(mesh):
    points = mesh["positions"]
    triangles = mesh["triangles"]
    require(all(math.isfinite(value) for point in points for value in point), "nonfinite")
    require(len({a for face in triangles for a in face}) == len(points), "unused point")
    require(all(0 <= a < len(points) for face in triangles for a in face), "index drift")
    counts = topology(triangles)
    require(counts["wrong_direction"] == 0, "bad directed halfedges")
    require(0 <= mesh["cap_begin"] < len(triangles), "missing cap")
    require(len(points) - counts["undirected"] + len(triangles) == mesh["euler"], "Euler drift")
    for i, j, k in triangles[mesh["cap_begin"]:]:
        a, b, c = points[i], points[j], points[k]
        ab = [v - u for u, v in zip(a, b)]
        ac = [v - u for u, v in zip(a, c)]
        require(triple(mesh["cap_normal"], ab, ac) > 0, "cap winding")
    actual = volume(mesh)
    require(actual > 0 and abs(actual - mesh["volume"]) < 1.e-11, "signed volume disagrees")
    return actual, counts["directed"]


def verify(original, split, check_attributes):
    lower, upper = split["lower"], split["upper"]
    first, a = check_part(lower)
    second, b = check_part(upper)
    drift = abs((first + second) / original - 1)
    require(drift < 1.e-6, "volume mismatch")
    peak = max(attributes(lower), attributes(upper)) if check_attributes else 0
    require(lower["loops"] == upper["loops"] and lower["holes"] == upper["holes"], "loop mismatch")
    return dict(
        halfedges=a + b, drift=drift, attribute_peak=peak, loops=lower["loops"], holes=lower["holes"],
        perturbed=lower["perturbed"], euler=[lower["euler"], upper["euler"]],
    )
