"""固定的静态展板网格经本机 C ABI 解成闭合半体。没有文件上传、武器、游戏内加载或输入转发。"""

import ctypes as C
import math
from time import perf_counter_ns
from zenith_physics_slice import (
    configure,
    prepare,
    Part,
    part,
    Vertex,
    Face,
    Word,
    Handle,
)
from .p18_section_props import tile
from .p18_section_layers import Coating, inherited
from .p18_accessible_render import checked

D = C.c_double


class Details(C.Structure):
    _fields_ = [
        ("volume", D),
        ("center", D * 3),
        ("inertia", D * 9),
        ("cap_area", D),
        ("uv_min", D * 2),
        ("uv_max", D * 2),
    ]


def bind(path, sha):
    lib = C.CDLL(str(checked(path, sha, 2 * 1024**2)))
    configure(lib)
    signatures = {
        "slice_mesh_v2": [
            C.POINTER(Vertex),
            Word,
            C.POINTER(Face),
            Word,
            C.POINTER(D),
            C.POINTER(Handle),
        ],
        "surface_details_v2": [Handle, Word, C.POINTER(Details), Word],
        "cap_uv_v2": [Handle, Word, C.POINTER(Details), C.POINTER(D), Word],
    }
    for name, args in signatures.items():
        fn = getattr(lib, "kzs_" + name)
        fn.argtypes = args
        fn.restype = C.c_int
    return lib


def readside(lib, h, i):
    shape = part(lib, h, i)
    d = Details()
    if not lib.kzs_surface_details_v2(h, i, C.byref(d), C.sizeof(d)):
        raise ValueError("closed body moments could not be read")
    count = (len(shape["triangles"]) - shape["cap_begin"]) * 6
    uv = (D * count)()
    if not lib.kzs_cap_uv_v2(h, i, C.byref(d), uv, count):
        raise ValueError("cap UV could not be read")
    return dict(
        shape,
        center=list(d.center),
        inertia=list(d.inertia),
        cap_area=d.cap_area,
        cap_corner_uv=list(uv),
        cap_uv_bounds=[list(d.uv_min), list(d.uv_max)],
    )


def split(lib, mesh, plane):
    v, f = prepare(mesh)
    h = Handle()
    p = (D * 4)(*plane)
    stamp = perf_counter_ns()
    status = lib.kzs_slice_mesh_v2(v, len(v), f, len(f), p, C.byref(h))
    elapsed = perf_counter_ns() - stamp
    if status != 1:
        raise ValueError("closed prop cut refused, native status " + str(status))
    try:
        return [readside(lib, h, i) for i in range(2)], elapsed
    finally:
        lib.kpu_mesh_release(h)


def geometry(shape):
    return {
        k: shape[k]
        for k in ("positions", "triangles", "uv", "normals", "tangents")
        if k in shape
    }


def projected(shape, coats, depth):
    keys = (
        "positions",
        "triangles",
        "cap_begin",
        "center",
        "inertia",
        "cap_area",
        "cap_corner_uv",
        "cap_normal",
        "volume",
        "loops",
        "holes",
        "euler",
    )
    return dict(
        {k: shape[k] for k in keys}, old_caps=inherited(shape, coats), cut_layer=depth
    )


def exhibition(lib, angle, depth):
    if not -35 <= angle <= 35 or not 1 <= depth <= 3:
        raise ValueError("exhibit control out of range")
    a = math.radians(angle)
    planes = (
        [0.34 * math.sin(a), 0.24 * math.cos(a), 1.0, 0.08],
        [1, 0.07, 0.11, 0.42],
        [0.06, 1, 0.11, 0.33],
    )
    edges = []
    finished = []
    active = tile()
    coats = []
    for k, plane in enumerate(planes[:depth]):
        pieces, ns = split(lib, active, plane)
        edges.append(
            dict(
                native_ns=ns,
                triangles=len(active["triangles"]),
                plane=plane,
                loops=pieces[0]["loops"],
                holes=pieces[0]["holes"],
            )
        )
        moving = k % 2
        finished.append(projected(pieces[moving], coats, k + 1))
        active = pieces[1 - moving]
        coats.append(Coating(active, k + 1))
    finished.append(projected(active, coats[:-1], depth))
    return dict(
        source="authored perforated display tile",
        unit="display unit",
        pieces=finished,
        steps=edges,
    )
