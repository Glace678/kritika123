#!/usr/bin/env python3
# 【模块职责】验证 L196 统一协议门禁的四大支柱、离线/双仓模式与 L200 总计分板契约。
# 【上游入口与下游输出】支持 pytest 与 unittest 执行，在内存和临时目录中断言退出码与 JSON 契约。
# 【线程模型与不变量】所有用例相互独立且只读访问仓库，绝不修改客户端或服务端任何源文件。
# 【安全修改指南（供人类与轻量 AI 阅读）】严禁放宽零比特差、对抗异常码或 L200 零漂移断言。
"""Unified regression suite for L196 protocol handshake parity gate and L200 contract."""

from __future__ import annotations

import copy
import io
import json
import lzma
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import l196_adversarial_matrix as adv  # noqa: E402
import l196_golden_frames as gf  # noqa: E402
import l196_sbox_engine as sbox  # noqa: E402
import protocol_handshake_parity_gate as gate  # noqa: E402


def _buggy_signed_trunc_row_of(signed_i32: int) -> int:
    b1 = int(signed_i32 / 256) & 0xFF
    b2 = int(signed_i32 / 65536) & 0xFF
    b3 = int(signed_i32 / 16777216) & 0xFF
    acc = (signed_i32 + 4) + ((73 * b1) ^ 21) + ((73 * b2) ^ 21) + ((73 * b3) ^ 21)
    return acc & 0xFF


def _evaluate_l200_vanilla_parity_vetoes(gate_report: dict[str, object]) -> list[str]:
    """Mirror master_redblue_scorecard.py vanilla_protocol_parity veto rules for L196."""
    vetoes: list[str] = []
    if gate_report.get("gate_id") != "L196_OPCODE_S2C_PARITY":
        vetoes.append("MISSING_REQUIRED_GATE")
        return vetoes
    if gate_report.get("passed") is not True:
        vetoes.append("BLOCKING_GATE_FAILED")
    metrics = gate_report.get("metrics")
    if not isinstance(metrics, dict) or metrics.get("protocol_drift_count") != 0:
        vetoes.append("VANILLA_PROTOCOL_DRIFT")
    return vetoes


class TestL196SboxEngine(unittest.TestCase):
    """Verify Pillar 1: S-box tables, 256 vectors, 100-frame evolution, and u32 overflow."""

    def test_sbox_tables_sha256_bijection_and_tamper_detection(self) -> None:
        enc, dec = sbox.generate_sbox_tables()
        self.assertEqual(len(enc), sbox.TABLE_BYTES)
        self.assertEqual(len(dec), sbox.TABLE_BYTES)
        info = sbox.verify_tables(enc, dec)
        self.assertTrue(info["table_bijection_ok"])
        self.assertTrue(info["table_inverse_ok"])
        self.assertTrue(info["table_sha256_ok"])
        self.assertEqual(info["encode_sha256"], sbox.EXPECTED_ENCODE_SHA256)
        self.assertEqual(info["decode_sha256"], sbox.EXPECTED_DECODE_SHA256)
        tampered = bytearray(enc)
        tampered[0] ^= 0x01
        bad_info = sbox.verify_tables(bytes(tampered), dec)
        self.assertFalse(bad_info["table_bijection_ok"])
        self.assertFalse(bad_info["table_inverse_ok"])
        self.assertFalse(bad_info["table_sha256_ok"])

    def test_256_vectors_100_frames_and_u32_overflow_counterexample(self) -> None:
        vectors = sbox.build_golden_vectors()
        evo = sbox.build_evolution_frames()
        self.assertEqual(len(vectors), 256)
        self.assertEqual(len(evo), 100)
        enc, dec = sbox.generate_sbox_tables()
        metrics, vec_res, evo_res = sbox.run_python_checks(enc, dec)
        self.assertEqual(metrics["sbox_vectors_matched"], 256)
        self.assertEqual(metrics["sbox_bit_mismatches"], 0)
        self.assertEqual(metrics["seq_100_frames_matched"], 100)
        self.assertTrue(metrics["wraparound_185_verified"])
        self.assertEqual(len(vec_res), 256)
        self.assertEqual(len(evo_res), 100)
        self.assertNotEqual(
            sbox.row_of(sbox.DEFAULT_KEY_INIT),
            _buggy_signed_trunc_row_of(sbox.DEFAULT_KEY_INIT - (1 << 32)),
        )
        enc_s = sbox.SboxStream(enc, 0xFFFFFFFE)
        dec_s = sbox.SboxStream(dec, 0xFFFFFFFE)
        frame = b"\x08\x00\x11\x22\xde\xad\xbe\xef"
        cipher = enc_s.transform_frame(frame)
        plain = dec_s.transform_frame(cipher)
        self.assertEqual(enc_s.counter, 0x00000002)
        self.assertEqual(dec_s.counter, 0x00000002)
        self.assertEqual(plain, frame)


