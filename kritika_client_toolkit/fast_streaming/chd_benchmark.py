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


def _build_touch_offsets(block_size, page_stride):
    if page_stride <= 0:
        raise ValueError("page_stride must be positive")
    offsets = list(range(0, block_size, page_stride))
    last = block_size - 1
    if offsets[-1] != last:
        offsets.append(last)
    return tuple(offsets)


def _align_prefetch_range(offset, window_bytes, mapping_size, page_size):
    aligned_off = (offset // page_size) * page_size
    end = min(mapping_size, offset + window_bytes)
    aligned_end = min(mapping_size, ((end + page_size - 1) // page_size) * page_size)
    aligned_len = max(0, aligned_end - aligned_off)
    return aligned_off, aligned_len


def _prefetch_window(mapping, offset, window_bytes, mapping_size, page_size):
    madvise = getattr(mapping, "madvise", None)
    willneed = getattr(mmap, "MADV_WILLNEED", None)
    if not callable(madvise) or willneed is None:
        return False
    aligned_off, aligned_len = _align_prefetch_range(offset, window_bytes, mapping_size, page_size)
    if aligned_len <= 0:
        return False
    madvise(willneed, aligned_off, aligned_len)
    return True


def _sample_mmap_blocks(
    mapping,
    offsets,
    block_size,
    iterations,
    touch_offsets,
    prefetch,
    window_bytes,
    file_size,
    page_size,
):
    samples_us = []
    checksum = 0
    prefetch_applied = False
    view = memoryview(mapping)
    try:
        for step in range(iterations):
            offset = offsets[step % len(offsets)]
            if prefetch and _prefetch_window(mapping, offset, window_bytes, file_size, page_size):
                prefetch_applied = True
            start = time.perf_counter_ns()
            block = view[offset:offset + block_size]
            for pos in touch_offsets:
                checksum ^= block[pos]
            block.release()
            samples_us.append((time.perf_counter_ns() - start) / 1000.0)
    finally:
        view.release()
    return samples_us, checksum, prefetch_applied


def _validate_mmap_params(block_size, iterations, prefetch_window_blocks, require_page_aligned, granularity):
    if block_size <= 0:
        raise ValueError("block_size must be positive")
    if require_page_aligned and block_size % granularity != 0:
        raise ValueError(f"block_size must be a positive multiple of {granularity}")
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    if prefetch_window_blocks <= 0:
        raise ValueError("prefetch_window_blocks must be positive")


def benchmark_mmap_blocks(
    path,
    block_size=65536,
    iterations=256,
    page_stride=mmap.PAGESIZE,
    prefetch=False,
    prefetch_window_blocks=1,
    require_page_aligned=True,
):
    granularity = mmap.ALLOCATIONGRANULARITY
    page_size = mmap.PAGESIZE
    _validate_mmap_params(block_size, iterations, prefetch_window_blocks, require_page_aligned, granularity)
    touch_offsets = _build_touch_offsets(block_size, page_stride)
    file_path = Path(path)
    file_size = file_path.stat().st_size
    if file_size < block_size:
        raise ValueError("file smaller than block_size")
    offsets = list(range(0, file_size - block_size + 1, block_size))
    window_bytes = block_size * prefetch_window_blocks
    with file_path.open("rb") as source:
        mapping = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            samples_us, checksum, prefetch_applied = _sample_mmap_blocks(
                mapping, offsets, block_size, iterations, touch_offsets,
                bool(prefetch), window_bytes, file_size, page_size,
            )
        finally:
            mapping.close()
    ordered = sorted(samples_us)
    return dict(
        block_size=block_size,
        iterations=iterations,
        aligned_blocks=len(offsets),
        page_aligned=block_size % granularity == 0,
        page_size=page_size,
        page_stride=page_stride,
        pages_touched_per_block=len({pos // page_size for pos in touch_offsets}),
        prefetch_enabled=bool(prefetch),
        prefetch_applied=prefetch_applied,
        prefetch_window_blocks=prefetch_window_blocks,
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
    parser.add_argument("--mmap-page-stride", type=int, default=mmap.PAGESIZE)
    parser.add_argument("--mmap-prefetch", action="store_true")
    parser.add_argument("--mmap-prefetch-window-blocks", type=int, default=1)
    args = parser.parse_args(argv)
    if args.max_p99_ns is not None and args.max_p99_ns <= 0:
        parser.error("--max-p99-ns must be positive")
    receipt = experiment(args.oracle.resolve(strict=True), args.folder.resolve(strict=True))
    if args.mmap_block_file is not None:
        receipt["mmap_blocks"] = benchmark_mmap_blocks(
            args.mmap_block_file.resolve(strict=True),
            block_size=args.block_size,
            iterations=args.block_iterations,
            page_stride=args.mmap_page_stride,
            prefetch=args.mmap_prefetch,
            prefetch_window_blocks=args.mmap_prefetch_window_blocks,
        )
    exit_code = evaluate_exit_code(receipt, max_p99_ns=args.max_p99_ns)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
    print(json.dumps({k: v for k, v in receipt.items() if k != "runs"}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
