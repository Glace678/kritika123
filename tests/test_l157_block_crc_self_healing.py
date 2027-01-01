# 【模块职责】验证 chd_blocks.py 的端到端 CRC32C 校验、1,000+ 组畸形 LZ4 Fuzz 零放行、坏块隔离表与原始源回退自愈。
# 【上游入口与下游输出】直接覆盖 decompress、read_verified_block、read_block_with_fallback、BadBlockQuarantine 及 warmup.blk 集成回退。
# 【线程模型与不变量】所有样本在独立内存与临时目录中构造，固定随机种子确保 100% 可复现，绝不修改任何原版资产字节。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止放宽 Fuzz 静默放行阈值（必须为 0）或改写既有异常继承契约（BlockIntegrityError 继承 ValueError）。
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import random
import sys
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kritika_client_toolkit.fast_streaming import chd_blocks
from kritika_client_toolkit.fast_streaming.chd_blocks import (
    BadBlockQuarantine,
    BlockErrorCode,
    BlockIntegrityError,
    BlockStatus,
    CODEC_LZ4,
    CODEC_STORED,
    compress,
    decompress,
    read_block_with_fallback,
    read_verified_block,
)
from kritika_client_toolkit.fast_streaming.chd_hash import crc32c
from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache, stage_pack


