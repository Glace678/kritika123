#!/usr/bin/env python3
# 【模块职责】实现纯标准库离线与双仓 Java 交叉双模式 S-box 逐比特放行门禁。
# 【上游入口与下游输出】命令行接收模式与服务端仓库路径，输出 JSON 放行报告与退出码。
# 【线程模型与不变量】单进程纯内存与临时目录只读核验，不改动客户端与服务端任何文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁修改原版 S-box 常量、默认种子或偏移 4 契约。
"""L196 S-box handshake parity release gate (offline stdlib + dual Java cross-check)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

MULT = 73
XOR = 21
SEED = 20
ROW_OFFSET = 4
DEFAULT_KEY_INIT = 0xF8F2F2F8
FRAME_OFFSET = 4
TABLE_BYTES = 65536
U32_MASK = 0xFFFFFFFF
WRAPAROUND_PERIOD = 185

EXPECTED_ENCODE_SHA256 = "d724440fa14faffdde5395a5617d267e1e66ab2921a84c7f127e03842f63a7b1"
EXPECTED_DECODE_SHA256 = "74af777941a12153899c4f11456909dac7bfec362b325ab44692004b60ef9a16"

JAVA_CRYPTO_FILES = (
    "ICryptor.java",
    "ReplayDetectedException.java",
    "ReplayWindow.java",
    "SboxCryptor.java",
    "SboxCryptorGenerator.java",
)

JAVA_PROBE_SOURCE = r"""package org.jfzr.crypto;
import java.io.*;
import java.nio.charset.StandardCharsets;
public final class L196SboxParityProbe {
  private static byte[] fromHex(String h) {
    byte[] out = new byte[h.length() / 2];
    for (int i = 0; i < out.length; i++) out[i] = (byte) Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16);
    return out;
  }
  private static String toHex(byte[] d) {
    StringBuilder sb = new StringBuilder(d.length * 2);
    for (byte b : d) sb.append(String.format("%02x", b & 0xFF));
    return sb.toString();
  }
  private static String runFrame(SboxCryptor e, SboxCryptor d, byte[] f) {
    e.encodeInPlace(f, 4, f.length - 4);
    String c = toHex(f);
    int ec = e.counter();
    d.decodeInPlace(f, 4, f.length - 4);
    return c + "\t" + String.format("%08x", ec) + "\t" + toHex(f) + "\t" + String.format("%08x", d.counter());
  }
  public static void main(String[] args) throws Exception {
    SboxCryptorGenerator.verify();
    SboxCryptor se = null, sd = null;
    try (var r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      for (String line; (line = r.readLine()) != null; ) {
        String[] p = line.split("\t", -1);
        if ("VEC".equals(p[0])) {
          int s = (int) Long.parseLong(p[1], 16);
          System.out.println(runFrame(SboxCryptor.forServerDownlink(s), SboxCryptor.forClientUplink(s), fromHex(p[2])));
        } else if ("ROTATE".equals(p[0])) {
          int s = (int) Long.parseLong(p[1], 16);
          se = SboxCryptor.forServerDownlink(s);
          sd = SboxCryptor.forClientUplink(s);
          System.out.println("OK");
        } else if ("SEQ".equals(p[0])) {
          System.out.println(runFrame(se, sd, fromHex(p[1])));
        }
      }
    }
  }
}
"""


def generate_sbox_tables() -> tuple[bytes, bytes]:
    """Generate 65536-byte encode and decode S-box tables matching SboxCryptorGenerator.java."""
    enc = bytearray(TABLE_BYTES)
    dec = bytearray(TABLE_BYTES)
    for index in range(256):
        number = ((index * MULT) & 0xFF) ^ XOR
        current_number = ((number * MULT) & 0xFF) ^ XOR
        base = number * 256
        for current_index in range(256):
            local_number = ((current_index * MULT) & 0xFF) ^ XOR
            number2 = ((local_number + current_number) ^ SEED) & 0xFF
            enc[base + current_index] = number2
            dec[base + number2] = current_index
    return bytes(enc), bytes(dec)


def _is_bijection(table: bytes) -> bool:
    if len(table) != TABLE_BYTES or not any(table):
        return False
    for row in range(256):
        base = row * 256
        if len(set(table[base : base + 256])) != 256:
            return False
    return True


def _is_mutual_inverse(enc: bytes, dec: bytes) -> bool:
    for row in range(256):
        base = row * 256
        for col in range(256):
            if dec[base + enc[base + col]] != col or enc[base + dec[base + col]] != col:
                return False
    return True


def verify_tables(enc: bytes, dec: bytes) -> dict:
    """Verify table dimensions, bijection, mutual inverse, and pinned SHA-256 digests."""
    enc_sha = hashlib.sha256(enc).hexdigest()
    dec_sha = hashlib.sha256(dec).hexdigest()
    bijection_ok = _is_bijection(enc) and _is_bijection(dec)
    inverse_ok = _is_mutual_inverse(enc, dec)
    sha_ok = enc_sha == EXPECTED_ENCODE_SHA256 and dec_sha == EXPECTED_DECODE_SHA256
    return {
        "encode_sha256": enc_sha,
        "decode_sha256": dec_sha,
        "table_bijection_ok": bijection_ok,
        "table_inverse_ok": inverse_ok,
        "table_sha256_ok": sha_ok,
    }


def row_of(counter: int) -> int:
    """Compute S-box row index using 32-bit unsigned shifts matching SboxCryptor.rowOf."""
    u = counter & U32_MASK
    b1 = (u >> 8) & 0xFF
    b2 = (u >> 16) & 0xFF
    b3 = (u >> 24) & 0xFF
    acc = (u + ROW_OFFSET) + ((MULT * b1) ^ XOR) + ((MULT * b2) ^ XOR) + ((MULT * b3) ^ XOR)
    return acc & 0xFF


class SboxStream:
    """Pure Python S-box stream cipher mirroring SboxCryptor.java state machine."""

    def __init__(self, table: bytes, key_init: int) -> None:
        self._table = table
        self.key_init = key_init & U32_MASK
        self.counter = self.key_init
        self.frame_count = 0

    def transform_slice(self, data: bytearray, offset: int, length: int) -> None:
        k = self.counter
        i = offset
        end = offset + length
        table = self._table
        while i < end:
            span = min(end - i, 256 - (k & 0xFF))
            row = row_of(k)
            for _ in range(span):
                data[i] = table[((row & 0xFF) << 8) | data[i]]
                i += 1
                k = (k + 1) & U32_MASK
                row = (row + 1) & 0xFF
        self.counter = k
        self.frame_count += 1

    def transform_frame(self, frame: bytes) -> bytes:
        if len(frame) < FRAME_OFFSET:
            raise ValueError(f"Frame shorter than header offset {FRAME_OFFSET}: {len(frame)}")
        buf = bytearray(frame)
        self.transform_slice(buf, FRAME_OFFSET, len(buf) - FRAME_OFFSET)
        return bytes(buf)


def count_bit_mismatches(left: bytes, right: bytes) -> int:
    """Return total differing bits between two byte strings."""
    shared = min(len(left), len(right))
    diffs = abs(len(left) - len(right)) * 8
    for idx in range(shared):
        diffs += (left[idx] ^ right[idx]).bit_count()
    return diffs


def _make_frame(index: int, payload_len: int) -> bytes:
    total_len = FRAME_OFFSET + payload_len
    header = bytes(
        (
            total_len & 0xFF,
            (total_len >> 8) & 0xFF,
            (index * 37 + 11) & 0xFF,
            (index * 53 + 7) & 0xFF,
        )
    )
    payload = bytes(((index * 31 + pos * 17 + (pos >> 3)) & 0xFF) for pos in range(payload_len))
    return header + payload


BOUNDARY_SEEDS = (
    DEFAULT_KEY_INIT, 0xFFFFFFFE, 0xFFFFFFFF, 0x80000000,
    0x7FFFFFFF, 0x00000000, 0x000000FF, 0x0000FFFF,
    0x00FFFFFF, 0xFFFFFF00, 0x800000FF, 0x7FFFFF00,
    0x01020304, 0xFEDCBA98, 0xDEADBEEF, 0x13579BDF,
)
BOUNDARY_LENGTHS = (
    0, 1, 2, 3, 5, 7, 15, 16, 17, 63, 64, 65, 185, 186, 187,
    255, 256, 257, 511, 513, 1023, 1500, 1501, 2048, 3071, 4095,
)


def _vector_seed(idx: int) -> int:
    if idx < len(BOUNDARY_SEEDS) * 4:
        return BOUNDARY_SEEDS[idx % len(BOUNDARY_SEEDS)]
    return (DEFAULT_KEY_INIT + idx * 0x01010101 + (idx << 19)) & U32_MASK


def _vector_payload_len(idx: int) -> int:
    if idx < len(BOUNDARY_LENGTHS):
        return BOUNDARY_LENGTHS[idx]
    if idx < 96:
        return 1500 + ((idx * 137) % 2596)
    return (idx * 29 + 1) % 520


def build_golden_vectors() -> list[dict]:
    """Build 256 deterministic golden vectors covering boundary lengths and u32 seeds."""
    return [
        {"id": idx, "seed": _vector_seed(idx), "frame": _make_frame(idx, _vector_payload_len(idx))}
        for idx in range(256)
    ]


def _evolution_payload_len(idx: int) -> int:
    if idx == 0:
        return 192
    if idx == 25:
        return 17
    if idx % 10 == 0:
        return 1505
    return (idx * 23) % 300


def build_evolution_frames() -> list[dict]:
    """Build 100 continuous stream frames with key rotations and 185-byte wraparound coverage."""
    rotations = {0: DEFAULT_KEY_INIT, 25: 0xFFFFFFFC, 50: 0x800000F0, 75: 0x7FFFFF80}
    return [
        {
            "id": idx,
            "rotate_seed": rotations.get(idx),
            "frame": _make_frame(1000 + idx, _evolution_payload_len(idx)),
        }
        for idx in range(100)
    ]


def verify_wraparound_185(enc: bytes, dec: bytes) -> bool:
    """Verify the 185-byte periodic row wraparound at DEFAULT_KEY_INIT."""
    r0 = row_of(DEFAULT_KEY_INIT)
    r185 = row_of((DEFAULT_KEY_INIT + WRAPAROUND_PERIOD) & U32_MASK)
    if r0 != r185:
        return False
    probe = bytearray(FRAME_OFFSET + 193)
    probe[0:FRAME_OFFSET] = b"\xc5\x00\xaa\x55"
    for pos in range(FRAME_OFFSET, len(probe)):
        probe[pos] = 0x5A
    enc_stream = SboxStream(enc, DEFAULT_KEY_INIT)
    dec_stream = SboxStream(dec, DEFAULT_KEY_INIT)
    cipher = enc_stream.transform_frame(bytes(probe))
    plain = dec_stream.transform_frame(cipher)
    period_match = all(cipher[FRAME_OFFSET + j] == cipher[FRAME_OFFSET + 185 + j] for j in range(8))
    return period_match and plain == bytes(probe) and cipher[0:FRAME_OFFSET] == probe[0:FRAME_OFFSET]


def run_python_checks(enc: bytes, dec: bytes) -> tuple[dict, list[dict], list[dict]]:
    """Run offline Python checks on 256 golden vectors and 100 evolution frames."""
    vectors = build_golden_vectors()
    evo_frames = build_evolution_frames()
    vec_results: list[dict] = []
    vec_matched = 0
    bit_mismatches = 0
    for vec in vectors:
        enc_s = SboxStream(enc, vec["seed"])
        dec_s = SboxStream(dec, vec["seed"])
        cipher = enc_s.transform_frame(vec["frame"])
        plain = dec_s.transform_frame(cipher)
        header_ok = cipher[:FRAME_OFFSET] == vec["frame"][:FRAME_OFFSET]
        bits = count_bit_mismatches(plain, vec["frame"])
        counter_ok = enc_s.counter == dec_s.counter
        if header_ok and bits == 0 and counter_ok:
            vec_matched += 1
        bit_mismatches += bits
        vec_results.append({"cipher": cipher, "plain": plain, "counter": enc_s.counter})
    evo_results, seq_matched, seq_bits = _run_python_evolution(enc, dec, evo_frames)
    metrics = {
        "sbox_vectors_matched": vec_matched,
        "sbox_bit_mismatches": bit_mismatches + seq_bits,
        "seq_100_frames_matched": seq_matched,
        "wraparound_185_verified": verify_wraparound_185(enc, dec),
    }
    return metrics, vec_results, evo_results


def _run_python_evolution(enc: bytes, dec: bytes, evo_frames: list[dict]) -> tuple[list[dict], int, int]:
    enc_s = SboxStream(enc, DEFAULT_KEY_INIT)
    dec_s = SboxStream(dec, DEFAULT_KEY_INIT)
    results: list[dict] = []
    matched = 0
    bit_mismatches = 0
    for item in evo_frames:
        if item["rotate_seed"] is not None:
            enc_s = SboxStream(enc, item["rotate_seed"])
            dec_s = SboxStream(dec, item["rotate_seed"])
        cipher = enc_s.transform_frame(item["frame"])
        plain = dec_s.transform_frame(cipher)
        header_ok = cipher[:FRAME_OFFSET] == item["frame"][:FRAME_OFFSET]
        bits = count_bit_mismatches(plain, item["frame"])
        if header_ok and bits == 0 and enc_s.counter == dec_s.counter:
            matched += 1
        bit_mismatches += bits
        results.append({"cipher": cipher, "plain": plain, "counter": enc_s.counter})
    return results, matched, bit_mismatches


def _check_server_tables(server_repo: Path, enc: bytes, dec: bytes) -> tuple[int, list[str]]:
    res_dir = server_repo / "server-source" / "src" / "main" / "resources"
    enc_path = res_dir / "sbox_encode.bin"
    dec_path = res_dir / "sbox_decode.bin"
    missing = [str(p) for p in (enc_path, dec_path) if not p.is_file()]
    if missing:
        return -1, [f"Missing server S-box table resource(s): {', '.join(missing)}"]
    srv_enc = enc_path.read_bytes()
    srv_dec = dec_path.read_bytes()
    diffs = _count_byte_diffs(enc, srv_enc) + _count_byte_diffs(dec, srv_dec)
    notes = [] if diffs == 0 else [f"Server S-box table byte diffs detected: {diffs}"]
    return diffs, notes


def _count_byte_diffs(left: bytes, right: bytes) -> int:
    shared = min(len(left), len(right))
    diffs = abs(len(left) - len(right))
    for idx in range(shared):
        if left[idx] != right[idx]:
            diffs += 1
    return diffs


def _prepare_java_sources(server_repo: Path, work_dir: Path) -> tuple[list[Path], list[str]]:
    crypto_dir = server_repo / "server-source" / "src" / "main" / "java" / "org" / "jfzr" / "crypto"
    sources: list[Path] = []
    missing: list[str] = []
    for filename in JAVA_CRYPTO_FILES:
        candidate = crypto_dir / filename
        if not candidate.is_file():
            missing.append(str(candidate))
        else:
            sources.append(candidate)
    if missing:
        return [], [f"Missing server Java crypto source(s): {', '.join(missing)}"]
    probe_dir = work_dir / "org" / "jfzr" / "crypto"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_file = probe_dir / "L196SboxParityProbe.java"
    probe_file.write_text(JAVA_PROBE_SOURCE, encoding="utf-8")
    sources.append(probe_file)
    return sources, []


def _build_java_stdin(vectors: list[dict], evo_frames: list[dict]) -> str:
    lines: list[str] = []
    for vec in vectors:
        lines.append(f"VEC\t{vec['seed']:08x}\t{vec['frame'].hex()}")
    for item in evo_frames:
        if item["rotate_seed"] is not None:
            lines.append(f"ROTATE\t{item['rotate_seed']:08x}")
        lines.append(f"SEQ\t{item['frame'].hex()}")
    return "\n".join(lines) + "\n"


def _compare_java_lines(
    java_lines: list[str],
    vec_results: list[dict],
    evo_frames: list[dict],
    evo_results: list[dict],
) -> tuple[int, int, int, list[str]]:
    idx = 0
    vec_matched = 0
    seq_matched = 0
    bit_diffs = 0
    notes: list[str] = []
    for pos, expected in enumerate(vec_results):
        ok, bits = _compare_single_line(java_lines[idx], expected)
        idx += 1
        bit_diffs += bits
        if ok:
            vec_matched += 1
        elif len(notes) < 5:
            notes.append(f"Vector {pos} Java cross-check mismatch (bit_diffs={bits})")
    for pos, item in enumerate(evo_frames):
        if item["rotate_seed"] is not None:
            idx += 1
        ok, bits = _compare_single_line(java_lines[idx], evo_results[pos])
        idx += 1
        bit_diffs += bits
        if ok:
            seq_matched += 1
        elif len(notes) < 5:
            notes.append(f"Evolution frame {pos} Java cross-check mismatch (bit_diffs={bits})")
    return vec_matched, seq_matched, bit_diffs, notes


def _compare_single_line(line: str, expected: dict) -> tuple[bool, int]:
    parts = line.split("\t")
    if len(parts) != 4:
        return False, 8
    java_cipher = bytes.fromhex(parts[0])
    java_enc_counter = int(parts[1], 16)
    java_plain = bytes.fromhex(parts[2])
    java_dec_counter = int(parts[3], 16)
    bits = count_bit_mismatches(java_cipher, expected["cipher"])
    bits += count_bit_mismatches(java_plain, expected["plain"])
    counters_ok = java_enc_counter == expected["counter"] and java_dec_counter == expected["counter"]
    return (bits == 0 and counters_ok), bits


def _compile_and_run_java(
    javac: str, java: str, server_repo: Path, stdin_text: str
) -> tuple[list[str], list[str]]:
    with TemporaryDirectory(prefix="l196_sbox_java_") as tmp:
        tmp_path = Path(tmp)
        sources, errs = _prepare_java_sources(server_repo, tmp_path)
        if errs:
            return [], errs
        classes_dir = tmp_path / "classes"
        classes_dir.mkdir(parents=True, exist_ok=True)
        comp = subprocess.run(
            [javac, "-encoding", "UTF-8", "-d", str(classes_dir), *[str(s) for s in sources]],
            capture_output=True, text=True, check=False,
        )
        if comp.returncode != 0:
            return [], [f"javac failed: {comp.stderr.strip()}"]
        res_dir = server_repo / "server-source" / "src" / "main" / "resources"
        proc = subprocess.run(
            [java, "-cp", f"{classes_dir}{os.pathsep}{res_dir}", "org.jfzr.crypto.L196SboxParityProbe"],
            input=stdin_text, capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            return [], [f"java probe failed: {proc.stderr.strip()}"]
        return [ln for ln in proc.stdout.splitlines() if ln.strip()], []


def run_java_cross_check(
    server_repo: Path, vec_results: list[dict], evo_results: list[dict]
) -> dict:
    """Compile and execute the 5 server Java crypto classes in a temp dir for cross-checking."""
    javac = shutil.which("javac")
    java = shutil.which("java")
    if not javac or not java:
        return {"ok": False, "diagnostics": ["Missing JDK tools: javac and java are required for dual mode"]}
    vectors = build_golden_vectors()
    evo_frames = build_evolution_frames()
    java_lines, errs = _compile_and_run_java(javac, java, server_repo, _build_java_stdin(vectors, evo_frames))
    if errs:
        return {"ok": False, "diagnostics": errs}
    rot_count = sum(1 for item in evo_frames if item["rotate_seed"] is not None)
    expected_lines = len(vectors) + len(evo_frames) + rot_count
    if len(java_lines) != expected_lines:
        msg = f"Unexpected Java probe output line count: {len(java_lines)} != {expected_lines}"
        return {"ok": False, "diagnostics": [msg]}
    vec_ok, seq_ok, bit_diffs, notes = _compare_java_lines(java_lines, vec_results, evo_frames, evo_results)
    ok = vec_ok == 256 and seq_ok == 100 and bit_diffs == 0 and not notes
    return {
        "ok": ok,
        "sbox_vectors_matched": vec_ok,
        "seq_100_frames_matched": seq_ok,
        "java_bit_mismatches": bit_diffs,
        "diagnostics": notes,
    }


def run_gate(mode: str, server_repo: Path | None) -> dict:
    """Execute offline or dual S-box handshake parity gate and return JSON-serializable report."""
    started = time.perf_counter()
    enc, dec = generate_sbox_tables()
    table_info = verify_tables(enc, dec)
    py_metrics, vec_results, evo_results = run_python_checks(enc, dec)
    diagnostics: list[str] = []
    if not table_info["table_bijection_ok"]:
        diagnostics.append("S-box table bijection check failed")
    if not table_info["table_inverse_ok"]:
        diagnostics.append("S-box table mutual inverse check failed")
    if not table_info["table_sha256_ok"]:
        diagnostics.append("S-box table SHA-256 digest mismatch")
    if not py_metrics["wraparound_185_verified"]:
        diagnostics.append("185-byte periodic wraparound verification failed")
    report = {
        "mode": mode,
        "passed": False,
        **table_info,
        **py_metrics,
        "sbox_table_byte_diffs": None,
        "java_cross_check_passed": None,
        "diagnostics": diagnostics,
    }
    if mode == "dual":
        _apply_dual_checks(report, server_repo, enc, dec, vec_results, evo_results)
    report["passed"] = _evaluate_pass(report, mode)
    report["elapsed_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
    return report


def _apply_dual_checks(
    report: dict,
    server_repo: Path | None,
    enc: bytes,
    dec: bytes,
    vec_results: list[dict],
    evo_results: list[dict],
) -> None:
    if server_repo is None or not server_repo.is_dir():
        report["java_cross_check_passed"] = False
        report["diagnostics"].append(f"Invalid --server-repo path: {server_repo}")
        return
    byte_diffs, tbl_notes = _check_server_tables(server_repo, enc, dec)
    report["sbox_table_byte_diffs"] = byte_diffs
    report["diagnostics"].extend(tbl_notes)
    java_res = run_java_cross_check(server_repo, vec_results, evo_results)
    report["java_cross_check_passed"] = java_res["ok"]
    report["diagnostics"].extend(java_res["diagnostics"])
    if "sbox_vectors_matched" in java_res:
        report["sbox_vectors_matched"] = min(
            report["sbox_vectors_matched"], java_res["sbox_vectors_matched"]
        )
        report["seq_100_frames_matched"] = min(
            report["seq_100_frames_matched"], java_res["seq_100_frames_matched"]
        )
        report["sbox_bit_mismatches"] += java_res["java_bit_mismatches"]


def _evaluate_pass(report: dict, mode: str) -> bool:
    base_ok = (
        report["table_bijection_ok"]
        and report["table_inverse_ok"]
        and report["table_sha256_ok"]
        and report["wraparound_185_verified"]
        and report["sbox_vectors_matched"] == 256
        and report["sbox_bit_mismatches"] == 0
        and report["seq_100_frames_matched"] == 100
        and not report["diagnostics"]
    )
    if mode == "dual":
        return base_ok and report["sbox_table_byte_diffs"] == 0 and report["java_cross_check_passed"]
    return base_ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "dual"), default="offline")
    parser.add_argument("--server-repo", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run_gate(args.mode, args.server_repo)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
