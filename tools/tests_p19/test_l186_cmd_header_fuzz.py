# 【模块职责】提供 16 组确定性命令头边界 Fuzz，覆盖脚本头字节契约与二进制命令头防漂移矩阵。
# 【上游入口与下游输出】可独立以 unittest 运行，也由 cmd_header_contract.py 调用 run_all() 输出门禁结果。
# 【线程模型与不变量】固定随机种子 186 且以二进制 write_bytes 落盘临时样本，跨平台 100% 确定性复现。
# 【安全修改指南】新增变异样本须保持红灯阻断，不弱化 limits() 或 struct 字段与 CRC32 校验契约。
"""Deterministic 16-case boundary fuzz suite for .cmd script headers and binary command headers."""

from collections import defaultdict
from pathlib import Path
import random
import re
import struct
import sys
import tempfile
import unittest
import zlib

TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import readability_phase18  # noqa: E402

MAGIC = b"KCMD"
HEADER_FMT_LE = "<4sHHI"
HEADER_FMT_BE = ">4sHHI"
HEADER_SIZE = struct.calcsize(HEADER_FMT_LE)
VALID_VERSIONS = (1,)
MAX_PAYLOAD_LEN = 4096
BARE_EOL_RE = re.compile(rb"(?<!\r)\n|\r(?!\n)")
FUZZ_SEED = 186


class HeaderContractError(ValueError):
    """Raised when a binary command header violates the wire contract."""

    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code


def evaluate_cmd_bytes(name, raw, limits_fn=None):
    """Evaluate a .cmd payload with readability_phase18.limits and byte rules."""
    checker = limits_fn or readability_phase18.limits
    issues = defaultdict(list)
    suffix = Path(name).suffix.lower()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        issues["syntax"].append(1)
        return _summarize(issues)
    if suffix == ".cmd" and not raw.isascii():
        issues["platform_bytes"].append(1)
    if BARE_EOL_RE.search(raw):
        issues["platform_bytes"].append(1)
    active = {
        idx
        for idx, line in enumerate(text.splitlines())
        if line.strip() and not line.lstrip().startswith(("#", "::", "REM ", "rem "))
    }
    checker(text, active, issues, ascii_only=(suffix == ".cmd"))
    return _summarize(issues)


def _summarize(issues):
    keys = ("platform_bytes", "missing_chinese_header", "oversize_files", "syntax")
    return {key: len(issues.get(key, [])) for key in keys}


def _write_and_eval(filename, raw):
    with tempfile.TemporaryDirectory() as tmpdir:
        target = Path(tmpdir) / filename
        target.write_bytes(raw)
        loaded = target.read_bytes()
        assert loaded == raw
        return evaluate_cmd_bytes(target.name, loaded)


def _valid_cmd_lines():
    return [
        "rem Purpose: deterministic cmd header fuzz sample",
        "rem Inputs: none",
        "rem Guarantees: ascii crlf exit zero",
        "rem Maintenance: keep four rem header lines",
        "@echo off",
        "exit /b 0",
    ]


def pack_cmd_header(payload, version=1, magic=MAGIC, declared_len=None, fmt=HEADER_FMT_LE):
    """Pack a binary command frame using <4sHHI (magic, version, length, crc32)."""
    length = len(payload) if declared_len is None else declared_len
    prefix_fmt = fmt[0] + "4sHH"
    prefix = struct.pack(prefix_fmt, magic, version, length)
    crc = zlib.crc32(prefix + payload) & 0xFFFFFFFF
    return struct.pack(fmt, magic, version, length, crc) + payload


def parse_cmd_header(frame):
    """Validate and unpack a binary command frame, raising HeaderContractError on drift."""
    if len(frame) < HEADER_SIZE:
        raise HeaderContractError("truncated_header", f"len={len(frame)} < {HEADER_SIZE}")
    if len(frame) > HEADER_SIZE + MAX_PAYLOAD_LEN:
        raise HeaderContractError("oversize_packet", f"len={len(frame)} exceeds max")
    magic, version, payload_len, crc32_val = struct.unpack(HEADER_FMT_LE, frame[:HEADER_SIZE])
    if magic != MAGIC:
        raise HeaderContractError("invalid_magic", f"got={magic!r}")
    if version not in VALID_VERSIONS:
        raise HeaderContractError("invalid_version", f"version={version}")
    if payload_len > MAX_PAYLOAD_LEN:
        raise HeaderContractError("oversize_payload_len", f"declared={payload_len}")
    payload = frame[HEADER_SIZE:]
    if len(payload) != payload_len:
        raise HeaderContractError("length_mismatch", f"declared={payload_len} actual={len(payload)}")
    expected_crc = zlib.crc32(frame[:8] + payload) & 0xFFFFFFFF
    if crc32_val != expected_crc:
        raise HeaderContractError("crc_mismatch", f"got={crc32_val:#x} expected={expected_crc:#x}")
    return {"magic": magic, "version": version, "length": payload_len, "crc32": crc32_val, "payload": payload}


