"""【职责】让既有声学工坊使用双工原生批任务，而非另造一个空 benchmark。
【上下游】操作者明确选中已配 SHA 的自有库，普通场景和有限线段→阻挡掩码、工时和帧池水位。
【不变量】每次一个本地所有者，最多两工，不附加到游戏或外部进程；不修改原表。
【修改指南】新几何须有来源。单次云机数据不代表实体 Win32、GPU、认证客户端或真实战斗。
"""

import ctypes as C
import hashlib
import json
from pathlib import Path
import numpy as np
from .p18_acoustic_lab import wall, pointers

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
        v = np.ascontiguousarray(vertices, dtype=np.float64)
        f = np.ascontiguousarray(faces, dtype=np.uint32)
        if not self.scene(
            self.h, v.ctypes.data_as(D), len(v), f.ctypes.data_as(P), len(f)
        ):
            raise ValueError("invalid owned acoustic mesh")

    def render(self, rays, grain):
        a = np.ascontiguousarray(rays, dtype=np.float64)
        if a.ndim != 2 or a.shape[1] != 6 or not 0 < len(a) <= 24576:
            raise ValueError(
                "1..24576 source→listener lines of six coordinates required"
            )
        result = np.empty(len(a), dtype=np.uint32)
        m = Facts()
        m.bytes = C.sizeof(m)
        if not self.ray_batch(
            self.h,
            a.ctypes.data_as(D),
            len(a),
            grain,
            result.ctypes.data_as(P),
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
    z, y = np.mgrid[0:32, 0:64]
    y = -3.941 + y.ravel() * 0.127
    z = -1.73 + z.ravel() * 0.37
    return np.column_stack((y * 0 - 3, y, z, y * 0 + 3, y, z))


def run(a):
    v = example()
    if a.owned_rays:
        path = regular(*a.owned_rays, 4 * 1024**2)
        v = np.asarray(json.loads(path.read_text(encoding="utf-8")))
    rt = Runtime(a.library, a.library_sha256, a.lanes)
    try:
        rt.set_wall(a.scene)
        mask, facts = rt.render(v, a.grain)
        system = rt.self_metrics()
    finally:
        rt.destroy(rt.h)
    if a.output:
        with a.output.open("x", encoding="utf-8") as out:
            json.dump(mask.tolist(), out)
    return dict(
        scene=a.scene,
        rays=len(mask),
        blocked=int(np.count_nonzero(mask)),
        measurement=facts,
        process=system,
        mask_sha256=hashlib.sha256(mask.astype("<u4").tobytes()).hexdigest(),
        frame_source="operator-selected"
        if a.owned_rays
        else "owned stone wall example",
        original_game_session=False,
    )


def add_rays(commands):
    r = commands.add_parser(
        "rays", help="把一帧普通声学线段送入真实两工 BVH 与双缓冲帧池"
    )
    r.add_argument("--library", required=True, type=Path)
    r.add_argument("--library-sha256", required=True)
    r.add_argument(
        "--scene", choices=("open", "stone", "wood", "metal", "water"), default="stone"
    )
    r.add_argument("--lanes", type=int, choices=(1, 2), default=2)
    r.add_argument(
        "--grain", type=int, choices=range(64, 257), metavar="64..256", default=64
    )
    r.add_argument("--owned-rays", nargs=2, metavar=("JSON", "SHA256"))
    r.add_argument("--output", type=Path)
    r.set_defaults(run=run)
