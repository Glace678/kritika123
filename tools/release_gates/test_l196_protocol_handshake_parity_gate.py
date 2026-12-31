# 【模块职责】验证 L196 线协议 10 类对抗样本门禁的逐类拒收原因、状态机不变量与总计分板 JSON 裁决。
# 【上游入口与下游输出】通过 python3 -m unittest 运行；仅操作内存对象与临时目录，不修改任何仓库源文件。
# 【线程模型与不变量】所有用例独立初始化状态机，验证任一对抗类失效时门禁必返回非零退出码与 FAIL。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增对抗类别后须同步补充单类断言与破坏门禁回归用例。

from __future__ import annotations

import json
import lzma
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

GATE_DIR = Path(__file__).resolve().parent
if str(GATE_DIR) not in sys.path:
    sys.path.insert(0, str(GATE_DIR))

import protocol_handshake_parity_gate as gate


def _write_mock_server_repo(root: Path, use_checked: bool) -> None:
    net_dir = root / "server-source/src/main/java/org/jfzr/net"
    crypto_dir = root / "server-source/src/main/java/org/jfzr/crypto"
    net_dir.mkdir(parents=True, exist_ok=True)
    crypto_dir.mkdir(parents=True, exist_ok=True)
    lines = ["// pad"] * 328
    call = "decodeFrameCheckedInPlace" if use_checked else "decodeInPlace"
    lines.extend([
        "if (this.session.cryptEnabled()) {",
        f"  this.session.dec().{call}(frameBytes, 4, frameLength - 4);",
        "}",
    ])
    (net_dir / "ConnectionHandler.java").write_text("\n".join(lines) + "\n", encoding="utf-8")
    replay_text = (
        "public static final int DEFAULT_CAPACITY = 64;\n"
        "private static final long FNV_OFFSET_BASIS = 0xcbf29ce484222325L;\n"
        "private static final long FNV_PRIME = 0x100000001b3L;\n"
    )
    (crypto_dir / "ReplayWindow.java").write_text(replay_text, encoding="utf-8")


