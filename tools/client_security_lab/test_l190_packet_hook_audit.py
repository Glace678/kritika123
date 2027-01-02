#!/usr/bin/env python3
# 【模块职责】统一验证 L190 洁净室协议偏移、LP64 结构体填充洞、6B/3B 线协议与 Opcode 碰撞审计器。
# 【上游入口与下游输出】通过 pytest 调用 packet_hook_audit.py CLI 与模块接口，验证基线与 14 类破坏性变异。
# 【线程模型与不变量】所有变异仅在 pytest tmp_path 隔离目录执行，严禁修改仓库存量文件或引入外部依赖。
# 【安全修改指南】严守 450 行/50 行/3 层嵌套门禁；新增变异用例时须断言非零退出码与精确 finding code。
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

LAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAB_DIR.parents[1]
SCRIPT = LAB_DIR / "packet_hook_audit.py"
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))
import packet_hook_audit as audit  # noqa: E402

CLIENT_FILES = (
    "zenith/physics/arena_frame.hpp",
    "zenith/physics/duel_packet.hpp",
    "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java",
    "engine_physics_next/zenith_exports.h",
    "engine_physics_next/kpu_authored_scene_layout.h",
    "native/p18_job_arena/arena_api.h",
)
SAMPLE_FRAME_CODEC = (
    "public final class FrameCodec {\n"
    "    public static final int HEADER_LEN = 6;\n"
    "    public static final int CRYPT_OFFSET = 4;\n"
    "    public static final int OP_HEARTBEAT = 0x0237;\n"
    "    public static final int HASH_NETSTREAM = 0x55E0;\n"
    "    public static final int HASH_COMPRESSED = 0x73DE;\n"
    "    public static final int HASH_ADDITIONAL = 0xFCAA;\n}\n"
)
SAMPLE_ENVELOPE = (
    "public final class NativeRequestEnvelope {\n"
    "    public static final int TRAILER_BYTES = 3;\n"
    "    int poly(int c) { return (c & 1) != 0 ? 0x8005 : 0; }\n}\n"
)


def _clone_client(tmp_path: Path) -> Path:
    root = tmp_path / "client"
    for rel in CLIENT_FILES:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, dst)
    return root


def _make_server(tmp_path: Path) -> Path:
    root = tmp_path / "server"
    proto = root / "server-source/src/main/java/org/jfzr/protocol"
    proto.mkdir(parents=True, exist_ok=True)
    (proto / "FrameCodec.java").write_text(SAMPLE_FRAME_CODEC, encoding="utf-8")
    (proto / "NativeRequestEnvelope.java").write_text(SAMPLE_ENVELOPE, encoding="utf-8")
    return root


def _run_cli(*args: str) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.stdout.strip(), f"CLI stdout 为空, stderr={proc.stderr}"
    return proc.returncode, json.loads(proc.stdout)