def _make_asset_payload(seed, length):
    rng = random.Random(seed)
    chunk = bytes(rng.randrange(256) for _ in range(min(64, length)))
    repeated = (chunk * ((length // len(chunk)) + 1))[:length]
    buf = bytearray(repeated)
    for pos in range(0, length, 97):
        buf[pos] ^= (seed + pos) & 0xFF
    return bytes(buf)


def _mutate_lz4_sample(rng, compressed, size, case_index):
    mode = case_index % 4
    mutated = bytearray(compressed)
    if mode == 0:
        idx = rng.randrange(len(mutated))
        mutated[idx] ^= 1 << rng.randrange(8)
        return bytes(mutated), size
    if mode == 1:
        count = rng.randint(2, min(8, len(mutated)))
        for idx in rng.sample(range(len(mutated)), count):
            mutated[idx] ^= rng.randint(1, 255)
        return bytes(mutated), size
    if mode == 2:
        cut = rng.randint(1, max(1, len(mutated) - 1))
        return bytes(mutated[:cut]), size
    delta = rng.choice([-17, -1, 1, 17])
    return bytes(mutated), max(1, size + delta)


def _corrupt_bytes(rng, payload, multi_byte):
    buf = bytearray(payload)
    if not multi_byte:
        idx = rng.randrange(len(buf))
        buf[idx] ^= 1 << rng.randrange(8)
        return bytes(buf)
    count = rng.randint(2, min(12, len(buf)))
    for idx in rng.sample(range(len(buf)), count):
        buf[idx] ^= rng.randint(1, 255)
    return bytes(buf)


def _corrupt_lz4_block(rng, compressed, original, multi_byte):
    for _ in range(32):
        candidate = _corrupt_bytes(rng, compressed, multi_byte)
        try:
            if decompress(candidate, len(original)) != original:
                return candidate
        except ValueError:
            return candidate
    raise AssertionError("failed to synthesize effective LZ4 corruption")


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux system liblz4")
def test_l157_fuzz_1000_lz4_mutations_zero_silent_pass():
    rng = random.Random(15788)
    payloads = [_make_asset_payload(15788 + i, 2048 + (i * 137) % 4096) for i in range(20)]
    encoded = [(raw, compress(raw), crc32c(raw)) for raw in payloads]

    silent_without_crc = 0
    silent_with_crc = 0
    detected_codes = set()

    for case_idx in range(1000):
        original, compressed, expected_crc = encoded[case_idx % len(encoded)]
        mutated, declared_size = _mutate_lz4_sample(rng, compressed, len(original), case_idx)

        try:
            legacy_out = decompress(mutated, declared_size)
            if legacy_out != original:
                silent_without_crc += 1
        except ValueError:
            pass

        try:
            verified_out = decompress(mutated, declared_size, expected_crc=expected_crc)
            if verified_out != original:
                silent_with_crc += 1
        except BlockIntegrityError as err:
            assert isinstance(err, ValueError)
            detected_codes.add(err.code)

    assert silent_without_crc > 0, "Fuzz corpus should reproduce silent corruption without CRC"
    assert silent_with_crc == 0, f"Expected 0 silent pass-through with CRC, got {silent_with_crc}"
    assert BlockErrorCode.CRC_MISMATCH in detected_codes
    assert BlockErrorCode.DECOMPRESS_FAILED in detected_codes


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux system liblz4")
def test_l157_120_bad_blocks_self_healing_lz4_and_stored():
    rng = random.Random(1578801)
    quarantine = BadBlockQuarantine()
    archive = {}
    detected = 0
    quarantined_count = 0
    recovered = 0

    for idx in range(120):
        block_id = f"assets/l157/block_{idx:03d}.mesh"
        original = _make_asset_payload(2000 + idx, 1024 + (idx % 7) * 512)
        expected_crc = crc32c(original)
        archive[block_id] = original
        multi_byte = (idx % 2) == 1
        use_lz4 = idx < 60

        if use_lz4:
            cached = _corrupt_lz4_block(rng, compress(original), original, multi_byte)
            codec = CODEC_LZ4
        else:
            cached = _corrupt_bytes(rng, original, multi_byte)
            codec = CODEC_STORED

        result = read_block_with_fallback(
            block_id,
            cached,
            len(original),
            codec=codec,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=archive.__getitem__,
        )

        assert result.status is BlockErrorCode.OK
        assert result.source == "fallback"
        assert result.recovered_via_fallback is True
        assert result.quarantined is True
        assert result.crc32c == expected_crc
        assert sha256(result.data).digest() == sha256(original).digest()

        detected += 1
        if quarantine.is_quarantined(block_id):
            quarantined_count += 1
        if result.data == original:
            recovered += 1

    assert detected == 120
    assert quarantined_count == 120
    assert recovered == 120
    assert len(quarantine) == 120


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux system liblz4")
def test_quarantined_block_short_circuits_cache_decode():
    quarantine = BadBlockQuarantine()
    original = _make_asset_payload(99, 4096)
    expected_crc = crc32c(original)
    compressed = bytearray(compress(original))
    compressed[len(compressed) // 2] ^= 0xFF
    block_id = "assets/hero/weapon.dds"

    fallback_calls = []

    def fallback(key):
        fallback_calls.append(key)
        return original

    first = read_block_with_fallback(
        block_id,
        bytes(compressed),
        len(original),
        codec=CODEC_LZ4,
        expected_crc=expected_crc,
        quarantine=quarantine,
        fallback_reader=fallback,
    )
    assert first.recovered_via_fallback is True
    assert first.data == original
    assert quarantine.is_quarantined(block_id)

    with patch.object(chd_blocks, "decompress", side_effect=AssertionError("cache decode must be skipped")):
        second = read_block_with_fallback(
            block_id,
            bytes(compressed),
            len(original),
            codec=CODEC_LZ4,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=fallback,
        )

    assert second.status is BlockStatus.OK
    assert second.source == "fallback"
    assert second.initial_error is BlockErrorCode.QUARANTINED
    assert second.data == original
    assert fallback_calls == [block_id, block_id]


def test_deterministic_error_codes_without_fallback():
    quarantine = BadBlockQuarantine()
    original = _make_asset_payload(77, 512)
    expected_crc = crc32c(original)
    corrupted = bytearray(original)
    corrupted[10] ^= 0x01

    with pytest.raises(BlockIntegrityError) as crc_exc:
        read_block_with_fallback(
            "stored/bad.bin",
            bytes(corrupted),
            len(original),
            codec=CODEC_STORED,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=None,
        )
    assert isinstance(crc_exc.value, ValueError)
    assert crc_exc.value.code is BlockErrorCode.CRC_MISMATCH
    assert crc_exc.value.expected_crc == expected_crc
    assert crc_exc.value.actual_crc == crc32c(bytes(corrupted))
    assert quarantine.is_quarantined("stored/bad.bin")

    with pytest.raises(BlockIntegrityError) as quarantined_exc:
        read_block_with_fallback(
            "stored/bad.bin",
            original,
            len(original),
            codec=CODEC_STORED,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=None,
        )
    assert quarantined_exc.value.code is BlockErrorCode.QUARANTINED

    with pytest.raises(BlockIntegrityError) as bounds_exc:
        read_verified_block(original[:-1], len(original), codec=CODEC_STORED, expected_crc=expected_crc)
    assert bounds_exc.value.code is BlockErrorCode.INVALID_BOUNDS

    with pytest.raises(BlockIntegrityError) as codec_exc:
        read_verified_block(original, len(original), codec=99, expected_crc=expected_crc)
    assert codec_exc.value.code is BlockErrorCode.INVALID_BOUNDS

    with pytest.raises(BlockIntegrityError) as bad_crc_arg:
        read_verified_block(original, len(original), codec=CODEC_STORED, expected_crc=-1)
    assert bad_crc_arg.value.code is BlockErrorCode.INVALID_BOUNDS


def test_fallback_failure_error_codes():
    quarantine = BadBlockQuarantine()
    original = _make_asset_payload(78, 512)
    expected_crc = crc32c(original)
    corrupted = bytearray(original)
    corrupted[10] ^= 0x01

    def broken_reader(_key):
        raise OSError("archive offline")

    with pytest.raises(BlockIntegrityError) as fb_io_exc:
        read_block_with_fallback(
            "stored/bad.bin",
            bytes(corrupted),
            len(original),
            codec=CODEC_STORED,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=broken_reader,
        )
    assert fb_io_exc.value.code is BlockErrorCode.FALLBACK_FAILED
    assert isinstance(fb_io_exc.value.cause, OSError)

    with pytest.raises(BlockIntegrityError) as fb_corrupt_exc:
        read_block_with_fallback(
            "stored/bad.bin",
            bytes(corrupted),
            len(original),
            codec=CODEC_STORED,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=lambda _key: bytes(corrupted),
        )
    assert fb_corrupt_exc.value.code is BlockErrorCode.FALLBACK_FAILED

    with pytest.raises(BlockIntegrityError) as fb_size_exc:
        read_block_with_fallback(
            "stored/bad.bin",
            bytes(corrupted),
            len(original),
            codec=CODEC_STORED,
            expected_crc=expected_crc,
            quarantine=quarantine,
            fallback_reader=lambda _key: original[:-4],
        )
    assert fb_size_exc.value.code is BlockErrorCode.FALLBACK_FAILED


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux system liblz4")
def test_warmup_blk_corruption_integration_with_self_healing_fallback(tmp_path):
    pack_dir = tmp_path / "cache"
    keys = ("stage/mesh.msh", "stage/tex.dds", "stage/anim.ani")
    sources = {}
    originals = {}
    for i, key in enumerate(keys):
        raw = _make_asset_payload(500 + i, 8192 + i * 31)
        path = tmp_path / f"asset_{i}.bin"
        path.write_bytes(raw)
        sources[key] = path
        originals[key] = raw

    stage_pack(sources, {"stage/mesh.msh": {"stage/tex.dds"}}, pack_dir, "lz4")

    with ResourceCache(pack_dir) as cache:
        _, target_record = cache.index.locate("stage/mesh.msh")

    blk_path = pack_dir / "warmup.blk"
    blk_bytes = bytearray(blk_path.read_bytes())
    blk_bytes[target_record.offset + target_record.stored // 2] ^= 0x04
    blk_path.write_bytes(blk_bytes)

    quarantine = BadBlockQuarantine()
    with ResourceCache(pack_dir) as cache:
        for key in keys:
            _, rec = cache.index.locate(key)
            raw_slice = cache.data[rec.offset:rec.offset + rec.stored]
            res = read_block_with_fallback(
                key,
                raw_slice,
                rec.decoded,
                codec=rec.codec,
                expected_crc=rec.checksum,
                quarantine=quarantine,
                fallback_reader=originals.__getitem__,
            )
            assert res.status is BlockErrorCode.OK
            assert sha256(res.data).digest() == sha256(originals[key]).digest()
            expected_fallback = key == "stage/mesh.msh"
            assert res.recovered_via_fallback is expected_fallback
            assert quarantine.is_quarantined(key) is expected_fallback


def test_quarantine_thread_safety_under_concurrent_reads():
    quarantine = BadBlockQuarantine()
    originals = {f"thread/asset_{i}.bin": _make_asset_payload(900 + i, 1024) for i in range(16)}
    corrupted = {}
    for idx, (key, raw) in enumerate(originals.items()):
        if idx % 2 == 0:
            buf = bytearray(raw)
            buf[idx] ^= 0x80
            corrupted[key] = bytes(buf)
        else:
            corrupted[key] = raw

    def worker(iteration):
        key = f"thread/asset_{iteration % 16}.bin"
        expected = originals[key]
        res = read_block_with_fallback(
            key,
            corrupted[key],
            len(expected),
            codec=CODEC_STORED,
            expected_crc=crc32c(expected),
            quarantine=quarantine,
            fallback_reader=originals.__getitem__,
        )
        assert res.data == expected
        return key, res.recovered_via_fallback

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(160)))

    assert len(results) == 160
    assert len(quarantine) == 8
    snapshot = quarantine.snapshot()
    for idx in range(0, 16, 2):
        assert f"thread/asset_{idx}.bin" in snapshot
    quarantine.clear("thread/asset_0.bin")
    assert not quarantine.is_quarantined("thread/asset_0.bin")
    quarantine.clear()
    assert len(quarantine) == 0


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux system liblz4")
def test_read_block_with_fallback_recovers_from_non_contiguous_memoryview():
    original = _make_asset_payload(15789, 4096)
    expected_crc = crc32c(original)
    compressed = compress(original)
    cases = (
        ("assets/noncontig/lz4.bin", CODEC_LZ4, compressed),
        ("assets/noncontig/stored.bin", CODEC_STORED, original),
    )

    for block_id, codec, payload in cases:
        quarantine = BadBlockQuarantine()
        padded = bytearray(len(payload) * 2)
        padded[::2] = payload
        fallback_calls = []

        def fallback(key):
            fallback_calls.append(key)
            return original

        with memoryview(padded) as base, base[::2] as strided:
            res = read_block_with_fallback(
                block_id,
                strided,
                len(original),
                codec=codec,
                expected_crc=expected_crc,
                quarantine=quarantine,
                fallback_reader=fallback,
            )

        assert res.status is BlockErrorCode.OK
        assert res.source == "fallback"
        assert res.recovered_via_fallback is True
        assert res.quarantined is True
        assert res.initial_error is BlockErrorCode.INVALID_BOUNDS
        assert res.data == original
        assert quarantine.is_quarantined(block_id)
        assert fallback_calls == [block_id]
