# 【模块职责】封装旧代自有物理 C ABI 并生成确定性回放回执。
# 【上游入口与下游输出】Python ctypes 调用本机库，记录状态与哈希，不生成PNG。
# 【线程模型与不变量】World 由调用方顺序推进并释放，同一输入应保留可复验状态。
# 【安全修改指南（供人类与轻量 AI 阅读）】改缓冲布局需同步核对 C ABI 并运行相同种子的双次回放。
"""C99 binding and deterministic replay receipt. No PNGs are synthesized here."""

from pathlib import Path
import argparse
import ctypes as ct
import hashlib
import json
import math
import statistics
import time
import subprocess
import platform
import array

lib = ct.CDLL(str(Path(__file__).resolve().with_name("libkritika_phys_next.so")))
ptr = ct.c_void_p
u = ct.c_uint32
n = ct.c_size_t
i = ct.c_int
for name, result, args in [
    ("create", ptr, [u, i]),
    ("destroy", None, [ptr]),
    ("snapshot", n, [ptr, ptr, n]),
    ("step", i, [ptr]),
    ("simd", i, [ptr]),
    ("counter", ct.c_uint64, [ptr, i]),
    ("splash", i, [ptr, i, i, ct.c_float]),
]:
    fn = getattr(lib, "kp_" + name)
    fn.argtypes = args
    fn.restype = result


class World:
    def __init__(self, seed=0xDEC13, scalar=False):
        self.w = lib.kp_create(seed, scalar)
        if not self.w:
            raise MemoryError()
        self.buf = ct.create_string_buffer(lib.kp_snapshot(self.w, None, 0))

    def close(self):
        if self.w:
            lib.kp_destroy(self.w)
            self.w = None

    def state(self):
        assert lib.kp_snapshot(self.w, self.buf, len(self.buf)) == len(self.buf)
        return self.buf.raw

    def run(self, steps, output):
        timing, checksums = [], []
        for frame in range(1, steps + 1):
            start = time.perf_counter_ns()
            valid = lib.kp_step(self.w)
            timing.append((time.perf_counter_ns() - start) / 1e6)
            if not valid:
                raise ValueError("step failed")
            if frame in (6, 14, 25, 42, 60, 77, 95, 111, 147) and output:
                (output / f"{frame:04d}.bin").write_bytes(self.state())
            if frame % 100 == 0 or frame == steps:
                checksums.append(hashlib.sha256(self.state()).hexdigest())
        data = self.state()
        values = array.array("f", data[8:-160016])
        if not all(map(math.isfinite, values)):
            raise ValueError("non-finite field")
        if max(map(abs, values[:65536])) > 2:
            raise ValueError("unstable water")
        values = values[(65536 * 5 + 24000) :][: 512 * 3]
        assert min(math.hypot(x, z) for x, z in zip(values[::3], values[2::3])) >= 0.2509
        timing.sort()
        return dict(
            step_ms={
                **{f"p{p}": timing[math.ceil(p / 100 * steps) - 1] for p in (50, 95, 99)},
                "mean": statistics.mean(timing),
            },
            frame_count=lib.kp_counter(self.w, 0),
            landings=lib.kp_counter(self.w, 1),
            contacts=lib.kp_counter(self.w, 2),
            simd_lanes=lib.kp_simd(self.w),
            state_bytes=len(data),
            sha256=checksums[-1],
            every_100=checksums,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--steps", type=int, default=10000)
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    runs = []
    for index in range(2):
        world = World()
        try:
            runs.append(world.run(args.steps, args.output if index == 0 else None))
        finally:
            world.close()
        print(index, runs[-1]["step_ms"], runs[-1]["sha256"], flush=True)
    ok = runs[0]["every_100"] == runs[1]["every_100"]
    result = dict(
        deterministic=ok,
        steps=args.steps,
        rigid=1000,
        water=[256, 256],
        droplets=4000,
        cloth=512,
        hair=24,
        step_seconds=1 / 120,
        abi=platform.machine(),
        runs=runs,
        compiler=subprocess.check_output(["g++", "-dumpfullversion"], text=True).strip(),
        workloads="axis-aligned translating boxes via swept SAH BVH; convex GJK/EPA tested separately",
    )
    (args.output / "P9_PHYSICS_BENCHMARK_RECEIPT.json").write_text(json.dumps(result, indent=2) + "\n")
    if not ok or max(r["step_ms"]["mean"] for r in runs) >= 2.5:
        raise SystemExit("gate failed")
