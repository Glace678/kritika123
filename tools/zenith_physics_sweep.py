# 【模块职责】调用物理桥上的两体连续凸块查询，显示首次接触分数和距离证明区间。
# 【上游入口与下游输出】physics sweep 输入双方本地顶点与国际单位制线、角速度；输出法向指向第一物体。
# 【线程模型与不变量】顶点缓冲仅在调用期间保活。调用失败、未裁决与确定分离是三个不同结果。
# 【安全修改指南（供人类与轻量 AI 阅读）】若变更结构体，需运行三进程检查并核对 C 与 ctypes 的尺寸和偏移。
import ctypes as ct
from itertools import chain

from zenith_physics import integer, number, vector


Triplet = ct.c_double * 3


class Hull(ct.Structure):
    _fields_ = [
        ("xyz", ct.POINTER(ct.c_double)), ("count", ct.c_uint32), ("center", Triplet),
        ("velocity", Triplet), ("rotation", ct.c_double * 4), ("angular", Triplet),
    ]


class Result(ct.Structure):
    _fields_ = [
        ("fraction", ct.c_double), ("normal", Triplet), ("point", Triplet),
        ("lower", ct.c_double), ("upper", ct.c_double), ("advances", ct.c_uint32), ("gjk", ct.c_uint32),
    ]


def configure(lib):
    lib.kpu_hull_sweep.argtypes = [
        ct.POINTER(Hull), ct.POINTER(Hull), ct.c_double, ct.c_double, ct.POINTER(Result),
    ]
    lib.kpu_hull_sweep.restype = ct.c_int


def prepare(item):
    points = item["vertices"]
    count = integer(len(points), 1, 256)
    values = [vector(p, 3) for p in points]
    xyz = (ct.c_double * (count * 3))(*chain.from_iterable(values))
    center = vector(item["center"], 3)
    velocity = vector(item.get("velocity", [0, 0, 0]), 3)
    rotation = vector(item.get("rotation", [1, 0, 0, 0]), 4)
    angular = vector(item.get("angular", [0, 0, 0]), 3)
    return Hull(xyz, count, center, velocity, rotation, angular)


def sweep(api, data):
    left = prepare(data["left"])
    right = prepare(data["right"])
    seconds = number(data["seconds"])
    skin = number(data.get("skin", 0))
    out = Result()
    configure(api.library)
    status = api.library.kpu_hull_sweep(left, right, seconds, skin, out)
    if status < 0:
        raise ValueError("unresolved sweep" if status == -1 else "invalid hull")
    return dict(
        contact=bool(status), fraction=out.fraction, time=out.fraction * seconds, advances=out.advances,
        gjk=out.gjk,
        normal=out.normal[:] if status else None,
        point=out.point[:] if status else None,
        lower=out.lower, upper=out.upper,
    )