class TestL196GoldenFrames(unittest.TestCase):
    """Verify Pillars 2 & 3: handshake-to-0x1DD9 golden frames and zero trailing bytes."""

    def test_who_are_you_golden_frames_and_rejections(self) -> None:
        self.assertEqual(gf.hash16("ServerTime"), 0xF8F2)
        for gst, expected_hex in ((1, gf.WHO_ARE_YOU_GST1_HEX), (2, gf.WHO_ARE_YOU_GST2_HEX)):
            frame = gf.build_who_are_you_frame(gst)
            self.assertEqual(len(frame), 30)
            parsed = gf.parse_who_are_you_frame(frame)
            self.assertEqual(parsed["body_hex"], expected_hex)
            self.assertEqual(parsed["trailing_bytes"], 0)
        valid = gf.build_who_are_you_frame(1)
        bad_tail = valid[:-2] + struct.pack("<H", 0x0047)
        doubled_op = valid[:6] + b"\x5d\x94" + valid[8:]
        for bad in (bad_tail, doubled_op):
            with self.assertRaises(gf.ProtocolParityError):
                gf.parse_who_are_you_frame(bad)

    def test_plus_one_trailing_and_minus_one_truncated_rejected(self) -> None:
        opt_body = gf.encode_account_option(10001, '{"OP":[{"Name":"K","Value":"V"}]}', False, 0)
        ev_body = gf.encode_event_config("CompressedSetEventInfos", b"ev-data" * 16)
        sw_body = gf.encode_schema(
            gf.schema_allow_switch_channel,
            {
                "Result": 0,
                "ChannelId": "c1",
                "AccountId": "a1",
                "SessionKey": "s1",
                "StageServerAddresses": [{"Value": {"Ip": "127.0.0.1", "Port": 4331}}],
                "PrevChannelId": "",
            },
        )
        rs_body = gf.encode_schema(
            gf.schema_role_static,
            {
                "AccountId": "a1",
                "StaticInfo": {
                    "PlayerName": "剑魔",
                    "PlayerSerial": 1,
                    "PlayerGender": "M",
                    "ClassType": "W",
                    "CreatedDateTime": 1,
                    "DeletedDateTime": 0,
                    "IsDeleted": False,
                },
            },
        )
        cases = (
            (gf.parse_who_are_you_frame, gf.build_who_are_you_frame(1)),
            (
                lambda b: gf.decode_schema(gf.schema_logon, b),
                gf.encode_schema(gf.schema_logon, gf.sample_logon_payload()),
            ),
            (gf.decode_account_option, opt_body),
            (lambda b: gf.decode_event_config("CompressedSetEventInfos", b), ev_body),
            (lambda b: gf.decode_schema(gf.schema_allow_switch_channel, b), sw_body),
            (lambda b: gf.decode_schema(gf.schema_role_static, b), rs_body),
            (
                lambda b: gf.decode_schema(gf.schema_scene_player, b),
                gf.encode_schema(gf.schema_scene_player, gf.sample_scene_player_payload()),
            ),
        )
        for decoder, payload in cases:
            with self.assertRaises(gf.ProtocolParityError):
                decoder(payload + b"\x00")
            with self.assertRaises(gf.ProtocolParityError):
                decoder(payload[:-1])

    def test_0x1dd9_bitwise_not_and_status_key_invariants(self) -> None:
        payload = gf.sample_scene_player_payload()
        body = gf.encode_schema(gf.schema_scene_player, payload)
        decoded, trail = gf.decode_schema(gf.schema_scene_player, body)
        self.assertEqual(trail, 0)
        self.assertEqual(decoded["Player"]["ActorId"], "Hero_中文")
        self.assertEqual(decoded["Status"]["IntContainer"][0]["Value"], 777)
        self.assertIn(struct.pack("<I", (~777) & 0xFFFFFFFF), body)
        self.assertIn(struct.pack("<Q", (~9999999999) & 0xFFFFFFFFFFFFFFFF), body)
        bad_payload = copy.deepcopy(payload)
        bad_payload["Status"]["KeyDataContainer"].reverse()
        with self.assertRaises(gf.ProtocolParityError):
            gf.encode_schema(gf.schema_scene_player, bad_payload)

    def test_raw_lzma_bounds(self) -> None:
        self.assertEqual(gf.OPTION_LZMA.encode().hex(), "5d00400000")
        with self.assertRaises(gf.ProtocolParityError):
            gf.LzmaProperties(3, 0, 2, gf.LZMA_MAX_DICTIONARY_BYTES + 4096)
        bomb_comp = gf.raw_lzma_compress(b"A" * 16384, gf.OPTION_LZMA)
        with self.assertRaises(gf.ProtocolParityError):
            gf.raw_lzma_decompress(bomb_comp, gf.OPTION_LZMA)


