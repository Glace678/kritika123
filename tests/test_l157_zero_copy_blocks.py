# 【模块职责】验证 chd_blocks 对零拷贝 C 连续 memoryview 输入与 decompress_into 缓冲复用的行为和堆分配。
# 【上游入口与下游输出】直接调用 chd_blocks.compress / decompress / decompress_into，使用临时 mmap 文件与 tracemalloc 验证。
# 【线程模型与不变量】测试仅操作临时文件并确保所有 memoryview 在关闭 mmap 前释放，不修改仓库任何资产文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更缓冲校验或解压边界时，需同步核对非连续切片拒绝与越界保护用例。
import json
import mmap
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
import pytest

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kritika_client_toolkit.fast_streaming.chd_blocks import (
    BlockErrorCode,
    BlockIntegrityError,
    compress,
    decompress,
    decompress_into,
)
from kritika_client_toolkit.fast_streaming.chd_hash import crc32c

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Requires system liblz4 on Linux")


def _sample_payload(size=65536):
    pattern = bytes(range(256))
    repeats = (size // len(pattern)) + 1
    return (pattern * repeats)[:size]


def test_compress_decompress_bytes_bytearray_and_memoryview():
    raw = _sample_payload(8192)
    expected = compress(raw)
    assert compress(bytearray(raw)) == expected

    padded_raw = b"\xAA" * 17 + raw + b"\xBB" * 19
    with memoryview(padded_raw) as base, base[17 : 17 + len(raw)] as raw_slice:
        assert compress(raw_slice) == expected

    padded_blk = b"\xCC" * 23 + expected + b"\xDD" * 29
    assert decompress(expected, len(raw)) == raw
    assert decompress(bytearray(expected), len(raw)) == raw
    with memoryview(padded_blk) as base, base[23 : 23 + len(expected)] as blk_slice:
        assert decompress(blk_slice, len(raw)) == raw


def test_mmap_readonly_memoryview_zero_copy_slice():
    raw = _sample_payload(16384)
    compressed = compress(raw)
    prefix = b"HDR!" * 16
    raw_offset = len(prefix)
    blk_offset = raw_offset + len(raw) + 32

    with tempfile.TemporaryFile() as fd:
        fd.write(prefix + raw + (b"\x00" * 32) + compressed + b"TAIL")
        fd.flush()
        with mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ) as mm, memoryview(mm) as base:
            with base[raw_offset : raw_offset + len(raw)] as raw_view:
                assert raw_view.readonly
                assert compress(raw_view) == compressed
            with base[blk_offset : blk_offset + len(compressed)] as blk_view:
                assert blk_view.readonly
                assert decompress(blk_view, len(raw)) == raw
                out = bytearray(len(raw))
                assert decompress_into(blk_view, out) == len(raw)
                assert bytes(out) == raw


def test_rejects_non_contiguous_and_non_byte_stride_views():
    raw = _sample_payload(4096)
    compressed = compress(raw)
    padded_raw = bytearray(len(raw) * 2)
    padded_raw[::2] = raw
    padded_blk = bytearray(len(compressed) * 2)
    padded_blk[::2] = compressed

    with memoryview(padded_raw) as raw_base, raw_base[::2] as strided_raw:
        with pytest.raises(ValueError):
            compress(strided_raw)
    with memoryview(raw) as raw_base, raw_base[::-1] as reversed_raw:
        with pytest.raises(ValueError):
            compress(reversed_raw)
    with memoryview(raw) as raw_base, raw_base.cast("H") as u16_raw:
        with pytest.raises(ValueError):
            compress(u16_raw)
    with memoryview(raw) as raw_base, raw_base.cast("B", shape=(64, 64)) as view_2d:
        with pytest.raises(ValueError):
            compress(view_2d)

    out = bytearray(len(raw))
    with memoryview(padded_blk) as blk_base, blk_base[::2] as strided_blk:
        with pytest.raises(ValueError):
            decompress(strided_blk, len(raw))
        with pytest.raises(ValueError):
            decompress_into(strided_blk, out)

    big_out = bytearray(len(raw) * 2)
    with memoryview(big_out) as out_base, out_base[::2] as strided_out:
        with pytest.raises(ValueError):
            decompress_into(compressed, strided_out)
    with memoryview(out) as out_base, out_base.cast("H") as u16_out:
        with pytest.raises(ValueError):
            decompress_into(compressed, u16_out)


