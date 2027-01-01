# 【模块职责】提供 L157 CHD 索引 C++(ASan/UBSan) 与 Python 双端 Fuzz 门禁、跨端哈希逐比特一致性与 C++ 校验缺口基线。
# 【上游入口与下游输出】直接编译调用 fast_streaming/chd_index.hpp、chd_map.hpp、chd_crc.cpp 及 Python Index/chd_hash；全部产物落在临时目录。
# 【线程模型与不变量】严格只读源码仓，不修改任何现有文件；非 Linux 或缺少 g++/Python 头文件时显式跳过 C++ 子项，不伪造通过。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 pytest tests/test_l157_chd_fuzz_ironwall.py -v；校验 C++/Python 双端 0 崩溃、0 误放行与 64 位记录边界。

import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FAST_STREAMING = REPO_ROOT / "kritika_client_toolkit" / "fast_streaming"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from kritika_client_toolkit.fast_streaming import chd_hash
from kritika_client_toolkit.fast_streaming.chd_layout import BLOCK, ESCAPE, parts
from kritika_client_toolkit.fast_streaming.chd_perfect_hash import (
    BLOCKED,
    HEADER,
    INDEX_ONLY,
    LZ4,
    SLOT,
    STORED,
    WITH_CRC,
    Index,
    Record,
    serialize,
)

CPP_FUZZ_DRIVER = r"""
#include "chd_index.hpp"
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <random>
#include <string>
#include <vector>

using namespace zenith::stream;

static std::vector<Byte> read_file(const char* path) {
    std::ifstream in(path, std::ios::binary);
    return std::vector<Byte>((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

static void write_file(const char* path, const std::vector<Byte>& buf) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!buf.empty()) {
        out.write(reinterpret_cast<const char*>(buf.data()), static_cast<std::streamsize>(buf.size()));
    }
}

static void put_u32(std::vector<Byte>& buf, std::size_t off, U32 val) {
    if (off + 4 <= buf.size()) std::memcpy(buf.data() + off, &val, 4);
}

static void put_u64(std::vector<Byte>& buf, std::size_t off, U64 val) {
    if (off + 8 <= buf.size()) std::memcpy(buf.data() + off, &val, 8);
}

static void mutate_case(std::vector<Byte>& buf, std::mt19937_64& rng, U32 iter) {
    static constexpr U32 kBounds[] = {
        0u, 1u, 2u, 63u, 64u, 255u, 65535u, 65536u, 4000000u, 4000001u, 0x7fffffffu, 0x80000000u, 0xffffffffu
    };
    const U32 mode = iter % 5u;
    if (mode == 0u) {
        std::size_t cut = (iter % 17u == 0u) ? (iter % 65u) : (rng() % (buf.size() + 1u));
        buf.resize(std::min(cut, buf.size()));
    } else if (mode == 1u) {
        put_u32(buf, 8u + 4u * (rng() % 6u), kBounds[rng() % (sizeof(kBounds) / sizeof(kBounds[0]))]);
    } else if (mode == 2u) {
        U32 flips = 1u + static_cast<U32>(rng() % 4u);
        for (U32 k = 0; k < flips && !buf.empty(); ++k) {
            buf[rng() % buf.size()] ^= static_cast<Byte>(1u << (rng() & 7u));
        }
    } else if (mode == 3u) {
        std::size_t slots = buf.size() >= 28u ? little<U32>(buf.data() + 24u) : 64u;
        std::size_t hi = std::min(slots, buf.size());
        if (hi > 64u) {
            std::size_t pos = 64u + (rng() % (hi - 64u));
            buf[pos] = (rng() & 1u) ? 255u : static_cast<Byte>(224u + (rng() % 32u));
        }
    } else {
        std::size_t slots = buf.size() >= 28u ? little<U32>(buf.data() + 24u) : 64u;
        if (slots + sizeof(Record) <= buf.size()) {
            std::size_t count = (buf.size() - slots) / sizeof(Record);
            std::size_t rec = slots + (rng() % count) * sizeof(Record);
            if ((rng() & 1u) == 0u) {
                put_u64(buf, rec + 8u, ~U64(0) - (rng() % 64u));
                put_u32(buf, rec + 16u, 128u + static_cast<U32>(rng() % 512u));
            } else {
                buf[rec + (rng() % sizeof(Record))] ^= static_cast<Byte>(1u << (rng() & 7u));
            }
        }
    }
}

static int run_fuzz(const char* base_path, const char* work_path, U32 iters, U64 seed) {
    const std::vector<Byte> base = read_file(base_path);
    std::mt19937_64 rng(seed);
    U32 accepted = 0, rejected = 0, lookup_exc = 0, tested = 0;
    const U64 probes[] = {xxh64(""), xxh64("scene/mesh0"), xxh64("missing/key"), 0ULL, ~0ULL};
    for (U32 i = 0; tested < iters; ++i) {
        std::vector<Byte> cur = base;
        mutate_case(cur, rng, i);
        if (cur == base) continue;
        ++tested;
        write_file(work_path, cur);
        try {
            Mapping map(work_path);
            Index idx(map);
            ++accepted;
            Record row{};
            for (U64 k : probes) {
                try { (void)idx.lookup(k, row); } catch (const std::exception&) { ++lookup_exc; }
            }
        } catch (const std::exception&) {
            ++rejected;
        }
    }
    std::cout << "{\"total_cases\":" << iters << ",\"accepted_ctor\":" << accepted
              << ",\"rejected_ctor\":" << rejected << ",\"lookup_exceptions\":" << lookup_exc << "}\n";
    return 0;
}

static int run_probe(int argc, char** argv) {
    bool ctor_ok = false, lookup_ok = true;
    std::string ctor_err, lookup_err;
    U32 hits = 0;
    try {
        Mapping map(argv[2]);
        Index idx(map);
        ctor_ok = true;
        Record row{};
        for (int i = 3; i < argc; ++i) {
            U64 key = std::stoull(argv[i], nullptr, 16);
            try { hits += idx.lookup(key, row) ? 1u : 0u; } catch (const std::exception& exc) {
                lookup_ok = false;
                lookup_err = exc.what();
            }
        }
    } catch (const std::exception& exc) {
        ctor_err = exc.what();
    }
    std::cout << "{\"ctor_ok\":" << (ctor_ok ? "true" : "false") << ",\"ctor_error\":\"" << ctor_err
              << "\",\"lookup_ok\":" << (lookup_ok ? "true" : "false") << ",\"lookup_error\":\"" << lookup_err
              << "\",\"lookup_hits\":" << hits << "}\n";
    return 0;
}

int main(int argc, char** argv) {
    if (argc >= 6 && std::strcmp(argv[1], "fuzz") == 0) {
        return run_fuzz(argv[2], argv[3], std::stoul(argv[4]), std::stoull(argv[5]));
    }
    if (argc >= 3 && std::strcmp(argv[1], "probe") == 0) return run_probe(argc, argv);
    return 2;
}
"""

