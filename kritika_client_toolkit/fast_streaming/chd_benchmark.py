# 【模块职责】独立进程复验有限域双射、异常索引与随机寻址，保留全部分批原数与 P50/P95/P99 统计。
# 【上游入口与下游输出】由 chd_catalog 的私有清单及原生只读工具生成 SHA 绑定的报告。
# 【线程模型与不变量】预散列不代替完整路径；计时循环不开启 tracemalloc，CLI 默认按 35 ns 门槛退出。
# 【安全修改指南（供人类与轻量 AI 阅读）】核验性能时同时检查每次进程 ID、命令退出码、分位汇总和源文件摘要。
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import statistics
import subprocess
import time
import tracemalloc

from .chd_perfect_hash import Index


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _percentile(ordered, quantile):
    if not ordered:
        raise ValueError("empty timing sample")
    if not 0.0 <= quantile <= 1.0:
        raise ValueError("quantile out of range")
    index = min(len(ordered) - 1, int(len(ordered) * quantile))
    return ordered[index]


def _summarize(values):
    return [min(values), statistics.median(values), max(values)]


def sample(binary, folder, size, seed):
    process = subprocess.Popen(
        [binary, "fast_vfs_chd.idx", "keys.txt", str(seed)],
        cwd=folder,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    stdout, stderr = process.communicate(timeout=120)
    if process.returncode or stderr:
        raise RuntimeError(f"native probe returned {process.returncode}: {stderr[:250]}")
    header, *lines = stdout.splitlines()
    tokens = header.split()
    result = dict(zip(tokens[::2], map(int, tokens[1::2]), strict=True))
    if result["slots"] != size or result["seed"] != seed or result["batch"] * result["blocks"] < 1_000_000:
        raise ValueError("missing samples")
    result["pid"] = process.pid
    signatures = set()
    batch = result["batch"]
    for line in lines:
        label, signature, *items = line.split()
        data = list(map(int, items))
        if len(data) != result["blocks"] or min(data) <= 0:
            raise ValueError("missing timing block")
        signatures.add(signature)
        ordered = sorted(data)
        result[label] = dict(
            raw_ns=data,
            p50_ns=statistics.median(ordered) / batch,
            p95_ns=_percentile(ordered, 0.95) / batch,
            p99_ns=_percentile(ordered, 0.99) / batch,
        )
    if len(lines) != 2 or len(signatures) != 1:
        raise ValueError("native mismatch")
    result["digest"] = next(iter(signatures))
    return result


def experiment(binary, folder):
    index = folder / "fast_vfs_chd.idx"
    keys = folder / "keys.txt"
    with Index(index) as view:
        size = view.total
    hashes = {f.name: digest(f) for f in (index, keys, binary)}
    runs = [sample(binary, folder, size, seed) for seed in (59021, 90137, 31003)]
    if hashes != {f.name: digest(f) for f in (index, keys, binary)}:
        raise ValueError("changed inputs")
    if len({r["pid"] for r in runs}) != len(runs):
        raise ValueError("non-unique processes")
    medians = {}
    p95 = {}
    p99 = {}
    for key in ("canonical_utf8", "prehashed"):
        medians[key] = _summarize([r[key]["p50_ns"] for r in runs])
        p95[key] = _summarize([r[key]["p95_ns"] for r in runs])
        p99[key] = _summarize([r[key]["p99_ns"] for r in runs])
    measured = medians["canonical_utf8"][1]
    return dict(
        files=hashes,
        unique_keys=size,
        tested_per_process=runs[0]["blocks"] * runs[0]["batch"],
        medians_ns=medians,
        p95_ns=p95,
        p99_ns=p99,
        paths_below_40ns=measured < 40,
        paths_below_35ns=measured < 35,
        unit="ns per lookup, medians of per-block means",
        runs=runs,
    )


def benchmark_mmap_blocks(path, block_size=65536, iterations=256):
    granularity = mmap.ALLOCATIONGRANULARITY
    if block_size <= 0 or block_size % granularity != 0:
        raise ValueError(f"block_size must be a positive multiple of {granularity}")
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    file_path = Path(path)
    file_size = file_path.stat().st_size
    if file_size < block_size:
        raise ValueError("file smaller than block_size")
    offsets = list(range(0, file_size - block_size + 1, block_size))
    samples_us = []
    checksum = 0
    with file_path.open("rb") as source:
        mapping = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        view = memoryview(mapping)
        try:
            for step in range(iterations):
                offset = offsets[step % len(offsets)]
                start = time.perf_counter_ns()
                block = view[offset:offset + block_size]
                checksum ^= block[0] ^ block[-1]
                block.release()
                elapsed_ns = time.perf_counter_ns() - start
                samples_us.append(elapsed_ns / 1000.0)
        finally:
            view.release()
            mapping.close()
    ordered = sorted(samples_us)
    return dict(
        block_size=block_size,
        iterations=iterations,
        aligned_blocks=len(offsets),
        page_aligned=True,
        p50_us=statistics.median(ordered),
        p95_us=_percentile(ordered, 0.95),
        p99_us=_percentile(ordered, 0.99),
        checksum=checksum,
        unit="us per block",
    )


def measure_heap_allocation(func, *args, **kwargs):
    started = not tracemalloc.is_tracing()
    if started:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before, _ = tracemalloc.get_traced_memory()
        result = func(*args, **kwargs)
        after, peak = tracemalloc.get_traced_memory()
    finally:
        if started:
            tracemalloc.stop()
    return dict(
        result=result,
        current_bytes=after,
        delta_bytes=max(0, after - before),
        peak_bytes=peak,
        peak_delta_bytes=max(0, peak - before),
    )


def evaluate_exit_code(receipt, max_p99_ns=None):
    if max_p99_ns is not None and max_p99_ns <= 0:
        raise ValueError("max_p99_ns must be positive")
    if not receipt["paths_below_35ns"]:
        return 1
    if max_p99_ns is not None and receipt["p99_ns"]["canonical_utf8"][1] > max_p99_ns:
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("oracle", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--max-p99-ns", type=float, default=None)
    parser.add_argument("--mmap-block-file", type=Path, default=None)
    parser.add_argument("--block-size", type=int, default=65536)
    parser.add_argument("--block-iterations", type=int, default=256)
    args = parser.parse_args(argv)
    if args.max_p99_ns is not None and args.max_p99_ns <= 0:
        parser.error("--max-p99-ns must be positive")
    receipt = experiment(args.oracle.resolve(strict=True), args.folder.resolve(strict=True))
    if args.mmap_block_file is not None:
        receipt["mmap_blocks"] = benchmark_mmap_blocks(
            args.mmap_block_file.resolve(strict=True),
            block_size=args.block_size,
            iterations=args.block_iterations,
        )
    exit_code = evaluate_exit_code(receipt, max_p99_ns=args.max_p99_ns)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
    print(json.dumps({k: v for k, v in receipt.items() if k != "runs"}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
