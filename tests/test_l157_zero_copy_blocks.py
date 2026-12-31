# 【模块职责】验证 chd_blocks 对零拷贝 C 连续 memoryview 输入与 decompress_into 缓冲复用的行为和堆分配。
# 【上游入口与下游输出】直接调用 chd_blocks.compress / decompress / decompress_into，使用临时 mmap 文件与 tracemalloc 验证。
# 【线程模型与不变量】测试仅操作临时文件并确保所有 memoryview 在关闭 mmap 前释放，不修改仓库任何资产文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更缓冲校验或解压边界时，需同步核对非连续切片拒绝与越界保护用例。
import mmap
from pathlib import Path
import sys
import tempfile
import tracemalloc
import pytest

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kritika_client_toolkit.fast_streaming.chd_blocks import (
    compress,
    decompress,
    decompress_into,
)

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