PARITY_RUNNER = """
import importlib.util, json, random, sys
from pathlib import Path
repo, so_path = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo))
from kritika_client_toolkit.fast_streaming import chd_hash
spec = importlib.util.spec_from_file_location("_zenith_crc", so_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
rng = random.Random(1572026)
lengths = list(range(66)) + [127, 128, 129, 255, 256, 511, 1024, 4096, 8192, 16383, 16384, 16385]
while len(lengths) < 1024:
    lengths.append(rng.randint(0, 4096))
crc_bad = xxh_bad = xxh_cnt = 0
for n in lengths:
    data = rng.randbytes(n)
    if not (chd_hash.crc32c_python(data) == mod.crc32c(data) == mod.scalar(data)):
        crc_bad += 1
    if n <= 8192:
        xxh_cnt += 1
        if chd_hash.xxh64(data) != mod.path_hash(data):
            xxh_bad += 1
print(json.dumps({"backend": mod.backend, "samples": len(lengths), "xxh_checked": xxh_cnt,
                  "crc_mismatches": crc_bad, "xxh_mismatches": xxh_bad}))
"""


def _require_linux_gxx():
    if sys.platform != "linux":
        pytest.skip("C++ ASan/UBSan 门禁仅在 Linux 环境下编译运行")
    compiler = shutil.which("g++")
    if not compiler:
        pytest.skip("未检测到 g++ 编译器，优雅跳过 C++ 编译子项")
    return compiler