def test_decompress_into_reuses_buffer_and_enforces_guards():
    raw_a = _sample_payload(8192)
    raw_b = bytes((i * 7 + 3) & 0xFF for i in range(4096)) * 2
    blk_a = compress(raw_a)
    blk_b = compress(raw_b)

    reusable = bytearray(len(raw_a))
    assert decompress_into(blk_a, reusable) == len(raw_a)
    assert bytes(reusable) == decompress(blk_a, len(raw_a)) == raw_a
    assert decompress_into(blk_b, reusable) == len(raw_b)
    assert bytes(reusable) == decompress(blk_b, len(raw_b)) == raw_b

    arena = bytearray(b"\xEE" * (64 + len(raw_a) + 64))
    with memoryview(arena) as base, base[64 : 64 + len(raw_a)] as dst_slice:
        assert decompress_into(blk_a, dst_slice) == len(raw_a)
    assert bytes(arena[:64]) == b"\xEE" * 64
    assert bytes(arena[64 : 64 + len(raw_a)]) == raw_a
    assert bytes(arena[64 + len(raw_a) :]) == b"\xEE" * 64

    with pytest.raises(TypeError):
        decompress_into(blk_a, bytes(len(raw_a)))
    with memoryview(bytes(len(raw_a))) as ro_out:
        with pytest.raises(TypeError):
            decompress_into(blk_a, ro_out)
    with pytest.raises(ValueError):
        decompress_into(blk_a, bytearray(len(blk_a)))
    with pytest.raises(ValueError):
        decompress_into(blk_a, bytearray(len(raw_a) - 1))
    with pytest.raises(ValueError):
        decompress_into(blk_a[:-2], bytearray(len(raw_a)))
    with pytest.raises(ValueError):
        decompress_into(b"", bytearray(len(raw_a)))


def _measure_peak(fn, iterations):
    tracemalloc.start()
    last = None
    for _ in range(iterations):
        last = fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return last, peak


def test_tracemalloc_decompress_into_reduces_peak_heap_allocation():
    block_size = 65536
    iterations = 500
    raw = _sample_payload(block_size)
    compressed = compress(raw)
    reusable_out = bytearray(block_size)

    with tempfile.TemporaryFile() as fd:
        fd.write(b"\x55" * 4096 + compressed)
        fd.flush()
        with mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ) as mm, memoryview(mm) as base:
            with base[4096 : 4096 + len(compressed)] as blk_view:
                assert decompress(blk_view, block_size) == raw
                assert decompress_into(blk_view, reusable_out) == block_size
                result, decompress_peak = _measure_peak(
                    lambda: decompress(blk_view, block_size), iterations
                )
                written, reuse_peak = _measure_peak(
                    lambda: decompress_into(blk_view, reusable_out), iterations
                )
                assert result == raw
                assert written == block_size
                assert bytes(reusable_out) == raw

    assert decompress_peak >= block_size
    assert reuse_peak < 16384
    assert reuse_peak * 4 < decompress_peak