def _find_kritika_zero() -> Path | None:
    env_csv = os.environ.get("KRITIKA_ZERO_OPCODES_CSV")
    if env_csv and Path(env_csv).is_file():
        return Path(env_csv).resolve().parents[4]
    for cand in (REPO_ROOT.parent / "kritika_zero", Path("/app/kritika_zero")):
        if (cand / "server-source/src/main/resources/opcodes.csv").is_file():
            return cand
    return None


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} 未在 {path} 中找到"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _write_csv(tmp_path: Path, lines: list[str]) -> Path:
    csv_path = tmp_path / "opcodes.csv"
    csv_path.write_text("# opcode,name,direction,status\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return csv_path


def test_offline_repo_baseline(tmp_path: Path) -> None:
    out_json = tmp_path / "baseline.json"
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--json-out", str(out_json))
    assert code == 0 and rep["passed"] is True
    assert out_json.is_file() and rep["summary"]["finding_count"] == 0
    assert rep["summary"]["packets_audited"] == 5
    assert rep["summary"]["opcodes_audited"] == 14
    assert rep["summary"]["opcode_source"] == "builtin"

    pkts = {p["packet"]: p for p in rep["packets"]}
    assert pkts["DUL1_ArenaFrame"]["total_bytes"] == 304
    assert pkts["DLR1_ClipHeader"]["total_bytes"] == 32
    assert pkts["KpuDuelSpan"]["total_bytes"] == 96
    assert pkts["FrameCodec_Header"]["total_bytes"] == 6
    assert pkts["NativeRequestEnvelope_Trailer"]["total_bytes"] == 3
    for p in rep["packets"]:
        assert p["fields"]
        for f in p["fields"]:
            assert {"name", "offset", "size", "type", "endian"} <= set(f)

    pad = rep["padding_audit"]
    assert pad["total_holes"] == 8 and pad["new_holes"] == 0 and pad["unparsed_count"] == 0
    by_file = {f["file"]: f for f in pad["files"]}
    assert len(by_file["engine_physics_next/zenith_exports.h"]["padding_holes"]) == 6
    assert len(by_file["zenith/physics/arena_frame.hpp"]["padding_holes"]) == 2
    assert len(by_file["engine_physics_next/kpu_authored_scene_layout.h"]["padding_holes"]) == 0
    assert len(by_file["native/p18_job_arena/arena_api.h"]["padding_holes"]) == 0

    kpu = {s["name"]: s for s in by_file["engine_physics_next/kpu_authored_scene_layout.h"]["structs"]}
    p18 = {s["name"]: s for s in by_file["native/p18_job_arena/arena_api.h"]["structs"]}
    assert kpu["KpuAuthoredShard"]["effective_size"] == 1928
    assert p18["P18JobFacts"]["effective_size"] == 40
    divs = by_file["zenith/physics/arena_frame.hpp"]["wire_divergences"]
    assert len(divs) == 1 and divs[0]["memory_size"] == 304 and divs[0]["packed_payload_size"] == 300


def test_dual_repo_full_baseline(tmp_path: Path) -> None:
    srv = _find_kritika_zero()
    if srv is None:
        pytest.skip("未检测到本地 kritika_zero 仓库，跳过双仓全量基线验证")
    csv_path = srv / "server-source/src/main/resources/opcodes.csv"
    cpkts_path = tmp_path / "client_packets.json"
    cpkts_path.write_text(json.dumps([
        {"opcode": "0x0237", "name": "FrameCodec::OP_HEARTBEAT", "direction": "C2S"},
        {"opcode": "0x0462", "name": "Apple::Protocol::FromServer::SessionSystem::Ping", "direction": "S2C"},
        {"opcode": "0x0A45", "name": "Apple::Protocol::ToServer::SessionSystem::Alive", "direction": "C2S"},
    ]), encoding="utf-8")
    code, rep = _run_cli(
        "--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_path),
        "--server-root", str(srv), "--client-packets", str(cpkts_path),
        "--observed-opcodes", "0x0237,0x0462",
    )
    assert code == 0 and rep["passed"] is True
    oa = rep["opcode_audit"]
    assert oa["total_entries"] == 1614 and oa["distinct_opcodes"] == 1596
    assert oa["violations_count"] == 0 and oa["client_packets_checked"] == 3
    khc = oa["known_hash_collisions"]
    assert khc["total_groups"] == 18
    assert khc["same_direction_count"] == 10 and khc["cross_direction_count"] == 8


def test_mutation_01_offset_off_by_one(tmp_path: Path) -> None:
    root = _clone_client(tmp_path)
    _replace_once(root / "zenith/physics/duel_packet.hpp", "data + 48", "data + 49")
    code, rep = _run_cli("--repo-root", str(root))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "OFFSET_DRIFT" and f["field"] == "left"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 48 and hit[0]["actual_offset"] == 49


def test_mutation_02_field_truncation(tmp_path: Path) -> None:
    root = _clone_client(tmp_path)
    _replace_once(root / "zenith/physics/arena_frame.hpp", "put(frame.tick, 8);", "put(frame.tick, 4);")
    code, rep = _run_cli("--repo-root", str(root))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "FIELD_TRUNCATION" and f["field"] == "tick"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 8 and hit[0]["actual_offset"] == 4


def test_mutation_03_struct_padding_pack_and_wire_mode(tmp_path: Path) -> None:
    root = _clone_client(tmp_path)
    _replace_once(
        root / "engine_physics_next/zenith_exports.h",
        "uint32_t flags;",
        "uint16_t pad;\n    uint32_t flags;",
    )
    code, rep = _run_cli("--repo-root", str(root))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "STRUCT_PADDING_DRIFT" and f["packet"] == "KpuDuelSpan"
           and f["field"] == "flags"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 90 and hit[0]["actual_offset"] == 92

    packed_src = (
        "#pragma pack(push, 1)\nstruct Packed { uint8_t a; uint32_t b; };\n"
        "#pragma pack(pop)\nstruct Restored { uint8_t a; uint32_t b; };\n"
    )
    pr = audit.audit_source(packed_src, label="pack_test.h")
    sts = {s["name"]: s for s in pr["structs"]}
    assert sts["Packed"]["effective_size"] == 5 and len(sts["Packed"]["padding_holes"]) == 0
    assert sts["Restored"]["effective_size"] == 8 and len(sts["Restored"]["padding_holes"]) == 1

    wcode, wrep = _run_cli("--repo-root", str(REPO_ROOT), "--wire-protocol")
    assert wcode == 1 and wrep["passed"] is False and wrep["padding_audit"]["new_holes"] == 8


def test_mutation_04_duplicate_unapproved_opcode(tmp_path: Path) -> None:
    csv_p = _write_csv(tmp_path, [
        "0x0462,Apple::Protocol::FromServer::SessionSystem::Ping,S2C,formula-verified",
        "0x0462,Apple::Protocol::FromServer::SessionSystem::Ping,S2C,formula-verified",
    ])
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert code == 1 and rep["passed"] is False
    assert any(f["code"] == "DUPLICATE_OPCODE" for f in rep["findings"])


def test_mutation_05_direction_reversed(tmp_path: Path) -> None:
    csv_p = _write_csv(tmp_path, [
        "0x0462,Apple::Protocol::FromServer::SessionSystem::Ping,C2S,formula-verified",
    ])
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert code == 1 and rep["passed"] is False
    assert any(f["code"] == "DIRECTION_REVERSED" for f in rep["findings"])

    cpkts = tmp_path / "rev_client.json"
    cpkts.write_text(json.dumps([
        {"opcode": "0x0462", "name": "Apple::Protocol::FromServer::SessionSystem::Ping", "direction": "C2S"},
    ]), encoding="utf-8")
    c2, r2 = _run_cli("--repo-root", str(REPO_ROOT), "--client-packets", str(cpkts))
    assert c2 == 1 and any(f["code"] == "DIRECTION_REVERSED" for f in r2["findings"])


def test_mutation_06_shadow_opcode(tmp_path: Path) -> None:
    csv_p = _write_csv(tmp_path, [
        "0xBEEF,Apple::Protocol::ToServer::ShadowSystem::Inject,C2S,unverified",
    ])
    c1, r1 = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert c1 == 1 and any(f["code"] == "SHADOW_OPCODE" for f in r1["findings"])

    c2, r2 = _run_cli("--repo-root", str(REPO_ROOT), "--observed-opcodes", "0xBEEF")
    assert c2 == 1 and any(f["code"] == "SHADOW_OPCODE" for f in r2["findings"])

    cpkts = tmp_path / "shadow_client.json"
    cpkts.write_text(json.dumps([
        {"opcode": "0xBEEF", "name": "Apple::Protocol::ToServer::ShadowSystem::Inject", "direction": "C2S"},
    ]), encoding="utf-8")
    c3, r3 = _run_cli("--repo-root", str(REPO_ROOT), "--client-packets", str(cpkts))
    assert c3 == 1 and any(f["code"] == "SHADOW_OPCODE" for f in r3["findings"])


def test_mutation_07_big_endian_tampering(tmp_path: Path) -> None:
    root = _clone_client(tmp_path)
    touch = root / "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java"
    _replace_once(touch, "ByteOrder.LITTLE_ENDIAN", "ByteOrder.BIG_ENDIAN")
    code, rep = _run_cli("--repo-root", str(root))
    assert code == 1 and rep["passed"] is False
    assert any(f["code"] == "ENDIAN_MISMATCH" for f in rep["findings"])


def test_mutation_08_frame_header_length_tampered(tmp_path: Path) -> None:
    srv = _make_server(tmp_path)
    _replace_once(srv / "server-source/src/main/java/org/jfzr/protocol/FrameCodec.java",
                  "HEADER_LEN = 6;", "HEADER_LEN = 8;")
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--server-root", str(srv))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "HEADER_LENGTH_MISMATCH"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 6 and hit[0]["actual_offset"] == 8


def test_mutation_09_illegal_stream_hash(tmp_path: Path) -> None:
    srv = _make_server(tmp_path)
    _replace_once(srv / "server-source/src/main/java/org/jfzr/protocol/FrameCodec.java",
                  "HASH_NETSTREAM = 0x55E0;", "HASH_NETSTREAM = 0xDEAD;")
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--server-root", str(srv))
    assert code == 1 and rep["passed"] is False
    assert any(f["code"] == "ILLEGAL_STREAM_HASH" for f in rep["findings"])


def test_mutation_10_crc16_trailer_tampered(tmp_path: Path) -> None:
    srv = _make_server(tmp_path)
    _replace_once(srv / "server-source/src/main/java/org/jfzr/protocol/NativeRequestEnvelope.java",
                  "TRAILER_BYTES = 3;", "TRAILER_BYTES = 4;")
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--server-root", str(srv))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "TRAILER_LENGTH_MISMATCH"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 3 and hit[0]["actual_offset"] == 4


def test_mutation_11_hash_formula_mismatch(tmp_path: Path) -> None:
    csv_p = _write_csv(tmp_path, [
        "0x0463,Apple::Protocol::FromServer::SessionSystem::Ping,S2C,formula-verified",
    ])
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert code == 1 and rep["passed"] is False
    vs = [v for v in rep["opcode_audit"]["violations"] if v["code"] == "HASH_FORMULA_MISMATCH"]
    assert len(vs) == 1 and vs[0]["expected_opcode"] == "0x0462" and vs[0]["observed_opcode"] == "0x0463"


def test_mutation_12_cross_lang_offset_drift(tmp_path: Path) -> None:
    root = _clone_client(tmp_path)
    touch = root / "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java"
    _replace_once(touch, "start + 116", "start + 120")
    code, rep = _run_cli("--repo-root", str(root))
    assert code == 1 and rep["passed"] is False
    hit = [f for f in rep["findings"] if f["code"] == "CROSS_LANG_OFFSET_DRIFT" and f["field"] == "actor.event"]
    assert len(hit) == 1 and hit[0]["expected_offset"] == 116 and hit[0]["actual_offset"] == 120


def test_mutation_13_prefix_omission_drift(tmp_path: Path) -> None:
    short_name = "FromServer::StageSystem::JoinVillage"
    canon_name = "Apple::Protocol::FromServer::StageSystem::JoinVillage"
    assert audit.calc_opcode(short_name) == 0xA425
    assert audit.calc_opcode(canon_name) == 0x4BDE

    csv_p = _write_csv(tmp_path, [f"0xA425,{short_name},S2C,formula-verified"])
    c1, r1 = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert c1 == 1 and r1["passed"] is False
    v1 = [v for v in r1["opcode_audit"]["violations"] if v["code"] == "HASH_FORMULA_MISMATCH"]
    assert len(v1) == 1 and v1[0]["prefix_omission_detected"] is True
    assert v1[0]["expected_opcode"] == "0x4BDE" and v1[0]["canonical_name"] == canon_name

    auth_csv = _write_csv(tmp_path, [f"0x4BDE,{canon_name},S2C,formula-verified"])
    cpkts = tmp_path / "prefix_client.json"
    cpkts.write_text(json.dumps([
        {"opcode": "0xA425", "name": short_name, "direction": "S2C"},
    ]), encoding="utf-8")
    c2, r2 = _run_cli(
        "--repo-root", str(REPO_ROOT), "--opcodes-csv", str(auth_csv), "--client-packets", str(cpkts),
    )
    assert c2 == 1 and r2["passed"] is False
    v2 = [v for v in r2["opcode_audit"]["violations"] if v["code"] == "HASH_FORMULA_MISMATCH"]
    assert len(v2) == 1 and v2[0]["prefix_omission_detected"] is True and v2[0]["canonical_name"] == canon_name


def test_mutation_14_composite_key_collisions_and_unparsed_type(tmp_path: Path) -> None:
    lines: list[str] = []
    for op, pairs in sorted(audit.KNOWN_HASH_COLLISIONS.items()):
        for dr, nm in sorted(pairs):
            lines.append(f"0x{op:04X},{nm},{dr},formula-verified")
    csv_p = _write_csv(tmp_path, lines)
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--opcodes-csv", str(csv_p))
    assert code == 0 and rep["passed"] is True
    oa = rep["opcode_audit"]
    assert oa["total_entries"] == 36 and oa["distinct_opcodes"] == 18 and oa["distinct_directed_opcodes"] == 26
    khc = oa["known_hash_collisions"]
    assert khc["total_groups"] == 18 and khc["same_direction_count"] == 10 and khc["cross_direction_count"] == 8

    root = _clone_client(tmp_path)
    _replace_once(root / "native/p18_job_arena/arena_api.h", "uint32_t bytes, owner, stolen, lockfree;",
                  "UnknownCustomVec3 bad;\n    uint32_t bytes, owner, stolen, lockfree;")
    u_code, u_rep = _run_cli("--repo-root", str(root))
    assert u_code == 1 and u_rep["passed"] is False
    assert u_rep["padding_audit"]["unparsed_count"] >= 1
    assert any(f["code"] == "UNPARSED_TYPE" and f["field"] == "bad" for f in u_rep["findings"])


def test_verify_with_gpp_matches_real_headers() -> None:
    if not shutil.which("g++"):
        pytest.skip("系统未安装 g++，跳过 -Wpadded 交叉校验")
    code, rep = _run_cli("--repo-root", str(REPO_ROOT), "--verify-with-gpp")
    assert code == 0 and rep["passed"] is True
    for f_rep in rep["padding_audit"]["files"]:
        gv = f_rep.get("gpp_verification")
        assert gv is not None and gv["available"] is True and gv["matched"] is True
