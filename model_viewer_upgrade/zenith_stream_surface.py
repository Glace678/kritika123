"""【模块职责】给已授权的同层步道绑定两张原创可见上坡面。
【上游入口与下游输出】本机启动参数指定摆件和两面；返回原步道的三世界坐标。
【线程模型与不变量】只读已校验地图网格，原图邻接、权限及终点保持不变。
【安全修改指南】只接受精确毫米坐标、共用边中点和有限坡度，未绑定时不开新路。
"""
import re


def select(values, graph):
    if any(re.fullmatch(r"[0-9]{1,5}", value) is None for value in values):
        raise ValueError("Author surface needs five bounded integer IDs")
    start, end, index, first, second = map(int, values)
    if end not in graph.get(start, ()) or start not in graph.get(end, ()) or first == second:
        raise ValueError("Author surface requires an existing closed-mode step and two distinct faces")
    return start, end, index, first, second


def exact_mm(point):
    values = tuple(round(value * 1000) for value in point)
    if any(abs(value - actual * 1000) > .001 for value, actual in zip(values, point, strict=True)):
        raise ValueError("Author surface requires millimetre-grid vertices")
    return values


def upward(a, b, c):
    u = [right - left for left, right in zip(a, b, strict=True)]
    v = [right - left for left, right in zip(a, c, strict=True)]
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def check_face(triangle, anchor):
    nx, ny, nz = upward(*triangle)
    if ny <= 0 or 4 * (nx * nx + nz * nz) > ny * ny:
        raise ValueError("Author surface face is an underside or exceeds the 1:2 grade")
    a, b, c = triangle
    ax, ay, az = anchor
    if nx * (ax - a[0]) + ny * (ay - a[1]) + nz * (az - a[2]):
        raise ValueError("Author surface anchor does not lie on the bound face")
    borders = (upward(a, b, anchor), upward(b, c, anchor), upward(c, a, anchor))
    if any(side[1] <= 0 for side in borders):
        raise ValueError("Author surface anchor must be strictly inside its bound face")


def face(mesh, index):
    ids = mesh["indices"][3 * index:3 * index + 3]
    if len(ids) != 3 or len(set(ids)) != 3:
        raise ValueError("Author surface references an invalid face")
    return {key: exact_mm(mesh["vertices"][key]) for key in ids}


def path_on_mesh(mesh, ends, face_ids):
    first, second = (face(mesh, index) for index in face_ids)
    shared = sorted(first.keys() & second.keys())
    if len(shared) != 2:
        raise ValueError("Author surface faces must share one indexed edge")
    checks = (tuple(first.values()), tuple(second.values()))
    for triangle, anchor in zip(checks, ends, strict=True):
        check_face(triangle, anchor)
    a, b = (first[key] for key in shared)
    middle = tuple((left + right) / 2 for left, right in zip(a, b, strict=True))
    for axis in (0, 2):
        if middle[axis] != (ends[0][axis] + ends[1][axis]) / 2:
            raise ValueError("Author surface seam must bisect the authorized step in XZ")
    sides = [upward(a, b, point)[1] for point in ends]
    if sides[0] * sides[1] >= 0:
        raise ValueError("Author surface ends must lie on opposite sides of the seam")
    return [ends[0], middle, ends[1]]


def bind(layout, spec, anchors):
    start, end, index, first, second = spec
    meshes = [mesh for mesh in layout.get("authoredMeshes", ()) if mesh["index"] == index]
    if len(meshes) != 1:
        raise ValueError("Author surface needs its pinned mesh placement")
    ends = [exact_mm(anchors[f"author/walk/{cell}.modelinfo"]) for cell in (start, end)]
    points = path_on_mesh(meshes[0], ends, (first, second))
    return dict(cells=[start, end], pointsMm=points)
