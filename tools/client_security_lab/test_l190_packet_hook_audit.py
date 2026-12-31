# 【模块职责】验证双模协议审计器的基线零误报及 12 类破坏性变异 100% 精准定位与非零退出门禁。
# 【上游入口与下游输出】通过 CLI 子进程调用 packet_hook_audit.py，在临时目录构造变异样本并断言 JSON 报告。
# 【线程模型与不变量】每个用例使用独立 tmp_path，不修改仓库任何文件，不产生持久副作用。
# 【安全修改指南】增删变异类时须保持 12 类核心变异全覆盖，不得放宽包名、偏移或退出码断言。
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = Path(__file__).resolve().with_name("packet_hook_audit.py")
CLIENT_REL_PATHS = (
    "zenith/physics/arena_frame.hpp",
    "zenith/physics/duel_packet.hpp",
    "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java",
    "engine_physics_next/zenith_exports.h",
)

SAMPLE_FRAME_CODEC = """\
package org.jfzr.protocol;
public final class FrameCodec {
  public static final int HEADER_LEN = 6;
  public static final int CRYPT_OFFSET = 4;
  public static final int HASH_NETSTREAM = 21984;
  public static final int HASH_COMPRESSED = 29662;
  public static final int HASH_ADDITIONAL = 64682;
  public static final int OP_HEARTBEAT = 567;
}
"""

SAMPLE_ENVELOPE = """\
package org.jfzr.protocol;
public final class NativeRequestEnvelope {
  private static final int TRAILER_BYTES = 3;
  private static int step(int v) { return ((v << 1) ^ ((v & 0x8000) != 0 ? 0x8005 : 0)) & 65535; }
}
"""

SAMPLE_OPCODES = """\
# sample opcodes
0x0462,Apple::Protocol::FromServer::SessionSystem::Ping,S2C,formula-verified,hash16(md5(fullname))
0x0A45,Apple::Protocol::ToServer::SessionSystem::Alive,C2S,formula-verified,hash16(md5(fullname))
0x0C66,Apple::Protocol::ToServer::InventorySystem::Move,C2S,formula-verified,hash16(md5(fullname))
"""


def clone_client_subset(tmp_path: Path) -> Path:
    client = tmp_path / "client"
    for rel in CLIENT_REL_PATHS:
        dst = client / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)
    return client


def write_server_subset(tmp_path: Path) -> tuple[Path, Path]:
    server = tmp_path / "server"
    proto = server / "server-source/src/main/java/org/jfzr/protocol"
    proto.mkdir(parents=True, exist_ok=True)
    (proto / "FrameCodec.java").write_text(SAMPLE_FRAME_CODEC, encoding="utf-8")
    (proto / "NativeRequestEnvelope.java").write_text(SAMPLE_ENVELOPE, encoding="utf-8")
    csv_path = server / "opcodes.csv"
    csv_path.write_text(SAMPLE_OPCODES, encoding="utf-8")
    return server, csv_path


