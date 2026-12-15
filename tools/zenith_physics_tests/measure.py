# 【模块职责】单个冷启动进程测量实际耦合原生库和动态 64×64 浅水区，记录每步耗时与快照。
# 【上游入口与下游输出】verify.py 分三次启动本脚本，标准输出为独立整轮样本和离散分位数。
# 【线程模型与不变量】一个房间一个线程，计时跨 Python 到 C 接口且不预热，不把哈希耗时计作物理推进。
# 【安全修改指南（供人类与轻量 AI 阅读）】更改样本数后核对 gatekeeper 的最近秩与现场计数要求。
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zenith_physics import WaterCell, bind


def timing(samples):
    ordered = sorted(samples)
    percentiles = {str(p): ordered[(len(samples) * p - 1) // 100] for p in (50, 95, 99, 100)}
    return dict(pid=os.getpid(), samples_ns=samples, percentiles_ns=percentiles)


def water(api, count):
    size = 64
    cells = (WaterCell * (size * size))()
    scratch = (WaterCell * len(cells))()
    for index, cell in enumerate(cells):
        x, z = index % size, index // size
        cell.bed = .05 * math.cos(x / 7) + .08 * math.sin(z / 8)
        cell.h = .3 - cell.bed + .01 * math.cos((x + z) / 3)
        cell.hu = .02 * math.sin(z / 5)
        cell.hv = -.01 * math.cos(x / 4)
    before = math.fsum(cell.h for cell in cells)
    samples = []
    for tick in range(count):
        if tick % 30 == 0:
            cells[2015].hu -= .02
            cells[2017].hu += .02
        start = time.perf_counter_ns()
        ok = api.water(cells, size, size, .05, 1 / 120, scratch, len(cells))
        samples.append(time.perf_counter_ns() - start)
        if not ok:
            raise RuntimeError(f"water failed at tick {tick}")
    drift = abs(math.fsum(cell.h for cell in cells) - before) / before
    if drift >= 1.e-12 or min(cell.h for cell in cells) < 0:
        raise ArithmeticError("invalid water timing trajectory")
    report = timing(samples)
    report["lanes"] = api.library.kpu_water_lanes()
    report.update(relative_drift=drift, sha256=hashlib.sha256(bytes(cells)).hexdigest())
    return report


def engine(native, count):
    functions = [
        ("create", ct.c_void_p, [ct.c_uint32]),
        ("step", ct.c_int, [ct.c_void_p]),
        ("valid", ct.c_int, [ct.c_void_p]),
        ("metric", ct.c_uint64, [ct.c_void_p, ct.c_int]),
        ("snapshot", ct.c_size_t, [ct.c_void_p, ct.c_void_p, ct.c_size_t]),
        ("release", None, [ct.c_void_p]),
        ("live", ct.c_int, []),
    ]
    for name, result, types in functions:
        function = getattr(native, "kpu_" + name)
        function.restype = result
        function.argtypes = types
    room = native.kpu_create(6326)
    if not room or native.kpu_live() != 1:
        raise RuntimeError("room creation failed")
    samples = []
    hashes = []
    try:
        length = native.kpu_snapshot(room, None, 0)
        buffer = ct.create_string_buffer(length)
        for tick in range(1, count + 1):
            start = time.perf_counter_ns()
            success = native.kpu_step(room)
            samples.append(time.perf_counter_ns() - start)
            if not success:
                raise RuntimeError(f"room failed at tick {tick}")
            if tick % 10 == 0:
                if not native.kpu_valid(room) or native.kpu_snapshot(room, buffer, length) != length:
                    raise RuntimeError(f"invalid snapshot at tick {tick}")
                hashes.append(hashlib.sha256(buffer.raw).hexdigest())
        counters = {str(key): native.kpu_metric(room, key) for key in range(2, 19)}
        if not all(counters[str(key)] for key in (3, 4, 5, 6, 7, 9, 10, 13)):
            raise RuntimeError("missing simulation coverage")
        result = timing(samples)
        result.update(snapshot_bytes=length, sha256=hashes, counters=counters)
        return result
    finally:
        native.kpu_release(room)
        if native.kpu_live() != 0:
            raise RuntimeError("room leak")


if __name__ == "__main__":
    table = bind(Path(sys.argv[1]))
    physical = engine(table.library, 1000) if len(sys.argv) < 3 else None
    water_run = water(table, 1000)
    print(json.dumps(dict(physics=physical, water=water_run), allow_nan=False))