class TestL196AdversarialMatrix(unittest.TestCase):
    """Verify Pillar 4: all 10 adversarial classes, exception codes, and replay invariants."""

    def test_all_10_adversarial_classes_and_error_codes(self) -> None:
        expected = (
            ("01_replay_185_delta", "REPLAY_DETECTED", "ReplayDetectedError"),
            ("02_out_of_order_frames", "UNKNOWN_OPCODE_ENCRYPTED", "IntegrityRejectError"),
            ("03_truncated_frame", "NEED_MORE+INCOMPLETE", "FrameValidationError"),
            (
                "04_ciphertext_1bit_flip",
                "UNKNOWN_OPCODE_ENCRYPTED+INVALID_NATIVE_CHECKSUM",
                "IntegrityRejectError",
            ),
            ("05_invalid_length_declaration", "LEN_TOO_SMALL+LEN_TOO_LARGE", "FrameValidationError"),
            ("06_unknown_stream_hash", "UNKNOWN_STREAM", "FrameValidationError"),
            ("07_invalid_string_termination", "WIDE_AND_NARROW_STRING_REJECTED", "StringDecodeError"),
            ("08_trailing_bytes", "TRAILING_BYTES_DETECTED", "TrailingBytesError"),
            (
                "09_container_0x73de_smuggling",
                "CONTAINER_SMUGGLING_REJECTED+INVALID_CONTAINER_LENGTH+LEGACY_BYPASS_REJECTED",
                "ContainerSmugglingError",
            ),
            (
                "10_raw_lzma_bomb_and_trailing",
                "LZMA_DICT_TOO_LARGE+LZMA_EXPANSION_RATIO_EXCEEDED+LZMA_TRAILING_GARBAGE",
                "LzmaGuardError",
            ),
        )
        res = adv.run_adversarial_pillar()
        self.assertTrue(res["passed"])
        self.assertEqual(res["adversarial_classes_passed"], 10)
        self.assertEqual(res["adversarial_classes_total"], 10)
        self.assertEqual(res["adversarial_rejection_rate"], 1.0)
        for item, (name, code, exc_type) in zip(res["cases"], expected, strict=True):
            self.assertTrue(item["passed"], msg=item)
            self.assertEqual(item["name"], name)
            self.assertEqual(item["actual_error_code"], code)
            self.assertEqual(item["exception_type"], exc_type)

    def test_185_replay_does_not_pollute_counter_and_window_evicts_at_64(self) -> None:
        win = adv.ReplayWindow()
        self.assertTrue(win.check_and_record(1, b"\x37\x02", 0, 2))
        self.assertTrue(win.check_and_record(1, b"\x37\x02", 0, 2))
        oldest = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        self.assertTrue(win.check_and_record(10, oldest, 0, len(oldest)))
        for idx in range(1, adv.REPLAY_CAPACITY + 1):
            distinct = struct.pack("<H6B", idx, 9, 10, 11, 12, 13, 14)
            self.assertTrue(win.check_and_record(10, distinct, 0, len(distinct)))
        self.assertEqual(win.count, adv.REPLAY_CAPACITY)
        self.assertTrue(win.check_and_record(10, oldest, 0, len(oldest)))
        props = adv.encode_lzma_props(3, 0, 2, 65536)
        flt = [{"id": lzma.FILTER_LZMA1, "lc": 3, "lp": 0, "pb": 2, "dict_size": 65536}]
        plain = b"VALID_KRITIKA_CONFIG_DATA" * 4
        comp = lzma.compress(plain, format=lzma.FORMAT_RAW, filters=flt)
        self.assertEqual(adv.decode_raw_lzma_guarded(comp, props), plain)