def _resolve_python_with_headers():
    include = sysconfig.get_paths().get("include", "")
    suffix = sysconfig.get_config_var("EXT_SUFFIX") or ""
    if suffix and (Path(include) / "Python.h").is_file():
        return sys.executable, include, suffix
    alt = shutil.which("python3")
    if not alt:
        return None
    probe = (
        "import json, sys, sysconfig; print(json.dumps("
        "{'exe': sys.executable, 'inc': sysconfig.get_paths().get('include', ''), "
        "'suf': sysconfig.get_config_var('EXT_SUFFIX') or ''}))"
    )
    out = subprocess.check_output([alt, "-c", probe], text=True)
    info = json.loads(out.strip())
    if info["suf"] and (Path(info["inc"]) / "Python.h").is_file():
        return info["exe"], info["inc"], info["suf"]
    return None


def _build_baseline_index(total_keys=192):
    keys = [f"scene/mesh{i}" for i in range(total_keys)]
    records = []
    for i in range(total_keys):
        if i == 0:
            records.append(BLOCKED)
        elif i % 3 == 0:
            payload = f"payload-{i}".encode()
            crc = chd_hash.crc32c_python(payload)
            records.append(Record(i * 64, len(payload), len(payload), i % 4, STORED, WITH_CRC, crc))
        elif i % 3 == 1:
            records.append(Record(i * 64, 32, 64, i % 4, LZ4, WITH_CRC, 0x12345678))
        else:
            records.append(Record(i * 64, 16, 32, i % 4, INDEX_ONLY, 0, 0))
    return keys, serialize(keys, records, archives=4)


def _recompute_sha256(raw):
    buf = bytearray(raw)
    digest = hashlib.sha256(buf[:32])
    digest.update(buf[HEADER.size:])
    buf[32:64] = digest.digest()
    return bytes(buf)


def _mutate_python_index(base, rng, iteration):
    buf = bytearray(base)
    mode = iteration % 5
    if mode == 0:
        cut = (iteration % 65) if (iteration % 13 == 0) else rng.randrange(0, len(buf))
        return bytes(buf[:cut])
    if mode == 1:
        bounds = (0, 1, 63, 64, 255, 65535, 65536, 4_000_001, 0x80000000, 0xFFFFFFFF)
        struct.pack_into("<I", buf, 8 + 4 * rng.randrange(0, 6), rng.choice(bounds))
        return bytes(buf)
    if mode == 2:
        for _ in range(rng.randint(1, 4)):
            pos = rng.randrange(0, len(buf))
            buf[pos] ^= 1 << rng.randrange(0, 8)
        return bytes(buf)
    slots = struct.unpack_from("<I", buf, 24)[0]
    if mode == 3:
        pos = rng.randrange(64, min(slots, len(buf)))
        buf[pos] = 255 if rng.randrange(2) else rng.randrange(224, 256)
        return bytes(buf)
    pos = rng.randrange(slots, len(buf))
    buf[pos] ^= 1 << rng.randrange(0, 8)
    return bytes(buf)


def _build_empty_bucket_missing_rare(base_bytes, keys):
    magic, total, count, over, salt, slots, archives, _ = HEADER.unpack_from(base_bytes)
    used = {parts(chd_hash.xxh64(k.encode("utf-8")), count, salt)[0] for k in keys}
    empty = [b for b in range(count) if b not in used]
    assert empty, "baseline index must contain at least one empty bucket"
    target = empty[0]
    blocks = (count + BLOCK - 1) // BLOCK
    directory = HEADER.size + count + 4 * blocks
    rare_count = struct.unpack_from("<I", base_bytes, directory)[0]
    seeds = bytearray(base_bytes[HEADER.size:HEADER.size + count])
    overflow = bytearray(base_bytes[directory + 4:directory + 4 + over])
    rare = base_bytes[directory + 4 + over:directory + 4 + over + 8 * rare_count]
    seeds[target] = ESCAPE
    overflow.insert(sum(1 for s in seeds[:target] if s >= ESCAPE), 255)
    ranks = b"".join(struct.pack("<I", sum(1 for s in seeds[:g * BLOCK] if s >= ESCAPE)) for g in range(blocks))
    body = bytearray(seeds + ranks + struct.pack("<I", rare_count) + overflow + rare)
    new_slots = (HEADER.size + len(body) + 63) & ~63
    body += bytes(new_slots - HEADER.size - len(body)) + base_bytes[slots:]
    header = HEADER.pack(magic, total, count, over + 1, salt, new_slots, archives, bytes(32))
    mutated = _recompute_sha256(header + bytes(body))
    for i in range(count * 64):
        probe_hash = chd_hash.xxh64(f"probe/empty/{i}".encode())
        if parts(probe_hash, count, salt)[0] == target:
            return mutated, probe_hash
    raise AssertionError("failed to synthesize probe key for empty bucket")


