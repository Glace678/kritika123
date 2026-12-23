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
import platform

def default_library():
    names = {
        "Windows": "kritika_phys_next.dll",
        "Darwin": "libkritika_phys_next.dylib",
    }
    return Path(__file__).with_name(names.get(platform.system(), "libkritika_phys_next.so"))


def load_library(path):
    """Bind the exact caller-selected kernel; don't guess a DLL on the system path."""
    kernel = ct.CDLL(str(Path(path).resolve(strict=True)))
    ptr = ct.c_void_p
    signatures = {
        "create": (ptr, [ct.c_uint32, ct.c_int]),
        "destroy": (None, [ptr]),
        "snapshot": (ct.c_size_t, [ptr, ptr, ct.c_size_t]),
        "step": (ct.c_int, [ptr]),
        "simd": (ct.c_int, [ptr]),
        "counter": (ct.c_uint64, [ptr, ct.c_int]),
        "splash": (ct.c_int, [ptr, ct.c_int, ct.c_int, ct.c_float]),
    }
    for name, (result, arguments) in signatures.items():
        native = getattr(kernel, "kp_" + name)
        native.argtypes = arguments
        native.restype = result
    detail = getattr(kernel, "kp_last_world_error", None)
    if detail is not None:
        detail.argtypes = []
        detail.restype = ct.c_int
    return kernel


def world_error(kernel, operation):
    """Older kernels return only failure; never label an unknown reason as out of memory."""
    native = getattr(kernel, "kp_last_world_error", None)
    code = native() if native is not None else 0
    errors = {
        1: (ValueError, "physics world is closed or missing"),
        2: (MemoryError, "physics world allocation failed"),
        3: (RuntimeError, "rigid body backend unavailable"),
        4: (RuntimeError, "physics world initialization failed"),
        5: (RuntimeError, "physics world step failed"),
    }
    kind, detail = errors.get(code, (RuntimeError, f"physics {operation} failed (no native detail)"))
    return kind(detail)


class World:
    def __init__(self, seed=0xDEC13, scalar=False, kernel=None):
        self.kernel = kernel if kernel is not None else load_library(default_library())
        self.w = self.kernel.kp_create(seed, scalar)
        if not self.w:
            raise world_error(self.kernel, "world creation")
        try:
            self.buf = ct.create_string_buffer(self.kernel.kp_snapshot(self.w, None, 0))
        except (MemoryError, OverflowError):
            self.close()
            raise

    def close(self):
        if self.w:
            self.kernel.kp_destroy(self.w)
            self.w = None

    def _snapshot_view(self):
        if not self.w or self.kernel.kp_snapshot(self.w, self.buf, len(self.buf)) != len(self.buf):
            raise RuntimeError("physics snapshot did not fill the owned buffer")
        return memoryview(self.buf).cast("B").toreadonly()

    def state(self):
        """Return an immutable snapshot that remains valid after this world takes another step."""
        return bytes(self._snapshot_view())

    def run(self, steps, output):
        if steps <= 0:
            raise ValueError("physics workload must contain at least one step")
        timing, checksums = [], []
        for frame in range(1, steps + 1):
            start = time.perf_counter_ns()
            valid = self.kernel.kp_step(self.w)
            timing.append((time.perf_counter_ns() - start) / 1e6)
            if not valid:
                raise world_error(self.kernel, "step")
            write_frame = bool(output) and frame in (6, 14, 25, 42, 60, 77, 95, 111, 147)
            checksum_frame = frame % 100 == 0 or frame == steps
            if write_frame or checksum_frame:
                data = self._snapshot_view()
                if write_frame:
                    (output / f"{frame:04d}.bin").write_bytes(data)
                if checksum_frame:
                    checksums.append(hashlib.sha256(data).hexdigest())
        # The last step is always a checksum frame; scan the same immutable-in-this-scope buffer.
        values = data[8:-160016].cast("f")
        if not all(map(math.isfinite, values)):
            raise ValueError("non-finite field")
        if max(map(abs, values[:65536])) > 2:
            raise ValueError("unstable water")
        values = values[(65536 * 5 + 24000) :][: 512 * 3]
        if min(math.hypot(x, z) for x, z in zip(values[::3], values[2::3])) < 0.2509:
            raise ValueError("cloth entered the excluded inner radius")
        timing.sort()
        return dict(
            step_ms={
                **{f"p{p}": timing[math.ceil(p / 100 * steps) - 1] for p in (50, 95, 99)},
                "mean": statistics.mean(timing),
            },
            frame_count=self.kernel.kp_counter(self.w, 0),
            landings=self.kernel.kp_counter(self.w, 1),
            contacts=self.kernel.kp_counter(self.w, 2),
            simd_lanes=self.kernel.kp_simd(self.w),
            state_bytes=len(data),
            sha256=checksums[-1],
            every_100=checksums,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--steps", type=int, default=10000)
    p.add_argument("--library", type=Path, default=default_library(),
                   help="Exact project physics DLL, shared object or dylib produced by this build.")
    args = p.parse_args()
    if args.steps <= 0:
        p.error("--steps must be greater than zero")
    library = args.library.resolve(strict=True)
    kernel = load_library(library)
    args.output.mkdir(exist_ok=True, parents=True)
    runs = []
    for index in range(2):
        world = World(kernel=kernel)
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
        library=library.name,
        library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
        workloads="axis-aligned translating boxes via swept SAH BVH; convex GJK/EPA tested separately",
    )
    (args.output / "P9_PHYSICS_BENCHMARK_RECEIPT.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    if not ok or max(r["step_ms"]["mean"] for r in runs) >= 2.5:
        raise SystemExit("gate failed")