class TestL196UnifiedCliAndScorecardContract(unittest.TestCase):
    """Verify unified CLI, dual-repo fail-closed behavior, and L200 scorecard contract."""

    def test_cli_offline_mode_l200_contract_and_output_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "l196_offline.json"
            out_alias = Path(tmp) / "l196_alias.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc1 = gate.main(["--mode", "offline", "--json-out", str(out_json)])
            self.assertEqual(rc1, 0)
            report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(report["gate_id"], "L196_OPCODE_S2C_PARITY")
            self.assertEqual(report["dimension"], "vanilla_protocol_parity")
            self.assertTrue(report["blocking"])
            self.assertTrue(report["passed"])
            self.assertEqual(report["verdict"], "PASS")
            m = report["metrics"]
            self.assertEqual(m["protocol_drift_count"], 0)
            self.assertEqual(m["sbox_vectors_matched"], 256)
            self.assertEqual(m["sbox_bit_mismatches"], 0)
            self.assertEqual(m["seq_100_frames_matched"], 100)
            self.assertEqual(m["trailing_bytes_total"], 0)
            self.assertEqual(m["adversarial_classes_passed"], 10)
            self.assertEqual(m["adversarial_classes_total"], 10)
            self.assertEqual(m["adversarial_rejection_rate"], 1.0)
            self.assertEqual(_evaluate_l200_vanilla_parity_vetoes(report), [])
            with redirect_stdout(io.StringIO()):
                rc2 = gate.main(["--mode", "offline", "--output", str(out_alias)])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(out_alias.read_text(encoding="utf-8"))["passed"])

    def test_broken_adversarial_class_sets_drift_positive_and_blocks_l200(self) -> None:
        broken_cases = list(adv.ADVERSARIAL_CASES)
        broken_cases[0] = lambda: {
            "name": "01_replay_185_delta",
            "passed": False,
            "expected_error_code": "REPLAY_DETECTED",
            "actual_error_code": "NONE",
            "exception_type": "None",
            "invariants_ok": False,
        }
        report = gate.run_gate(mode="offline", adversarial_cases=tuple(broken_cases))
        self.assertFalse(report["passed"])
        self.assertEqual(report["verdict"], "FAIL")
        self.assertGreater(report["metrics"]["protocol_drift_count"], 0)
        self.assertEqual(report["metrics"]["adversarial_classes_passed"], 9)
        vetoes = _evaluate_l200_vanilla_parity_vetoes(report)
        self.assertIn("BLOCKING_GATE_FAILED", vetoes)
        self.assertIn("VANILLA_PROTOCOL_DRIFT", vetoes)

    def test_dual_mode_fail_closed_on_missing_or_empty_server_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty_repo"
            empty_dir.mkdir()
            out_missing = Path(tmp) / "missing.json"
            out_empty = Path(tmp) / "empty.json"
            with redirect_stdout(io.StringIO()):
                rc_missing = gate.main(["--mode", "dual", "--json-out", str(out_missing)])
                rc_empty = gate.main(
                    ["--mode", "dual", "--server-repo", str(empty_dir), "--json-out", str(out_empty)]
                )
            self.assertEqual(rc_missing, 1)
            self.assertEqual(rc_empty, 1)
            for path in (out_missing, out_empty):
                rep = json.loads(path.read_text(encoding="utf-8"))
                self.assertFalse(rep["passed"])
                self.assertEqual(rep["verdict"], "FAIL")
                self.assertGreater(rep["metrics"]["protocol_drift_count"], 0)
                self.assertTrue(rep["diagnostics"])

    def test_dual_mode_fail_closed_on_missing_jdk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "fake_srv"
            res_dir = fake_repo / "server-source" / "src" / "main" / "resources"
            res_dir.mkdir(parents=True)
            enc, dec = sbox.generate_sbox_tables()
            (res_dir / "sbox_encode.bin").write_bytes(enc)
            (res_dir / "sbox_decode.bin").write_bytes(dec)
            out_file = Path(tmp) / "no_jdk.json"
            with patch.object(sbox.shutil, "which", return_value=None):
                with redirect_stdout(io.StringIO()):
                    rc = gate.main(
                        ["--mode", "dual", "--server-repo", str(fake_repo), "--json-out", str(out_file)]
                    )
            self.assertEqual(rc, 1)
            rep = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertFalse(rep["passed"])
            self.assertEqual(rep["sbox_table_byte_diffs"], 0)
            self.assertFalse(rep["java_cross_check_passed"])
            self.assertGreater(rep["metrics"]["protocol_drift_count"], 0)

    def test_dual_mode_against_sibling_kritika_zero(self) -> None:
        sibling = GATE_DIR.parents[2] / "kritika_zero"
        if not sibling.is_dir():
            self.skipTest("Sibling kritika_zero repository not present")
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "dual.json"
            with redirect_stdout(io.StringIO()):
                rc = gate.main(
                    ["--mode", "dual", "--server-repo", str(sibling), "--json-out", str(out_file)]
                )
            self.assertEqual(rc, 0)
            rep = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertTrue(rep["passed"])
            self.assertEqual(rep["sbox_table_byte_diffs"], 0)
            self.assertTrue(rep["java_cross_check_passed"])
            self.assertEqual(rep["metrics"]["protocol_drift_count"], 0)
            self.assertEqual(_evaluate_l200_vanilla_parity_vetoes(rep), [])


if __name__ == "__main__":
    unittest.main()