def _sample_payload(seed_offset=0, size=32):
    rng = random.Random(FUZZ_SEED + seed_offset)
    return rng.randbytes(size)


class TestCmdScriptHeaderFuzz(unittest.TestCase):
    """8 deterministic .cmd script header and byte contract boundary cases."""

    def test_01_pure_lf_rejected(self):
        raw = ("\n".join(_valid_cmd_lines()) + "\n").encode("ascii")
        counts = _write_and_eval("pure_lf.cmd", raw)
        self.assertGreaterEqual(counts["platform_bytes"], 1)
        self.assertEqual(counts["missing_chinese_header"], 0)

    def test_02_pure_cr_rejected(self):
        raw = ("\r".join(_valid_cmd_lines()) + "\r").encode("ascii")
        counts = _write_and_eval("pure_cr.cmd", raw)
        self.assertGreaterEqual(counts["platform_bytes"], 1)
        self.assertEqual(counts["missing_chinese_header"], 0)

    def test_03_mixed_crlf_lf_rejected(self):
        lines = _valid_cmd_lines()
        raw = ("\r\n".join(lines[:3]) + "\r\n" + "\n".join(lines[3:]) + "\n").encode("ascii")
        counts = _write_and_eval("mixed_eol.cmd", raw)
        self.assertGreaterEqual(counts["platform_bytes"], 1)
        self.assertEqual(counts["missing_chinese_header"], 0)

    def test_04_utf8_bom_rejected(self):
        raw = b"\xef\xbb\xbf" + ("\r\n".join(_valid_cmd_lines()) + "\r\n").encode("ascii")
        counts = _write_and_eval("utf8_bom.cmd", raw)
        self.assertGreaterEqual(counts["platform_bytes"], 1)
        self.assertEqual(counts["missing_chinese_header"], 0)

    def test_05_leading_blank_lines_rejected(self):
        lines = ["", "", "", "", ""] + _valid_cmd_lines()
        raw = ("\r\n".join(lines) + "\r\n").encode("ascii")
        counts = _write_and_eval("leading_blanks.cmd", raw)
        self.assertEqual(counts["platform_bytes"], 0)
        self.assertEqual(counts["missing_chinese_header"], 1)

    def test_06_three_rem_lines_rejected(self):
        lines = _valid_cmd_lines()[:3] + ["@echo off", "exit /b 0"]
        raw = ("\r\n".join(lines) + "\r\n").encode("ascii")
        counts = _write_and_eval("three_rem.cmd", raw)
        self.assertEqual(counts["platform_bytes"], 0)
        self.assertEqual(counts["missing_chinese_header"], 1)

    def test_07_oversize_and_truncated_crlf_rejected(self):
        body = [f"echo line_{idx}" for idx in range(455)]
        full = ("\r\n".join(_valid_cmd_lines()[:4] + body) + "\r\n").encode("ascii")
        truncated = full[:-1]
        counts = _write_and_eval("oversize_truncated.cmd", truncated)
        self.assertEqual(counts["oversize_files"], 1)
        self.assertGreaterEqual(counts["platform_bytes"], 1)

    def test_08_non_ascii_utf8_and_gbk_rejected(self):
        utf8_lines = ["rem 中文头一行", "rem 中文头二行", "rem 中文头三行", "rem 中文头四行", "@echo off"]
        utf8_counts = _write_and_eval("utf8_cn.cmd", ("\r\n".join(utf8_lines) + "\r\n").encode("utf-8"))
        self.assertEqual(utf8_counts["platform_bytes"], 1)
        gbk_raw = ("\r\n".join(utf8_lines) + "\r\n").encode("gbk")
        gbk_counts = _write_and_eval("gbk_cn.cmd", gbk_raw)
        self.assertEqual(gbk_counts["syntax"], 1)