def run_cli(
    client_root: Path,
    opcodes_csv: str | Path = "builtin",
    server_root: Path | None = None,
    observed: str = "",
    json_out: Path | None = None,
) -> tuple[int, dict]:
    cmd = [sys.executable, str(AUDIT_SCRIPT), "--repo-root", str(client_root), "--opcodes-csv", str(opcodes_csv)]
    if server_root is not None:
        cmd.extend(["--server-root", str(server_root)])
    if observed:
        cmd.extend(["--observed-opcodes", observed])
    if json_out is not None:
        cmd.extend(["--json-out", str(json_out)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    report = json.loads(proc.stdout)
    return proc.returncode, report


def assert_finding(
    rc: int, report: dict, code: str, packet: str, field: str, expected: int, actual: int
) -> None:
    assert rc != 0
    assert report["passed"] is False
    matched = [
        item for item in report["findings"]
        if item["code"] == code
        and item["packet"] == packet
        and item["field"] == field
        and item["expected_offset"] == expected
        and item["actual_offset"] == actual
    ]
    assert matched, f"未匹配预期告警 {code}/{packet}/{field} ({expected}->{actual}): {report['findings']}"


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"模板文本不存在: {old}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_baseline_offline_repo_passes(tmp_path: Path) -> None:
    out_file = tmp_path / "audit.json"
    rc, report = run_cli(REPO_ROOT, json_out=out_file)
    assert rc == 0
    assert report["passed"] is True
    assert report["findings"] == []
    assert out_file.exists()
    by_name = {item["packet"]: item for item in report["packets"]}
    assert by_name["DUL1_ArenaFrame"]["total_bytes"] == 304
    assert by_name["DLR1_ClipHeader"]["total_bytes"] == 32
    assert by_name["FrameCodec_Header"]["total_bytes"] == 6
    assert by_name["NativeRequestEnvelope_Trailer"]["total_bytes"] == 3
    assert by_name["KpuDuelSpan"]["total_bytes"] == 96
    for field in by_name["DUL1_ArenaFrame"]["fields"]:
        assert {"name", "offset", "size", "type", "endian"} <= set(field.keys())


def test_baseline_dual_mode_passes(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    assert rc == 0
    assert report["passed"] is True
    assert report["summary"]["opcodes_audited"] == 3


def test_mutation_01_offset_off_by_one(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    target = client / "zenith/physics/duel_packet.hpp"
    replace_once(target, "actor(data + 48, out.left)", "actor(data + 49, out.left)")
    rc, report = run_cli(client)
    assert_finding(rc, report, "OFFSET_DRIFT", "DUL1_ArenaFrame", "left", 48, 49)


def test_mutation_02_field_truncation(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    replace_once(client / "zenith/physics/arena_frame.hpp", "put(frame.tick, 8);", "put(frame.tick, 4);")
    rc, report = run_cli(client)
    assert_finding(rc, report, "FIELD_TRUNCATION", "DUL1_ArenaFrame", "tick", 8, 4)


def test_mutation_03_struct_extra_padding(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    target = client / "engine_physics_next/zenith_exports.h"
    replace_once(target, "    uint32_t flags;", "    uint16_t pad;\n    uint32_t flags;")
    rc, report = run_cli(client)
    assert_finding(rc, report, "STRUCT_PADDING_DRIFT", "KpuDuelSpan", "flags", 88, 92)


def test_mutation_04_duplicate_opcode(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    dup_line = "0x0A45,Apple::Protocol::ToServer::SessionSystem::Alive,C2S,formula-verified,dup\n"
    csv_path.write_text(SAMPLE_OPCODES + dup_line, encoding="utf-8")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    pkt = "Apple::Protocol::ToServer::SessionSystem::Alive"
    assert_finding(rc, report, "DUPLICATE_OPCODE", pkt, "opcode", 4, 4)


def test_mutation_05_direction_reversed(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    replace_once(csv_path, "SessionSystem::Alive,C2S", "SessionSystem::Alive,S2C")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    pkt = "Apple::Protocol::ToServer::SessionSystem::Alive"
    assert_finding(rc, report, "DIRECTION_REVERSED", pkt, "direction", 4, 4)


def test_mutation_06_shadow_opcode(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    shadow = "0xBEEF,Shadow::Protocol::Hook::Inject,C2S,unregistered,shadow\n"
    csv_path.write_text(SAMPLE_OPCODES + shadow, encoding="utf-8")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server, observed="0xDEAD")
    assert_finding(rc, report, "SHADOW_OPCODE", "Shadow::Protocol::Hook::Inject", "opcode", 4, 4)
    assert_finding(rc, report, "SHADOW_OPCODE", "Unregistered_0xDEAD", "opcode", 4, 4)


def test_mutation_07_endian_reversed(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    touch = client / "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java"
    replace_once(touch, "ByteOrder.LITTLE_ENDIAN", "ByteOrder.BIG_ENDIAN")
    rc, report = run_cli(client)
    assert_finding(rc, report, "ENDIAN_MISMATCH", "DUL1_ArenaFrame", "ByteOrder", 0, 0)


def test_mutation_08_header_length_tampered(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    fc = server / "server-source/src/main/java/org/jfzr/protocol/FrameCodec.java"
    replace_once(fc, "HEADER_LEN = 6;", "HEADER_LEN = 8;")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    assert_finding(rc, report, "HEADER_LENGTH_MISMATCH", "FrameCodec_Header", "HEADER_LEN", 6, 8)


def test_mutation_09_illegal_stream_hash(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    fc = server / "server-source/src/main/java/org/jfzr/protocol/FrameCodec.java"
    replace_once(fc, "HASH_NETSTREAM = 21984;", "HASH_NETSTREAM = 57005;")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    assert_finding(rc, report, "ILLEGAL_STREAM_HASH", "FrameCodec_Header", "stream_hash", 2, 2)


def test_mutation_10_crc16_trailer_tampered(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    env = server / "server-source/src/main/java/org/jfzr/protocol/NativeRequestEnvelope.java"
    replace_once(env, "TRAILER_BYTES = 3;", "TRAILER_BYTES = 4;")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    assert_finding(rc, report, "TRAILER_LENGTH_MISMATCH", "NativeRequestEnvelope_Trailer", "crc16_0x8005", 3, 4)


def test_mutation_11_hash_formula_mismatch(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    server, csv_path = write_server_subset(tmp_path)
    pkt = "Apple::Protocol::FromServer::SessionSystem::Ping"
    replace_once(csv_path, f"0x0462,{pkt}", f"0x0463,{pkt}")
    rc, report = run_cli(client, opcodes_csv=csv_path, server_root=server)
    assert_finding(rc, report, "HASH_FORMULA_MISMATCH", pkt, "opcode", 4, 4)


def test_mutation_12_cross_lang_offset_drift(tmp_path: Path) -> None:
    client = clone_client_subset(tmp_path)
    touch = client / "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java"
    replace_once(touch, "state.getInt(start + 116)", "state.getInt(start + 120)")
    rc, report = run_cli(client)
    assert_finding(rc, report, "CROSS_LANG_OFFSET_DRIFT", "DUL1_ArenaFrame", "actor.event", 116, 120)