@pytest.fixture(scope="module")
def baseline_index():
    return _build_baseline_index(192)


@pytest.fixture(scope="module")
def cpp_fuzz_binary():
    compiler = _require_linux_gxx()
    with TemporaryDirectory(prefix="l157_chd_asan_") as tmp:
        src = Path(tmp) / "chd_fuzz_driver.cpp"
        binary = Path(tmp) / "chd_fuzz_driver"
        src.write_text(CPP_FUZZ_DRIVER, encoding="utf-8")
        cmd = [
            compiler, "-std=c++20", "-O1", "-g", "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer", "-I", str(FAST_STREAMING), str(src), "-o", str(binary),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        yield binary


def _run_cpp_probe(binary, idx_bytes, lookup_hashes=()):
    env = dict(os.environ, ASAN_OPTIONS="halt_on_error=1:detect_leaks=0",
               UBSAN_OPTIONS="print_stacktrace=1:halt_on_error=1")
    with TemporaryDirectory(prefix="l157_probe_") as tmp:
        idx_path = Path(tmp) / "probe.idx"
        idx_path.write_bytes(idx_bytes)
        args = [str(binary), "probe", str(idx_path)] + [f"{h:016x}" for h in lookup_hashes]
        proc = subprocess.run(args, env=env, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"C++ probe crashed: rc={proc.returncode}, stderr={proc.stderr}"
        assert "AddressSanitizer" not in proc.stderr and "UndefinedBehaviorSanitizer" not in proc.stderr
        return json.loads(proc.stdout.strip())


def test_cpp_asan_ubsan_fuzz_10000_zero_crashes(cpp_fuzz_binary, baseline_index):
    _, base_bytes = baseline_index
    env = dict(os.environ, ASAN_OPTIONS="halt_on_error=1:detect_leaks=0",
               UBSAN_OPTIONS="print_stacktrace=1:halt_on_error=1")
    with TemporaryDirectory(prefix="l157_fuzz_run_") as tmp:
        base_path, work_path = Path(tmp) / "base.idx", Path(tmp) / "work.idx"
        base_path.write_bytes(base_bytes)
        proc = subprocess.run(
            [str(cpp_fuzz_binary), "fuzz", str(base_path), str(work_path), "10000", "1572026"],
            env=env, capture_output=True, text=True, check=False,
        )
        assert proc.returncode == 0, f"ASan/UBSan crash detected: rc={proc.returncode}\n{proc.stderr}"
        assert "AddressSanitizer" not in proc.stderr and "UndefinedBehaviorSanitizer" not in proc.stderr
        summary = json.loads(proc.stdout.strip())
        assert summary["total_cases"] == 10000
        assert summary["accepted_ctor"] == 0
        assert summary["rejected_ctor"] == 10000
        assert summary["lookup_exceptions"] == 0


def _python_index_accepts(path):
    try:
        with Index(path):
            return True
    except (ValueError, OSError, struct.error):
        return False


def test_python_index_fuzz_2000_zero_false_accepts(baseline_index):
    _, base_bytes = baseline_index
    rng = random.Random(1572026)
    diff_accepted = tested_diff = iteration = 0
    with TemporaryDirectory(prefix="l157_py_fuzz_") as tmp:
        work_path = Path(tmp) / "mutated.idx"
        while tested_diff < 2000:
            mutated = _mutate_python_index(base_bytes, rng, iteration)
            iteration += 1
            if mutated == base_bytes:
                continue
            tested_diff += 1
            work_path.write_bytes(mutated)
            diff_accepted += int(_python_index_accepts(work_path))
    assert tested_diff == 2000
    assert diff_accepted == 0


def test_cpp_python_xxh64_crc32c_1000_bit_parity():
    compiler = _require_linux_gxx()
    py_info = _resolve_python_with_headers()
    if py_info is None:
        pytest.skip("缺少 CPython 开发头文件，跳过 _zenith_crc 本地编译校验")
    py_exe, include, suffix = py_info
    with TemporaryDirectory(prefix="l157_zenith_crc_") as tmp:
        so_path = Path(tmp) / ("_zenith_crc" + suffix)
        cmd = [
            compiler, "-std=c++17", "-O3", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared",
            "-I", include, str(FAST_STREAMING / "chd_crc.cpp"), "-o", str(so_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        out = subprocess.check_output([py_exe, "-c", PARITY_RUNNER, str(REPO_ROOT), str(so_path)], text=True)
    report = json.loads(out.strip())
    assert report["samples"] >= 1000 and report["xxh_checked"] >= 1000
    assert report["crc_mismatches"] == 0 and report["xxh_mismatches"] == 0


def test_cpp_gap_sha256_tamper_rejected(cpp_fuzz_binary, baseline_index):
    _, base_bytes = baseline_index
    tampered = bytearray(base_bytes)
    tampered[32] ^= 0xFF
    with TemporaryDirectory(prefix="l157_gap_sha_") as tmp:
        path = Path(tmp) / "sha_tamper.idx"
        path.write_bytes(tampered)
        with pytest.raises(ValueError, match="digest mismatch"), Index(path):
            pass
    result = _run_cpp_probe(cpp_fuzz_binary, bytes(tampered))
    assert not result["ctor_ok"], "期望 C++ Index 拒绝 SHA-256 被篡改的索引"


def test_cpp_gap_offset_stored_u64_wrap_rejected(cpp_fuzz_binary, baseline_index):
    _, base_bytes = baseline_index
    buf = bytearray(base_bytes)
    slots = struct.unpack_from("<I", buf, 24)[0]
    key, _, _, _, _, _, _, checksum = SLOT.unpack_from(buf, slots)
    SLOT.pack_into(buf, slots, key, (1 << 64) - 16, 64, 64, 0, STORED, WITH_CRC, checksum)
    result = _run_cpp_probe(cpp_fuzz_binary, _recompute_sha256(buf))
    assert not result["ctor_ok"], "期望 C++ Index 拒绝 offset+stored 64 位回绕记录"


def test_cpp_gap_empty_bucket_missing_rare_rejected(cpp_fuzz_binary, baseline_index):
    keys, base_bytes = baseline_index
    tampered, probe_hash = _build_empty_bucket_missing_rare(base_bytes, keys)
    with TemporaryDirectory(prefix="l157_gap_rare_") as tmp:
        path = Path(tmp) / "missing_rare.idx"
        path.write_bytes(tampered)
        with pytest.raises(ValueError, match="missing extended seed"), Index(path):
            pass
    result = _run_cpp_probe(cpp_fuzz_binary, tampered, lookup_hashes=(probe_hash,))
    assert not result["ctor_ok"], "期望 C++ Index 在打开阶段即拒绝空桶缺失 rare 项的索引"


def test_python_record_validate_bounds_and_codecs(baseline_index):
    bad_records = [
        Record(-1, 16, 16, 0, STORED, WITH_CRC, 0),
        Record(0, -1, 16, 0, LZ4, WITH_CRC, 0),
        Record(0, 16, -1, 0, INDEX_ONLY, 0, 0),
        Record((1 << 64) - 16, 64, 64, 0, STORED, WITH_CRC, 0),
        Record((1 << 64) - 16, 16, 16, 0, STORED, WITH_CRC, 0),
        Record(1 << 64, 0, 0, 0, STORED, WITH_CRC, 0),
        Record(0, 0, 32, 0, LZ4, WITH_CRC, 0),
        Record(0, 32, 32, 0, LZ4, WITH_CRC, 0),
        Record(0, 64, 32, 0, LZ4, WITH_CRC, 0),
    ]
    for bad in bad_records:
        with pytest.raises(ValueError):
            bad.validate(4)
        with pytest.raises(ValueError):
            serialize(["scene/mesh0"], [bad], archives=4)
    keys, base_bytes = baseline_index
    slots = struct.unpack_from("<I", base_bytes, 24)[0]
    key_hash_0, _, _, _, _, _, _, checksum = SLOT.unpack_from(base_bytes, slots)
    target_key = next(k for k in keys if chd_hash.xxh64(k.encode("utf-8")) == key_hash_0)
    for off, st, dec, codec in (((1 << 64) - 16, 64, 64, STORED), (0, 64, 32, LZ4)):
        buf = bytearray(base_bytes)
        SLOT.pack_into(buf, slots, key_hash_0, off, st, dec, 0, codec, WITH_CRC, checksum)
        tampered = _recompute_sha256(buf)
        with TemporaryDirectory(prefix="l157_py_rec_") as tmp:
            path = Path(tmp) / "bad_rec.idx"
            path.write_bytes(tampered)
            with Index(path) as idx, pytest.raises(ValueError):
                idx.locate(target_key)


def test_cpp_codec_and_rare_order_rejected(cpp_fuzz_binary, baseline_index):
    keys, base_bytes = baseline_index
    slots = struct.unpack_from("<I", base_bytes, 24)[0]
    key, _, _, _, _, _, _, checksum = SLOT.unpack_from(base_bytes, slots)
    for st, dec, codec in ((64, 32, LZ4), (32, 32, LZ4), (0, 32, LZ4), (16, 32, STORED)):
        buf = bytearray(base_bytes)
        SLOT.pack_into(buf, slots, key, 0, st, dec, 0, codec, WITH_CRC, checksum)
        result = _run_cpp_probe(cpp_fuzz_binary, _recompute_sha256(buf))
        assert not result["ctor_ok"], f"期望 C++ Index 拒绝非法编码记录 codec={codec} stored={st} decoded={dec}"
    keys_big, big_bytes = _build_baseline_index(512)
    magic, total, count, over, salt, old_slots, archives, _ = HEADER.unpack_from(big_bytes)
    used = {parts(chd_hash.xxh64(k.encode("utf-8")), count, salt)[0] for k in keys_big}
    empty = [b for b in range(count) if b not in used]
    assert len(empty) >= 2
    b0, b1 = empty[0], empty[1]
    blocks = (count + BLOCK - 1) // BLOCK
    directory = HEADER.size + count + 4 * blocks
    rare_count = struct.unpack_from("<I", big_bytes, directory)[0]
    seeds = bytearray(big_bytes[HEADER.size:HEADER.size + count])
    overflow = bytearray(big_bytes[directory + 4:directory + 4 + over])
    rare_orig = big_bytes[directory + 4 + over:directory + 4 + over + 8 * rare_count]
    for b in (b0, b1):
        seeds[b] = ESCAPE
        overflow.insert(sum(1 for s in seeds[:b] if s >= ESCAPE), 255)
    ranks = b"".join(struct.pack("<I", sum(1 for s in seeds[:g * BLOCK] if s >= ESCAPE)) for g in range(blocks))
    existing_rare = [struct.unpack_from("<II", rare_orig, i * 8) for i in range(rare_count)]
    valid_rare = sorted(existing_rare + [(b0, 8384), (b1, 9000)])
    unsorted_rare = list(valid_rare)
    unsorted_rare[-1], unsorted_rare[-2] = unsorted_rare[-2], unsorted_rare[-1]
    dup_rare = list(valid_rare)
    dup_rare[-1] = (dup_rare[-2][0], 9000)
    for label, entries, expect_ok in (("valid", valid_rare, True), ("unsorted", unsorted_rare, False), ("dup", dup_rare, False)):
        rare_bytes = b"".join(struct.pack("<II", b, s) for b, s in entries)
        body = bytearray(seeds + ranks + struct.pack("<I", len(entries)) + overflow + rare_bytes)
        new_slots = (HEADER.size + len(body) + 63) & ~63
        body += bytes(new_slots - HEADER.size - len(body)) + big_bytes[old_slots:]
        hdr = HEADER.pack(magic, total, count, over + 2, salt, new_slots, archives, bytes(32))
        res = _run_cpp_probe(cpp_fuzz_binary, _recompute_sha256(hdr + bytes(body)))
        assert res["ctor_ok"] is expect_ok, f"rare_ case={label} expected ctor_ok={expect_ok}, got {res}"