class TestBinaryCmdHeaderFuzz(unittest.TestCase):
    """8 deterministic binary command header anti-drift mutation cases."""

    def _valid_frame(self, seed_offset=0, size=32):
        payload = _sample_payload(seed_offset=seed_offset, size=size)
        frame = pack_cmd_header(payload)
        parsed = parse_cmd_header(frame)
        self.assertEqual(parsed["payload"], payload)
        return frame

    def test_09_offset_shift_one_byte_rejected(self):
        valid = self._valid_frame(seed_offset=1)
        with self.assertRaises(HeaderContractError) as prepend_ctx:
            parse_cmd_header(b"\x00" + valid)
        self.assertEqual(prepend_ctx.exception.code, "invalid_magic")
        with self.assertRaises(HeaderContractError) as slice_ctx:
            parse_cmd_header(valid[1:])
        self.assertEqual(slice_ctx.exception.code, "invalid_magic")

    def test_10_magic_bit_flip_rejected(self):
        mutated = bytearray(self._valid_frame(seed_offset=2))
        mutated[0] ^= 0x01
        with self.assertRaises(HeaderContractError) as ctx:
            parse_cmd_header(bytes(mutated))
        self.assertEqual(ctx.exception.code, "invalid_magic")

    def test_11_version_out_of_range_rejected(self):
        payload = _sample_payload(seed_offset=3)
        for bad_version in (0, 2, 0xFFFF):
            frame = pack_cmd_header(payload, version=bad_version)
            with self.assertRaises(HeaderContractError) as ctx:
                parse_cmd_header(frame)
            self.assertEqual(ctx.exception.code, "invalid_version")

    def test_12_big_endian_mismatch_rejected(self):
        payload = _sample_payload(seed_offset=4)
        be_frame = pack_cmd_header(payload, version=1, fmt=HEADER_FMT_BE)
        with self.assertRaises(HeaderContractError) as ctx:
            parse_cmd_header(be_frame)
        self.assertEqual(ctx.exception.code, "invalid_version")

    def test_13_declared_len_exceeds_payload_rejected(self):
        payload = _sample_payload(seed_offset=5, size=24)
        bad_frame = pack_cmd_header(payload, declared_len=len(payload) + 1)
        with self.assertRaises(HeaderContractError) as ctx:
            parse_cmd_header(bad_frame)
        self.assertEqual(ctx.exception.code, "length_mismatch")

    def test_14_truncated_zero_and_half_header_rejected(self):
        valid = self._valid_frame(seed_offset=6)
        for sample in (b"", valid[: HEADER_SIZE // 2]):
            with self.assertRaises(HeaderContractError) as ctx:
                parse_cmd_header(sample)
            self.assertEqual(ctx.exception.code, "truncated_header")

    def test_15_oversize_malformed_packet_rejected(self):
        oversize_payload = _sample_payload(seed_offset=7, size=MAX_PAYLOAD_LEN + 1)
        oversize_frame = pack_cmd_header(oversize_payload)
        with self.assertRaises(HeaderContractError) as ctx:
            parse_cmd_header(oversize_frame)
        self.assertEqual(ctx.exception.code, "oversize_packet")

    def test_16_crc32_flip_one_bit_rejected(self):
        mutated = bytearray(self._valid_frame(seed_offset=8))
        mutated[8] ^= 0x01
        with self.assertRaises(HeaderContractError) as ctx:
            parse_cmd_header(bytes(mutated))
        self.assertEqual(ctx.exception.code, "crc_mismatch")


def run_all():
    """Run all 16 fuzz cases and raise AssertionError if any case fails."""
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestCmdScriptHeaderFuzz))
    suite.addTests(loader.loadTestsFromTestCase(TestBinaryCmdHeaderFuzz))
    result = unittest.TestResult()
    suite.run(result)
    if result.testsRun != 16:
        raise AssertionError(f"Expected 16 fuzz tests, ran {result.testsRun}")
    if result.failures or result.errors:
        details = [trace for _, trace in result.failures + result.errors]
        raise AssertionError("Command header fuzz suite failed:\n" + "\n".join(details))
    return result.testsRun


if __name__ == "__main__":
    unittest.main()