class TestL196ProtocolAdversarialGate(unittest.TestCase):
    def test_sbox_parity_and_golden_frames(self) -> None:
        sbox = gate.verify_sbox_parity()
        self.assertTrue(sbox["passed"])
        self.assertEqual(sbox["match_rate"], 1.0)
        golden, trailing = gate.verify_golden_frames()
        self.assertTrue(golden["passed"])
        self.assertTrue(trailing["passed"])
        self.assertEqual(trailing["trailing_bytes_total"], 0)

    def test_01_replay_185_invariants_and_eviction(self) -> None:
        res = gate._case_01_replay_185()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "REPLAY_DETECTED")
        self.assertEqual(res["exception_type"], "ReplayDetectedError")
        win = gate.ReplayWindow()
        self.assertTrue(win.check_and_record(1, b"\x37\x02", 0, 2))
        self.assertTrue(win.check_and_record(1, b"\x37\x02", 0, 2))
        oldest = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        self.assertTrue(win.check_and_record(10, oldest, 0, len(oldest)))
        for idx in range(1, gate.REPLAY_CAPACITY + 1):
            distinct = struct.pack("<H6B", idx, 9, 10, 11, 12, 13, 14)
            self.assertTrue(win.check_and_record(10, distinct, 0, len(distinct)))
        self.assertEqual(win.count, gate.REPLAY_CAPACITY)
        self.assertTrue(win.check_and_record(10, oldest, 0, len(oldest)))

    def test_02_out_of_order_frames_rejected(self) -> None:
        res = gate._case_02_out_of_order()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "UNKNOWN_OPCODE_ENCRYPTED")
        self.assertEqual(res["exception_type"], "IntegrityRejectError")

    def test_03_truncated_frame_rejected(self) -> None:
        res = gate._case_03_truncated()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "NEED_MORE+INCOMPLETE")
        self.assertEqual(res["exception_type"], "FrameValidationError")

    def test_04_ciphertext_one_bit_flip_rejected(self) -> None:
        res = gate._case_04_one_bit_flip()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "UNKNOWN_OPCODE_ENCRYPTED+INVALID_NATIVE_CHECKSUM")
        self.assertEqual(res["exception_type"], "IntegrityRejectError")

    def test_05_invalid_length_declaration_rejected(self) -> None:
        res = gate._case_05_invalid_length()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "LEN_TOO_SMALL+LEN_TOO_LARGE")
        self.assertEqual(res["exception_type"], "FrameValidationError")

    def test_06_unknown_stream_hash_rejected(self) -> None:
        res = gate._case_06_unknown_stream_hash()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "UNKNOWN_STREAM")
        self.assertEqual(res["exception_type"], "FrameValidationError")

    def test_07_invalid_string_termination_rejected(self) -> None:
        res = gate._case_07_invalid_strings()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "WIDE_AND_NARROW_STRING_REJECTED")
        self.assertEqual(res["exception_type"], "StringDecodeError")
        empty_wide = struct.pack("<H", 1) + b"\x00\x00"
        self.assertEqual(gate.decode_wide_string_strict(empty_wide), ("", 4))
        self.assertEqual(gate.decode_narrow_string_strict(b"OK\x00"), ("OK", 3))

    def test_08_trailing_bytes_rejected(self) -> None:
        res = gate._case_08_trailing_bytes()
        self.assertTrue(res["passed"])
        self.assertEqual(res["actual_error_code"], "TRAILING_BYTES_DETECTED")
        self.assertEqual(res["exception_type"], "TrailingBytesError")

    def test_09_container_smuggling_and_legacy_bypass_rejected(self) -> None:
        res = gate._case_09_container_smuggling()
        self.assertTrue(res["passed"])
        self.assertIn("CONTAINER_SMUGGLING_REJECTED", str(res["actual_error_code"]))
        self.assertIn("LEGACY_BYPASS_REJECTED", str(res["actual_error_code"]))
        inner = gate.assemble_frame(gate.HASH_NETSTREAM, gate.OP_WHO_ARE_YOU, b"\x01\x02")
        valid_outer = gate.assemble_frame(gate.HASH_COMPRESSED, 0x3001, inner)
        op, body = gate.safe_unwrap_container(valid_outer, gate.REGISTERED_OPCODES)
        self.assertEqual((op, body), (gate.OP_WHO_ARE_YOU, b"\x01\x02"))

    def test_10_raw_lzma_bomb_and_trailing_rejected(self) -> None:
        res = gate._case_10_raw_lzma_bomb()
        self.assertTrue(res["passed"])
        self.assertIn("LZMA_DICT_TOO_LARGE", str(res["actual_error_code"]))
        self.assertIn("LZMA_EXPANSION_RATIO_EXCEEDED", str(res["actual_error_code"]))
        self.assertIn("LZMA_TRAILING_GARBAGE", str(res["actual_error_code"]))
        props = gate.encode_lzma_props(3, 0, 2, 65536)
        flt = [{"id": lzma.FILTER_LZMA1, "lc": 3, "lp": 0, "pb": 2, "dict_size": 65536}]
        plain = b"VALID_KRITIKA_CONFIG_DATA" * 4
        comp = lzma.compress(plain, format=lzma.FORMAT_RAW, filters=flt)
        self.assertEqual(gate.decode_raw_lzma_guarded(comp, props), plain)

    def test_cli_offline_mode_report_contract(self) -> None:
        with TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "l196_report.json"
            rc = gate.main(["--mode", "offline", "--json-out", str(out_path)])
            self.assertEqual(rc, 0)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(report["gate_id"], "L196_protocol_handshake_parity_gate")
            self.assertEqual(report["mode"], "offline")
            self.assertEqual(report["verdict"], "PASS")
            for key in ("sbox_parity", "golden_frames", "adversarial_matrix", "zero_trailing_bytes", "checks"):
                self.assertIn(key, report)
            m = report["metrics"]
            self.assertEqual(m["adversarial_classes_passed"], 10)
            self.assertEqual(m["adversarial_classes_total"], 10)
            self.assertEqual(m["adversarial_rejection_rate"], 1.0)
            self.assertEqual(m["sbox_vector_match_rate"], 1.0)
            self.assertEqual(m["trailing_bytes_total"], 0)

    def test_cli_dual_mode_read_only_audit(self) -> None:
        with TemporaryDirectory() as tmp:
            srv = Path(tmp) / "srv"
            out_path = Path(tmp) / "dual.json"
            _write_mock_server_repo(srv, use_checked=False)
            rc = gate.main(["--mode", "dual", "--server-repo", str(srv), "--json-out", str(out_path)])
            self.assertEqual(rc, 0)
            report = json.loads(out_path.read_text(encoding="utf-8"))
            audit = report["baseline"]["server_audit"]
            self.assertTrue(audit["replay_window_constants_match"])
            self.assertFalse(audit["uses_decode_frame_checked_in_place"])
            self.assertTrue(audit["uses_raw_decode_in_place"])

    def test_broken_adversarial_class_forces_fail_and_nonzero_exit(self) -> None:
        for broken_idx in range(len(gate.ADVERSARIAL_CASES)):
            broken_cases = list(gate.ADVERSARIAL_CASES)
            broken_cases[broken_idx] = lambda idx=broken_idx: {
                "name": f"broken_{idx}", "passed": False, "expected_error_code": "ERR",
                "actual_error_code": "NONE", "exception_type": "None", "invariants_ok": False,
            }
            with TemporaryDirectory() as tmp:
                out_path = Path(tmp) / "fail.json"
                with patch.object(gate, "ADVERSARIAL_CASES", tuple(broken_cases)):
                    rc = gate.main(["--mode", "offline", "--json-out", str(out_path)])
                self.assertEqual(rc, 1)
                report = json.loads(out_path.read_text(encoding="utf-8"))
                self.assertEqual(report["verdict"], "FAIL")
                self.assertEqual(report["metrics"]["adversarial_classes_passed"], 9)
                self.assertEqual(report["metrics"]["adversarial_classes_total"], 10)
                self.assertAlmostEqual(report["metrics"]["adversarial_rejection_rate"], 0.9)


if __name__ == "__main__":
    unittest.main()
