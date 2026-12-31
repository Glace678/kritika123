#!/usr/bin/env python3
# 【模块职责】验证 L196 S-box 离线与双仓 Java 交叉门禁的 256 向量、百帧演化与边界契约。
# 【上游入口与下游输出】由 pytest 独立执行，导入同目录门禁模块并校验退出码与 JSON 报告。
# 【线程模型与不变量】所有测试在内存或临时目录内运行，绝不修改客户端或服务端仓库文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持零冲突命名，严禁放宽比特零差或溢出反例断言。
"""Pytest suite for L196 S-box protocol handshake parity gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import protocol_handshake_parity_gate as gate  # noqa: E402


def _buggy_signed_trunc_row_of(signed_i32: int) -> int:
    """Reference buggy implementation using signed division toward zero instead of >>>."""
    b1 = int(signed_i32 / 256) & 0xFF
    b2 = int(signed_i32 / 65536) & 0xFF
    b3 = int(signed_i32 / 16777216) & 0xFF
    acc = (signed_i32 + 4) + ((73 * b1) ^ 21) + ((73 * b2) ^ 21) + ((73 * b3) ^ 21)
    return acc & 0xFF


def test_sbox_tables_sha256_bijection_and_inverse() -> None:
    enc, dec = gate.generate_sbox_tables()
    assert len(enc) == gate.TABLE_BYTES
    assert len(dec) == gate.TABLE_BYTES
    info = gate.verify_tables(enc, dec)
    assert info["table_bijection_ok"] is True
    assert info["table_inverse_ok"] is True
    assert info["table_sha256_ok"] is True
    assert info["encode_sha256"] == gate.EXPECTED_ENCODE_SHA256
    assert info["decode_sha256"] == gate.EXPECTED_DECODE_SHA256

    tampered = bytearray(enc)
    tampered[0] ^= 0x01
    bad_info = gate.verify_tables(bytes(tampered), dec)
    assert bad_info["table_bijection_ok"] is False
    assert bad_info["table_inverse_ok"] is False
    assert bad_info["table_sha256_ok"] is False


def test_golden_vectors_256_matrix_and_roundtrip() -> None:
    vectors = gate.build_golden_vectors()
    assert len(vectors) == 256
    payload_lens = {len(v["frame"]) - gate.FRAME_OFFSET for v in vectors}
    seeds = {v["seed"] for v in vectors}
    assert 0 in payload_lens
    assert 1 in payload_lens
    assert any(length % 2 == 1 and length > 1 for length in payload_lens)
    assert any(1500 <= length <= 4095 for length in payload_lens)
    for required_seed in (0xFFFFFFFE, 0xFFFFFFFF, 0x80000000, gate.DEFAULT_KEY_INIT):
        assert required_seed in seeds

    enc, dec = gate.generate_sbox_tables()
    metrics, vec_results, _ = gate.run_python_checks(enc, dec)
    assert metrics["sbox_vectors_matched"] == 256
    assert metrics["sbox_bit_mismatches"] == 0
    assert len(vec_results) == 256
    for vec, res in zip(vectors, vec_results):
        assert res["cipher"][: gate.FRAME_OFFSET] == vec["frame"][: gate.FRAME_OFFSET]
        assert res["plain"] == vec["frame"]


def test_100_frame_evolution_key_rotation_and_185_wraparound() -> None:
    evo_frames = gate.build_evolution_frames()
    assert len(evo_frames) == 100
    rotations = [item["rotate_seed"] for item in evo_frames if item["rotate_seed"] is not None]
    assert len(rotations) >= 4
    enc, dec = gate.generate_sbox_tables()
    metrics, _, evo_results = gate.run_python_checks(enc, dec)
    assert metrics["seq_100_frames_matched"] == 100
    assert metrics["wraparound_185_verified"] is True
    assert len(evo_results) == 100
    assert gate.row_of(gate.DEFAULT_KEY_INIT) == gate.row_of(gate.DEFAULT_KEY_INIT + 185)


def test_signed_vs_unsigned_overflow_counterexample() -> None:
    # Negative 32-bit signed representations diverge from unsigned >>> under truncating division.
    assert gate.row_of(gate.DEFAULT_KEY_INIT) != _buggy_signed_trunc_row_of(
        gate.DEFAULT_KEY_INIT - (1 << 32)
    )
    assert gate.row_of(0xFFFFFFFF) != _buggy_signed_trunc_row_of(-1)

    # Verify counter wraps cleanly across 0xFFFFFFFE -> 0xFFFFFFFF -> 0x00000000 -> 0x00000001.
    enc, dec = gate.generate_sbox_tables()
    enc_s = gate.SboxStream(enc, 0xFFFFFFFE)
    dec_s = gate.SboxStream(dec, 0xFFFFFFFE)
    frame = b"\x08\x00\x11\x22\xde\xad\xbe\xef"
    cipher = enc_s.transform_frame(frame)
    plain = dec_s.transform_frame(cipher)
    assert enc_s.counter == 0x00000002
    assert enc_s.counter != 0xFFFFFFFE + 4
    assert dec_s.counter == 0x00000002
    assert cipher[:4] == frame[:4]
    assert plain == frame
    assert gate.count_bit_mismatches(plain, bytes([plain[0] ^ 1]) + plain[1:]) == 1


def test_cli_offline_mode_and_json_report(tmp_path: Path) -> None:
    out_file = tmp_path / "offline_report.json"
    code = gate.main(["--mode", "offline", "--json-out", str(out_file)])
    assert code == 0
    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["mode"] == "offline"
    assert report["sbox_vectors_matched"] == 256
    assert report["sbox_bit_mismatches"] == 0
    assert report["seq_100_frames_matched"] == 100
    assert report["wraparound_185_verified"] is True


def test_cli_dual_mode_fail_closed_on_invalid_repo(tmp_path: Path) -> None:
    out_file = tmp_path / "bad_repo.json"
    bad_path = tmp_path / "nonexistent_kritika_zero"
    code = gate.main(["--mode", "dual", "--server-repo", str(bad_path), "--json-out", str(out_file)])
    assert code == 1
    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert report["java_cross_check_passed"] is False
    assert any("Invalid --server-repo" in msg for msg in report["diagnostics"])


def test_cli_dual_mode_fail_closed_on_missing_jdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gate.shutil, "which", lambda _cmd: None)
    fake_repo = tmp_path / "fake_server"
    res_dir = fake_repo / "server-source" / "src" / "main" / "resources"
    res_dir.mkdir(parents=True)
    enc, dec = gate.generate_sbox_tables()
    (res_dir / "sbox_encode.bin").write_bytes(enc)
    (res_dir / "sbox_decode.bin").write_bytes(dec)
    out_file = tmp_path / "missing_jdk.json"
    code = gate.main(["--mode", "dual", "--server-repo", str(fake_repo), "--json-out", str(out_file)])
    assert code == 1
    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert report["sbox_table_byte_diffs"] == 0
    assert report["java_cross_check_passed"] is False
    assert any("Missing JDK" in msg for msg in report["diagnostics"])


def test_cli_dual_mode_against_sibling_kritika_zero(tmp_path: Path) -> None:
    sibling_repo = GATE_DIR.parents[2] / "kritika_zero"
    if not sibling_repo.is_dir():
        pytest.skip("Sibling kritika_zero repository not present in standalone client CI")
    out_file = tmp_path / "dual_report.json"
    code = gate.main(
        ["--mode", "dual", "--server-repo", str(sibling_repo), "--json-out", str(out_file)]
    )
    assert code == 0
    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["sbox_table_byte_diffs"] == 0
    assert report["java_cross_check_passed"] is True
    assert report["sbox_vectors_matched"] == 256
    assert report["sbox_bit_mismatches"] == 0
    assert report["seq_100_frames_matched"] == 100
