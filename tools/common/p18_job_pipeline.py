"""【职责】让既有声学工坊使用双工原生批任务，而非另造一个空 benchmark。
【上下游】操作者明确选中已配 SHA 的自有库，普通场景和有限线段→阻挡掩码、工时和帧池水位。
【不变量】每次一个本地所有者，最多两工，不附加到游戏或外部进程；不修改原表。
【修改指南】新几何须有来源。单次云机数据不代表实体 Win32、GPU、认证客户端或真实战斗。
"""

from array import array
import ctypes as C
import hashlib
import json
from pathlib import Path
import sys
from itertools import chain
from .p18_acoustic_geometry import pointers, wall

U = C.c_uint32
W = C.c_uint64
D = C.POINTER(C.c_double)
P = C.POINTER(U)


class Facts(C.Structure):
    _fields_ = [
        ("bytes", U),
        ("owner", U),
        ("stolen", U),
        ("lockfree", U),
        ("water", W),
        ("frame", W),
        ("visits", W),
    ]


class Address(C.Structure):
    _fields_ = [
        ("bytes", U),
        ("pointer_bits", U),
        ("free_known", U),
        ("executable_laa", U),
        ("largest_free", W),
        ("total_free", W),
        ("working_set", W),
    ]


class Topology(C.Structure):
    _fields_ = [
        ("bytes", U),
        ("physical", U),
        ("logical", U),
        ("efficiency_classes", U),
        ("quota_lanes", U),
    ]


def regular(path, digest, cap):
    p = Path(path)
    if p.is_symlink() or not p.is_file() or not 0 < p.stat().st_size <= cap:
        raise ValueError("choose ordinary bounded input")
    with p.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("input differs from selected digest")
    return p.resolve()


class Runtime:
    def __init__(self, library, sha, lanes):
        p = regular(library, sha, 8 * 1024**2)
        self.lib = C.CDLL(str(p))
        self.create = pointers(self.lib.p18_jobs_create, C.c_void_p, [U])
        self.destroy = pointers(self.lib.p18_jobs_destroy, None, [C.c_void_p])
        self.scene = pointers(
            self.lib.p18_jobs_scene, C.c_int, [C.c_void_p, D, U, P, U]
        )
        self.ray_batch = pointers(
            self.lib.p18_jobs_rays, C.c_int, [C.c_void_p, D, U, U, P, C.POINTER(Facts)]
        )
        self.at = pointers(self.lib.p18_jobs_address, C.c_int, [C.POINTER(Address)])
        self.topo = pointers(self.lib.p18_jobs_topology, C.c_int, [C.POINTER(Topology)])
        self.h = self.create(lanes)
        if not self.h:
            raise ValueError("unable to create the requested owned worker count")

    def set_wall(self, name):
        vertices, faces = wall(name)
        points = (C.c_double * (3 * len(vertices)))(*chain.from_iterable(vertices))
        indices = (U * (5 * len(faces)))(*chain.from_iterable(faces))
        if not self.scene(self.h, points, len(vertices), indices, len(faces)):
            raise ValueError("invalid owned acoustic mesh")

    def render(self, rays, grain):
        if not isinstance(rays, (list, tuple)) or not 0 < len(rays) <= 24576:
            raise ValueError("1..24576 source→listener lines required")
        coords = array("d")
        for ray in rays:
            if not isinstance(ray, (list, tuple)) or len(ray) != 6:
                raise ValueError("each source→listener line needs six coordinates")
            try:
                coords.extend(map(float, ray))
            except TypeError as error:
                raise ValueError("ray coordinates must be numbers") from error
        points = (C.c_double * len(coords)).from_buffer(coords)
        result = (U * len(rays))()
        m = Facts()
        m.bytes = C.sizeof(m)
        if not self.ray_batch(
            self.h,
            points,
            len(rays),
            grain,
            result,
            C.byref(m),
        ):
            raise ValueError("out-of-range authored acoustic frame")
        return result, {k: getattr(m, k) for k, _ in m._fields_ if k != "bytes"}

    def self_metrics(self):
        a = Address()
        a.bytes = C.sizeof(a)
        t = Topology()
        t.bytes = C.sizeof(t)
        if not self.at(C.byref(a)) or not self.topo(C.byref(t)):
            raise ValueError("local process query failed")
        return dict(
            pointer_bits=a.pointer_bits,
            working_set_bytes=a.working_set,
            largest_free_bytes=a.largest_free if a.free_known else None,
            executable_laa=None
            if a.executable_laa == 0xFFFFFFFF
            else bool(a.executable_laa),
            physical=t.physical or None,
            logical_affinity=t.logical or None,
            efficiency_classes=t.efficiency_classes or None,
            maximum_lanes=t.quota_lanes,
        )


def example():
    ys = [-3.941 + column * 0.127 for column in range(64)]
    zs = [-1.73 + row * 0.37 for row in range(32)]
    return [(-3, y, z, 3, y, z) for z in zs for y in ys]


def mask_bytes(mask):
    if sys.byteorder == "little":
        return bytes(mask)
    return b"".join(value.to_bytes(4, "little") for value in mask)


def run(a):
    if a.owned_rays:
        path = regular(*a.owned_rays, 4 * 1024**2)
        v = json.loads(path.read_text(encoding="utf-8"))
    else:
        v = example()
    rt = Runtime(a.library, a.library_sha256, a.lanes)
    try:
        rt.set_wall(a.scene)
        mask, facts = rt.render(v, a.grain)
        system = rt.self_metrics()
    finally:
        rt.destroy(rt.h)
    if a.output:
        with a.output.open("x", encoding="utf-8") as out:
            json.dump(list(mask), out)
    return dict(
        scene=a.scene,
        rays=len(mask),
        blocked=sum(value != 0 for value in mask),
        measurement=facts,
        process=system,
        mask_sha256=hashlib.sha256(mask_bytes(mask)).hexdigest(),
        frame_source="operator-selected"
        if a.owned_rays
        else "owned stone wall example",
        original_game_session=False,
    )