def test_decompress_into_exact_size_rejects_partial_decode_and_zeroes_buffer():
    short_raw = _sample_payload(4096)
    short_blk = compress(short_raw)
    short_crc = crc32c(short_raw)

    out = bytearray(b"\xA5" * 8192)
    with pytest.raises(BlockIntegrityError) as exc_info:
        decompress_into(short_blk, out)
    assert exc_info.value.code is BlockErrorCode.DECOMPRESS_FAILED
    assert out == bytearray(8192)

    arena = bytearray(b"\xEE" * 64 + b"\xA5" * 8192 + b"\xEE" * 64)
    with memoryview(arena) as base, base[64 : 64 + 8192] as dst_slice:
        with pytest.raises(BlockIntegrityError) as slice_exc:
            decompress_into(short_blk, dst_slice)
    assert slice_exc.value.code is BlockErrorCode.DECOMPRESS_FAILED
    assert bytes(arena[:64]) == b"\xEE" * 64
    assert bytes(arena[64 : 64 + 8192]) == bytes(8192)
    assert bytes(arena[64 + 8192 :]) == b"\xEE" * 64

    relaxed = bytearray(b"\xA5" * 8192)
    assert decompress_into(short_blk, relaxed, expected_crc=short_crc, exact_size=False) == len(short_raw)
    assert bytes(relaxed[: len(short_raw)]) == short_raw
    with pytest.raises(BlockIntegrityError) as bad_crc_exc:
        decompress_into(short_blk, relaxed, expected_crc=short_crc ^ 1, exact_size=False)
    assert bad_crc_exc.value.code is BlockErrorCode.CRC_MISMATCH
    assert relaxed == bytearray(8192)


def test_decompress_into_expected_crc_matches_and_zeroes_on_mismatch():
    raw = _sample_payload(8192)
    blk = compress(raw)
    expected_crc = crc32c(raw)
    out = bytearray(len(raw))

    assert decompress_into(blk, out, expected_crc=expected_crc) == len(raw)
    assert bytes(out) == decompress(blk, len(raw), expected_crc=expected_crc) == raw

    out[:] = b"\xA5" * len(raw)
    with pytest.raises(BlockIntegrityError) as crc_exc:
        decompress_into(blk, out, expected_crc=expected_crc ^ 0x1)
    assert crc_exc.value.code is BlockErrorCode.CRC_MISMATCH
    assert crc_exc.value.expected_crc == (expected_crc ^ 0x1)
    assert crc_exc.value.actual_crc == expected_crc
    assert out == bytearray(len(raw))

    out[:] = b"\xA5" * len(raw)
    with pytest.raises(BlockIntegrityError) as arg_exc:
        decompress_into(blk, out, expected_crc=-1)
    assert arg_exc.value.code is BlockErrorCode.INVALID_BOUNDS
    assert out == bytearray(len(raw))


