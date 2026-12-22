# 【职责】验证 Windows 的实际 DLL、活跃步进分配数及水量守恒。
# 【输入输出】同一生产对象链接的普通 DLL、计数 DLL → 可复核 JSON。
# 【不变量】正对照是同一生产创建路径；逐帧比较整个公共视图。
# 【边界】只测自有物理 DLL 的 C++ 分配入口，不声称测量系统或商业客户端。
import argparse
import ctypes as ct
from hashlib import sha256
import json
import math
from pathlib import Path

U = ct.c_uint32
D = ct.c_double
P = ct.c_void_p


class Header(ct.Structure):
    _fields_ = [(n, U) for n in ("tick", "steps", "broken", "bonds", "marks", "groups", "filled", "fault")]
    _fields_ += [
        (n, D)
        for n in (
            "x",
            "z",
            "vx",
            "vz",
            "mass",
            "wave",
            "energy",
            "reaction",
            "wet",
            "cloth_tip",
            "reed_peak",
            "print_peak",
            "volume",
            "stretch",
            "contact_depth",
            "press_work",
        )
    ]


def function(lib, name, result, *arguments):
    method = getattr(lib, name)
    method.argtypes = list(arguments)
    method.restype = result
    return method


class API:
    def __init__(self, dll):
        self.path = Path(dll).resolve(strict=True)
        self.lib = ct.CDLL(str(self.path))
        self.create = function(self.lib, "kw2_create", P, ct.c_int)
        self.destroy = function(self.lib, "kw2_destroy", None, P)
        self.control = function(self.lib, "kw2_control", ct.c_int, P, D, D, ct.c_int, ct.c_int)
        self.step = function(self.lib, "kw2_step", ct.c_int, P, D)
        self.view = function(self.lib, "kw2_view", P, P)
        self.size = function(self.lib, "kw2_view_bytes", U)()

    def snapshot(self, world):
        return ct.string_at(self.view(world), self.size)


def measure(production, counted):
    a, b = API(production), API(counted)
    begin = function(b.lib, "p22_count_begin", None)
    end = function(b.lib, "p22_count_end", ct.c_ulonglong)
    left = a.create(1)
    begin()
    right = b.create(1)
    positive = end()
    if not left or not right:
        if left:
            a.destroy(left)
        if right:
            b.destroy(right)
        raise RuntimeError("native world creation failed")
    try:
        if a.size != b.size or positive != 1:
            raise ValueError(f"different view sizes or positive-control allocation count {positive}")
        return compare(a, b, left, right, begin, end, positive)
    finally:
        a.destroy(left)
        b.destroy(right)


def compare(a, b, left, right, begin, end, positive):
    if not a.control(left, 0.9, 0, 1, 1) or not b.control(right, 0.9, 0, 1, 1):
        raise RuntimeError("native controls rejected")
    initial = Header.from_buffer_copy(a.snapshot(left))
    counts = []
    for frame in range(72):
        if not a.step(left, 1 / 60):
            raise RuntimeError(f"production step {frame}")
        begin()
        ok = b.step(right, 1 / 60)
        counts.append(end())
        if not ok or a.snapshot(left) != b.snapshot(right):
            raise RuntimeError(f"native state differs at frame {frame}")
    final = Header.from_buffer_copy(a.snapshot(left))
    if final.fault or (final.tick, final.steps) != (72, 288) or any(counts):
        raise RuntimeError(f"ticks={final.tick}, steps={final.steps}, active allocations={sum(counts)}")
    if not math.isclose(initial.mass, final.mass, rel_tol=1e-8, abs_tol=1e-8):
        raise ValueError("water mass drift exceeds tolerance")
    return dict(
        frames=final.tick,
        substeps=final.steps,
        positive_control=positive,
        active_cpp_allocations=sum(counts),
        per_frame=counts,
        equal_views=72,
        start_mass=initial.mass,
        final_mass=final.mass,
        drift=final.mass - initial.mass,
        broken_bonds=final.broken,
        cloth_tip=final.cloth_tip,
        world_bytes=a.size,
        dll_sha256=sha256(a.path.read_bytes()).hexdigest(),
        measured_dll_sha256=sha256(b.path.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("production", type=Path)
    parser.add_argument("measured", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.production, args.measured), sort_keys=True))
