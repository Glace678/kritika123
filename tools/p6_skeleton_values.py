"""【模块职责】校验交换网格向量、骨骼树和父子索引。
【上游入口与下游输出】骨骼审计及 GLB 导出共用相同向量/根节点规则。
【线程模型与不变量】无共享状态；保持原有骨骼顺序与校验边界。
【安全修改指南】变更树检查或归一化后复测普通骨架和多个根。
"""
import math


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def vec(v, n):
    require(
        isinstance(v, list)
        and len(v) == n
        and all(type(x) in (float, int) and math.isfinite(x) for x in v),
        "invalid vector",
    )
    return v


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(v):
    d = math.sqrt(dot(v, v))
    require(d > 1e-12 and math.isfinite(d), "zero or invalid vector")
    return [x / d for x in v]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def diff(a, b):
    return [x - y for x, y in zip(a, b)]


def skeleton(doc):
    bones = doc["bones"]
    require(0 < len(bones) <= 65535, "invalid joint count")
    children = [[] for b in bones]
    roots = []
    names = set()
    for i, b in enumerate(bones):
        n = b["name"]
        p = b["parent"]
        require(isinstance(n, str) and n and n not in names, "duplicate or empty bone name")
        names.add(n)
        require(type(p) is int and -1 <= p < len(bones) and p != i, "invalid parent")
        (roots if p == -1 else children[p]).append(i)
        vec(b.get("translation", [0, 0, 0]), 3)
        unit(vec(b.get("rotation", [0, 0, 0, 1]), 4))
        vec(b.get("scale", [1, 1, 1]), 3)
        vec(b["inverseBindMatrix"], 16)
    seen = set()
    stack = roots[:]
    while stack:
        i = stack.pop()
        require(i not in seen, "hierarchy cycle")
        seen.add(i)
        stack.extend(children[i])
    require(len(seen) == len(bones), "unreachable or cyclic skin")
    return roots, children, names