def _make_fuzz_payload(seed, length):
    rng = random.Random(seed)
    chunk = bytes(rng.randrange(256) for _ in range(min(64, length)))
    buf = bytearray((chunk * ((length // len(chunk)) + 1))[:length])
    for pos in range(0, length, 97):
        buf[pos] ^= (seed + pos) & 0xFF
    return bytes(buf)


def _mutate_lz4(rng, compressed, size, case_index):
    mode = case_index % 4
    mutated = bytearray(compressed)
    if mode == 0:
        mutated[rng.randrange(len(mutated))] ^= 1 << rng.randrange(8)
        return bytes(mutated), size
    if mode == 1:
        for idx in rng.sample(range(len(mutated)), rng.randint(2, min(8, len(mutated)))):
            mutated[idx] ^= rng.randint(1, 255)
        return bytes(mutated), size
    if mode == 2:
        return bytes(mutated[: rng.randint(1, max(1, len(mutated) - 1))]), size
    return bytes(mutated), max(1, size + rng.choice([-17, -1, 1, 17]))


def test_decompress_into_fuzz_1000_seed_15788_zero_silent_pass_and_zero_dirty_bytes():
    rng = random.Random(15788)
    payloads = [_make_fuzz_payload(15788 + i, 2048 + (i * 137) % 4096) for i in range(20)]
    encoded = [(raw, compress(raw), crc32c(raw)) for raw in payloads]

    silent_pass = 0
    dirty_leaks = 0
    detected_codes = set()
    for case_idx in range(1000):
        original, compressed, expected_crc = encoded[case_idx % len(encoded)]
        mutated, declared_size = _mutate_lz4(rng, compressed, len(original), case_idx)
        out = bytearray(b"\xA5" * declared_size)
        try:
            written = decompress_into(mutated, out, expected_crc=expected_crc)
            if written != len(original) or bytes(out) != original:
                silent_pass += 1
        except BlockIntegrityError as err:
            detected_codes.add(err.code)
            if any(out):
                dirty_leaks += 1

    assert silent_pass == 0
    assert dirty_leaks == 0
    assert BlockErrorCode.CRC_MISMATCH in detected_codes
    assert BlockErrorCode.DECOMPRESS_FAILED in detected_codes


def _resolve_python_with_headers():
    candidates = [sys.executable, shutil.which("python3")]
    for exe in candidates:
        if not exe:
            continue
        code = "import json, sysconfig; print(json.dumps([sysconfig.get_config_var('INCLUDEPY'), sysconfig.get_config_var('EXT_SUFFIX')]))"
        try:
            inc, suffix = json.loads(subprocess.check_output([exe, "-c", code], text=True))
        except Exception:
            continue
        if inc and suffix and (Path(inc) / "Python.h").is_file():
            return exe, inc, suffix
    return None


_SSE42_BENCH_SCRIPT = """
import importlib.util, json, statistics, sys, time
sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("_zenith_crc", sys.argv[2])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
from kritika_client_toolkit.fast_streaming import chd_hash, chd_blocks
chd_hash.native_crc = mod.crc32c
chd_hash.backend = mod.backend
raw = (bytes(range(256)) * 256)[:65536]
blk = chd_blocks.compress(raw)
expected = chd_hash.crc32c(raw)
out = bytearray(65536)
for _ in range(50):
    chd_blocks.decompress_into(blk, out)
    chd_blocks.decompress_into(blk, out, expected_crc=expected)
base_samples, crc_samples = [], []
for _ in range(400):
    t0 = time.perf_counter_ns()
    chd_blocks.decompress_into(blk, out)
    t1 = time.perf_counter_ns()
    chd_blocks.decompress_into(blk, out, expected_crc=expected)
    t2 = time.perf_counter_ns()
    base_samples.append((t1 - t0) / 1000.0)
    crc_samples.append((t2 - t1) / 1000.0)
print(json.dumps({
    "backend": mod.backend,
    "match": bytes(out) == raw,
    "base_median_us": statistics.median(base_samples),
    "crc_median_us": statistics.median(crc_samples),
    "overhead_us": statistics.median(crc_samples) - statistics.median(base_samples),
}))
"""


def test_decompress_into_expected_crc_sse42_latency_regression():
    compiler = shutil.which("g++")
    py_info = _resolve_python_with_headers()
    if compiler is None or py_info is None:
        pytest.skip("Requires g++ and CPython headers to benchmark _zenith_crc SSE4.2")
    py_exe, include, suffix = py_info
    cpp_src = Path(ROOT) / "kritika_client_toolkit" / "fast_streaming" / "chd_crc.cpp"
    with tempfile.TemporaryDirectory(prefix="l157_crc_bench_") as tmp:
        so_path = Path(tmp) / ("_zenith_crc" + suffix)
        subprocess.run(
            [compiler, "-std=c++17", "-O3", "-fPIC", "-shared", "-I", include, str(cpp_src), "-o", str(so_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        out = subprocess.check_output([py_exe, "-c", _SSE42_BENCH_SCRIPT, ROOT, str(so_path)], text=True)
    report = json.loads(out.strip())
    assert report["match"] is True
    if report["backend"] != "sse4.2":
        pytest.skip(f"CPU lacks SSE4.2 backend (got {report['backend']})")
    assert report["overhead_us"] < 25.0, f"SSE4.2 CRC overhead {report['overhead_us']:.2f} us exceeded 25 us"
