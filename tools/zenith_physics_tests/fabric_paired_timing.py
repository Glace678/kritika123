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
import statistics
import struct
import subprocess
import sys


RATES = (30, 60, 120, 144, 240)
FRAME = struct.Struct("<6Q")
OUTSIDE = ("due_ns", "advance_ns", "read_ns", "whole_ns")


def read_exact(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise RuntimeError("timing or trajectory was truncated")
    return data


def capture(exe, pose_path, cpu):
    with pose_path.open("rb") as source, subprocess.Popen(
        ["taskset", "-c", str(cpu), str(exe)], stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as proc:
        result = run_rates(proc.stdout)
        err = proc.stderr.read()
        if proc.wait(timeout=30) or err:
            raise RuntimeError(err.decode(errors="replace"))
        return dict(pid=proc.pid, name=exe.name, core=cpu, samples=result)


def run_rates(stream):
    size, count = struct.unpack("<2Q", read_exact(stream, 16))
    assert count == len(RATES) and 4000 <= size <= 32768
    out = {}
    for rate in RATES:
        observed, frames, startup = struct.unpack("<3Q", read_exact(stream, 24))
        assert observed == rate and frames == 2 * rate
        out[rate] = read_rate(stream, size, frames)
        out[rate]["startup_ns"] = startup
    assert not stream.read(1)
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
        assert header[0] == frame and tick > step and tick - step == header[1]
        greatest = dict(corrections=corrections, pins=pins, rescues=rescues)
        step = tick
        raw.append(header)
        trace.update(snapshot)
        hashes.append(hashlib.sha256(snapshot).hexdigest())
    assert step == 480
    return dict(frames=raw, states=hashes, totals=greatest, trajectory=trace.hexdigest())


def distribution(samples):
    ordered = sorted(samples)
    return dict(min_ns=ordered[0], max_ns=ordered[-1], p50_ns=statistics.median(ordered),
                p95_ns=ordered[math.ceil(.95 * len(ordered)) - 1],
                p99_ns=ordered[math.ceil(.99 * len(ordered)) - 1])


def disclosure(runs):
    assert len({row["pid"] for row in runs}) == 6
    expected = runs[0]["samples"]
    output = {}
    for run in runs:
        for rate in RATES:
            observed = run["samples"][rate]
            assert observed["states"] == expected[rate]["states"]
            assert observed["totals"] == expected[rate]["totals"]
            assert observed["trajectory"] == expected[rate]["trajectory"]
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
    assert poses.is_file() and poses.stat().st_size == 481 * (20 * 3 + 3 + 1) * 8
    cpu = int(sys.argv[2])
    affinity = set(os.sched_getaffinity(0))
    assert cpu in affinity and len(affinity) >= 2
    reader = min(affinity - {cpu})
    # Pin the only streaming reader away from native computations and never overlap trials.
    os.sched_setaffinity(0, {reader})
    result = []
    for order in (("native", "candidate"), ("candidate", "native"), ("native", "candidate")):
        for name in order:
            row = capture(root / name, poses, cpu)
            result.append(row)
    summary = disclosure(result)
    with (root / "records.json").open("x") as file:
        json.dump(result, file, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
