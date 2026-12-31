# 【模块职责】在同一合法 CPU 核上交替执行原生衣物基线和候选，检查完整轨迹。
# 【上游入口与下游输出】输入两个经操作者确认的本地可执行程序及自有姿态流；输出三组原始数组。
# 【线程模型与不变量】读进程和证据进程分核，采样串行；一次不匹配即失败，不跳读或偷换帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】只运行自己冷编且复核的程序；不能混用中位数、最小值或最优单轮。
"""Measure real ABI on an isolated CPU and store unrounded stage timings independently."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile


RATES = (30, 60, 120, 144, 240)
FRAME = struct.Struct("<6Q")
OUTSIDE = ("due_ns", "advance_ns", "read_ns", "whole_ns")


def read_exact(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise RuntimeError("timing or trajectory was truncated")
    return data


def cpu_mask(pid, cpus=None):
    """Read or replace one owned process's affinity and return the kernel's actual mask."""
    if os.name != "nt":
        if cpus is not None:
            os.sched_setaffinity(pid, cpus)
        return set(os.sched_getaffinity(pid))

    import ctypes as ct
    from ctypes import wintypes

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.SetProcessAffinityMask.argtypes = (wintypes.HANDLE, ct.c_size_t)
    kernel.GetProcessAffinityMask.argtypes = (
        wintypes.HANDLE, ct.POINTER(ct.c_size_t), ct.POINTER(ct.c_size_t),
    )
    # PROCESS_QUERY_INFORMATION; request PROCESS_SET_INFORMATION only when setting affinity.
    access = 0x0400 if cpus is None else 0x0600
    handle = kernel.OpenProcess(access, False, pid)
    if not handle:
        raise ct.WinError(ct.get_last_error())
    try:
        if cpus is not None and not kernel.SetProcessAffinityMask(handle, sum(1 << core for core in cpus)):
            raise ct.WinError(ct.get_last_error())
        actual, system = ct.c_size_t(), ct.c_size_t()
        if not kernel.GetProcessAffinityMask(handle, ct.byref(actual), ct.byref(system)):
            raise ct.WinError(ct.get_last_error())
        return {core for core in range(actual.value.bit_length()) if actual.value & (1 << core)}
    finally:
        kernel.CloseHandle(handle)


def pin(pid, cpus):
    if cpu_mask(pid, cpus) != cpus:
        raise RuntimeError(f"OS did not grant CPU affinity {sorted(cpus)}")


def capture(root, name, pose_path, cpu):
    exe = root / name
    if os.name == "nt":
        exe = exe / "fabric_timing_witness.exe"
    with pose_path.open("rb") as poses, tempfile.TemporaryFile() as errors, subprocess.Popen(
        [str(exe.resolve(strict=True))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
    ) as proc:
        try:
            # No sample can begin until the child receives all 481 poses and EOF.
            pin(proc.pid, {cpu})
            with proc.stdin:
                shutil.copyfileobj(poses, proc.stdin)
            with proc.stdout:
                result = run_rates(proc.stdout)
            status = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
        errors.seek(0)
        detail = errors.read()
        if status or detail:
            raise RuntimeError(f"{name} exit {status}: {detail.decode(errors='replace')}")
        return dict(pid=proc.pid, name=name, core=cpu, samples=result)


def run_rates(stream):
    size, count = struct.unpack("<2Q", read_exact(stream, 16))
    if count != len(RATES) or not 4000 <= size <= 32768:
        raise ValueError("Invalid fabric frame dimensions")
    out = {}
    for rate in RATES:
        observed, frames, startup = struct.unpack("<3Q", read_exact(stream, 24))
        if observed != rate or frames != 2 * rate:
            raise ValueError(f"Unexpected frame count or rate: {observed}, {frames}")
        out[rate] = read_rate(stream, size, frames)
        out[rate]["startup_ns"] = startup
    if stream.read(1):
        raise ValueError("Unexpected trailing fabric sample data")
    return out


def read_rate(stream, size, frames):
    raw = []
    hashes = []
    greatest = dict(corrections=0, pins=0, rescues=0)
    trace = hashlib.sha256()
    step = 0
    for frame in range(1, frames + 1):
        header = FRAME.unpack(read_exact(stream, FRAME.size))
        snapshot = read_exact(stream, size)
        tick, corrections, pins, rescues = struct.unpack_from("<4Q", snapshot)
        if header[0] != frame or tick <= step or tick - step != header[1]:
            raise ValueError(f"Fabric step mismatch at frame {frame}")
        greatest = dict(corrections=corrections, pins=pins, rescues=rescues)
        step = tick
        raw.append(header)
        trace.update(snapshot)
        hashes.append(hashlib.sha256(snapshot).hexdigest())
    if step != 480:
        raise ValueError(f"Expected 480 steps, received {step}")
    return dict(frames=raw, states=hashes, totals=greatest, trajectory=trace.hexdigest())


def distribution(samples):
    ordered = sorted(samples)
    return dict(min_ns=ordered[0], max_ns=ordered[-1], p50_ns=statistics.median(ordered),
                p95_ns=ordered[math.ceil(.95 * len(ordered)) - 1],
                p99_ns=ordered[math.ceil(.99 * len(ordered)) - 1])


def disclosure(runs):
    if len(runs) != 6 or len({row["pid"] for row in runs}) != 6:
        raise ValueError("Expected six independent native runs")
    expected = runs[0]["samples"]
    output = {}
    for run in runs:
        for rate in RATES:
            observed = run["samples"][rate]
            if any(observed[key] != expected[rate][key] for key in ("states", "totals", "trajectory")):
                raise ValueError(f"{run['name']}: numerical trajectory differs at {rate} FPS")
            frames = observed["frames"]
            measured = {name: distribution([row[index] for row in frames])
                        for index, name in enumerate(OUTSIDE, 2)}
            measured["whole_over_120000_ns"] = sum(row[5] >= 120000 for row in frames)
            measured["advance_over_120000_ns"] = sum(row[3] >= 120000 for row in frames)
            output.setdefault(run["name"], {}).setdefault(rate, []).append(measured)
    return output


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: fabric_paired_timing.py <pose-stream> <cpu>")
    root = Path.cwd()
    poses = Path(sys.argv[1]).resolve(strict=True)
    if not poses.is_file() or poses.stat().st_size != 481 * (20 * 3 + 3 + 1) * 8:
        raise ValueError("The witness needs exactly 481 complete owned poses")
    cpu = int(sys.argv[2])
    pid = os.getpid()
    affinity = cpu_mask(pid)
    if cpu not in affinity or len(affinity) < 2:
        raise ValueError("Choose an allowed worker CPU and leave a separate CPU for the reader")
    result = []
    try:
        pin(pid, {min(affinity - {cpu})})
        for order in (("native", "candidate"), ("candidate", "native"), ("native", "candidate")):
            for name in order:
                result.append(capture(root, name, poses, cpu))
    finally:
        pin(pid, affinity)
    summary = disclosure(result)
    with (root / "records.json").open("x") as file:
        json.dump(result, file, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
