# 【模块职责】验证握手至 0x1DD9 进城快照黄金帧门禁的正向契约与全量负例阻断能力。
# 【上游入口与下游输出】unittest 发现执行；检验零残余字节、字符串终止、LZMA 边界与加密状态表。
# 【线程模型与不变量】纯离线无外部依赖单测；每个负例均须触发 ProtocolParityError 且零静默放行。
# 【安全修改指南】新增协议负例时保持单函数 <=50 行与行宽 <=115，改后跑 unittest 与 readability_lint。
"""L196 regression suite for protocol_handshake_parity_gate.py."""

from __future__ import annotations

import copy, io, json, struct, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocol_handshake_parity_gate as gate  # noqa: E402


class ProtocolHandshakeParityGateTests(unittest.TestCase):
    def test_offline_gate_cli_and_json_contract(self) -> None:
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "report.json"
            with redirect_stdout(buf):
                rc = gate.main(["--mode", "offline", "--output", str(out_path)])
            self.assertEqual(rc, 0)
            stdout_rep = json.loads(buf.getvalue())
            file_rep = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(stdout_rep, file_rep)
        self.assertTrue(stdout_rep["passed"])
        self.assertEqual(stdout_rep["login_chain_trailing_bytes"], 0)
        self.assertEqual(stdout_rep["enter_town_snapshot_trailing_bytes"], 0)
        self.assertTrue(stdout_rep["lzma_contract_passed"])
        for stage in stdout_rep["stages"].values():
            self.assertEqual(stage["trailing_bytes"], 0)

    def test_who_are_you_golden_frames_and_rejections(self) -> None:
        self.assertEqual(gate.hash16("ServerTime"), 0xF8F2)
        for gst, expected_hex in ((1, gate.WHO_ARE_YOU_GST1_HEX), (2, gate.WHO_ARE_YOU_GST2_HEX)):
            frame = gate.build_who_are_you_frame(gst)
            self.assertEqual(len(frame), 30)
            parsed = gate.parse_who_are_you_frame(frame)
            self.assertEqual(parsed["gst"], gst)
            self.assertEqual(parsed["stream_hash"], gate.STREAM_NETSTREAM)
            self.assertEqual(parsed["server_time_tag"], 0xF8F2)
            self.assertEqual(parsed["tail"], 0x0046)
            self.assertEqual(parsed["body_hex"], expected_hex)
            self.assertEqual(parsed["trailing_bytes"], 0)
        for bad_gst in (0, 3):
            with self.assertRaises(gate.ProtocolParityError):
                gate.build_who_are_you_frame(bad_gst)
        valid = gate.build_who_are_you_frame(1)
        bad_tail = valid[:-2] + struct.pack("<H", 0x0047)
        bad_tag = valid[:18] + struct.pack("<H", 0x1234) + valid[20:]
        doubled_op = valid[:6] + b"\x5d\x94" + valid[8:]
        bad_stream = struct.pack("<HHH", 30, gate.STREAM_COMPRESSED, gate.OP_WHO_ARE_YOU) + valid[6:]
        for bad in (bad_tail, bad_tag, doubled_op, bad_stream):
            with self.assertRaises(gate.ProtocolParityError):
                gate.parse_who_are_you_frame(bad)

    def test_plus_one_trailing_and_minus_one_truncated_rejected(self) -> None:
        opt_body = gate.encode_account_option(10001, '{"OP":[{"Name":"K","Value":"V"}]}', False, 0)
        ev_body = gate.encode_event_config("CompressedSetEventInfos", b"ev-data" * 16)
        sw_body = gate.encode_schema(gate.schema_allow_switch_channel, {
            "Result": 0, "ChannelId": "c1", "AccountId": "a1", "SessionKey": "s1",
            "StageServerAddresses": [{"Value": {"Ip": "127.0.0.1", "Port": 4331}}], "PrevChannelId": ""})
        rs_body = gate.encode_schema(gate.schema_role_static, {"AccountId": "a1", "StaticInfo": {
            "PlayerName": "剑魔", "PlayerSerial": 1, "PlayerGender": "M", "ClassType": "W",
            "CreatedDateTime": 1, "DeletedDateTime": 0, "IsDeleted": False}})
        cases = (
            (gate.parse_who_are_you_frame, gate.build_who_are_you_frame(1)),
            (lambda b: gate.decode_schema(gate.schema_logon, b),
             gate.encode_schema(gate.schema_logon, gate.sample_logon_payload())),
            (gate.decode_account_option, opt_body),
            (lambda b: gate.decode_event_config("CompressedSetEventInfos", b), ev_body),
            (lambda b: gate.decode_schema(gate.schema_allow_switch_channel, b), sw_body),
            (lambda b: gate.decode_schema(gate.schema_role_static, b), rs_body),
            (lambda b: gate.decode_schema(gate.schema_scene_player, b),
             gate.encode_schema(gate.schema_scene_player, gate.sample_scene_player_payload())),
        )
        for decoder, payload in cases:
            with self.assertRaises(gate.ProtocolParityError):
                decoder(payload + b"\x00")
            with self.assertRaises(gate.ProtocolParityError):
                decoder(payload[:-1])

    def test_wide_utf16le_termination_and_embedded_nul(self) -> None:
        raw = gate.encode_schema(lambda w: w.fields("Name:wide"), {"Name": "剑魔_测试"})
        vals, trail = gate.decode_schema(lambda w: w.fields("Name:wide"), raw)
        self.assertEqual((vals["Name"], trail), ("剑魔_测试", 0))
        missing_nul = raw[:-2] + b"\x41\x00"
        zero_count = struct.pack("<H", 0)
        embedded_nul = struct.pack("<H", 4) + "A\x00B".encode("utf-16le") + b"\x00\x00"
        for bad in (missing_nul, zero_count, embedded_nul):
            with self.assertRaises(gate.ProtocolParityError):
                gate.decode_schema(lambda w: w.fields("Name:wide"), bad)
        with self.assertRaises(gate.ProtocolParityError):
            gate.encode_schema(lambda w: w.fields("Name:wide"), {"Name": "A\x00B"})

    def test_narrow_utf8_vs_latin1_drift_prevention(self) -> None:
        text = "café_测试状态"
        utf8_bytes = text.encode("utf-8")
        raw = gate.encode_schema(lambda w: w.fields("Tag:narrow"), {"Tag": text})
        self.assertEqual(raw, struct.pack("<H", len(utf8_bytes) + 1) + utf8_bytes + b"\x00")
        self.assertNotEqual(len("café".encode("utf-8")), len("café".encode("latin1")))
        vals, trail = gate.decode_schema(lambda w: w.fields("Tag:narrow"), raw)
        self.assertEqual((vals["Tag"], trail), (text, 0))
        latin1_only = struct.pack("<H", 2) + b"\xe9\x00"
        missing_nul = raw[:-1] + b"X"
        zero_count = struct.pack("<H", 0)
        embedded_nul = struct.pack("<H", 4) + b"A\x00B\x00"
        for bad in (latin1_only, missing_nul, zero_count, embedded_nul):
            with self.assertRaises(gate.ProtocolParityError):
                gate.decode_schema(lambda w: w.fields("Tag:narrow"), bad)

    def test_raw_lzma_security_bounds_and_event_config_header(self) -> None:
        self.assertEqual(gate.OPTION_LZMA.encode().hex(), "5d00400000")
        with self.assertRaises(gate.ProtocolParityError):
            gate.LzmaProperties(3, 0, 2, gate.LZMA_MAX_DICTIONARY_BYTES + 4096)
        with self.assertRaises(gate.ProtocolParityError):
            gate.LzmaProperties.decode(struct.pack("<BI", 0x5D, gate.LZMA_MAX_DICTIONARY_BYTES + 1))
        with self.assertRaises(gate.ProtocolParityError):
            gate.LzmaProperties.decode(struct.pack("<BI", 225, 16384))
        with self.assertRaises(gate.ProtocolParityError):
            gate.LzmaProperties.decode(b"\x5d\x00\x40\x00")
        bomb_raw = b"A" * 16384
        bomb_comp = gate.raw_lzma_compress(bomb_raw, gate.OPTION_LZMA)
        self.assertGreater(len(bomb_raw), len(bomb_comp) * gate.LZMA_MAX_EXPANSION_RATIO)
        with self.assertRaises(gate.ProtocolParityError):
            gate.raw_lzma_decompress(bomb_comp, gate.OPTION_LZMA)
        normal_raw = bytes(range(256)) * 20
        normal_comp = gate.raw_lzma_compress(normal_raw, gate.OPTION_LZMA)
        self.assertEqual(gate.raw_lzma_decompress(normal_comp, gate.OPTION_LZMA), normal_raw)
        with self.assertRaises(gate.ProtocolParityError):
            gate.raw_lzma_decompress(normal_comp, gate.OPTION_LZMA, max_output=1024)
        with self.assertRaises(gate.ProtocolParityError):
            gate.raw_lzma_decompress(normal_comp + b"\xff", gate.OPTION_LZMA)
        with self.assertRaises(gate.ProtocolParityError):
            gate.raw_lzma_decompress(normal_comp[:-2], gate.OPTION_LZMA)
        with self.assertRaises(gate.ProtocolParityError):
            gate.raw_lzma_decompress(normal_comp, gate.OPTION_LZMA, expected_bytes=len(normal_raw) + 1)

    def test_enter_town_0x1dd9_bitwise_not_and_status_key_invariants(self) -> None:
        payload = gate.sample_scene_player_payload()
        body = gate.encode_schema(gate.schema_scene_player, payload)
        decoded, trail = gate.decode_schema(gate.schema_scene_player, body)
        self.assertEqual(trail, 0)
        self.assertEqual(decoded["Player"]["ActorId"], "Hero_中文")
        self.assertEqual(decoded["Status"]["StringContainer"][0]["Value"], "测试状态_UTF8")
        self.assertAlmostEqual(decoded["Status"]["FloatContainer"][0]["Value"], 1.25, places=6)
        self.assertEqual(decoded["Status"]["IntContainer"][0]["Value"], 777)
        self.assertEqual(decoded["Status"]["Int64Container"][0]["Value"], 9999999999)
        inv_i32 = struct.pack("<I", (~777) & 0xFFFFFFFF)
        inv_i64 = struct.pack("<Q", (~9999999999) & 0xFFFFFFFFFFFFFFFF)
        self.assertIn(inv_i32, body)
        self.assertIn(inv_i64, body)
        for mutate in (
            lambda s: s["KeyDataContainer"].reverse(),
            lambda s: s["KeyDataContainer"][1]["Value"].__setitem__("HashKey", 10),
            lambda s: s["KeyDataContainer"][0]["Value"].__setitem__("Index", 99),
            lambda s: s["KeyDataContainer"][0]["Value"].__setitem__("Index", -1),
            lambda s: s["KeyDataContainer"][0]["Value"].__setitem__("StatusType", "BogusType"),
        ):
            bad_payload = copy.deepcopy(payload)
            mutate(bad_payload["Status"])
            with self.assertRaises(gate.ProtocolParityError):
                gate.encode_schema(gate.schema_scene_player, bad_payload)


if __name__ == "__main__":
    unittest.main()
