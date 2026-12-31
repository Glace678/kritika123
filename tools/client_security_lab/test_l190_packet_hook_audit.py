#!/usr/bin/env python3
# 【模块职责】验证 packet_hook_audit.py 的公式复算、18 组原版碰撞保留、系统保留帧白名单与 4 类变异拦截能力。
# 【上游入口与下游输出】调用 packet_hook_audit 模块与 CLI 入口，核验真实 opcodes.csv 零误报及变异用例非零退出码。
# 【线程模型与不变量】纯离线单元测试与临时夹具隔离，绝不修改服务端 opcodes.csv 或任何仓库存量文件。
# 【安全修改指南】运行 pytest tools/client_security_lab/test_l190_packet_hook_audit.py -v 验证全量通过。
"""Mutation and regression tests for tools/client_security_lab/packet_hook_audit.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

LAB_DIR = Path(__file__).resolve().parent
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import packet_hook_audit as audit_mod

SAMPLE_ENTRIES = [
    ("0x4BDE", "Apple::Protocol::FromServer::StageSystem::JoinVillage", "S2C"),
    ("0x67EE", "Apple::Protocol::ToServer::StageSystem::JoinVillage", "C2S"),
    ("0x021F", "Apple::Protocol::FromServer::StageSystem::LicenseSet", "S2C"),
    ("0x021F", "Apple::Protocol::ToServer::GuildSystem::ReceiveSiegeReward", "C2S"),
    ("0x06D8", "Apple::Protocol::ToServer::EventSystem::RequestPlayingAttendRoulette", "C2S"),
    ("0x06D8", "Apple::Protocol::ToServer::FriendSystem::BestFriendRequestCancel", "C2S"),
]


def _find_real_opcodes_csv() -> Path | None:
    env_path = os.environ.get("KRITIKA_ZERO_OPCODES_CSV")
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    sibling = Path(__file__).resolve().parents[3] / "kritika_zero" / "server-source" / "src" / "main" / "resources" / "opcodes.csv"
    return sibling if sibling.is_file() else None


def _write_csv(path: Path, rows: list[tuple[str, str, str]]) -> Path:
    lines = ["# opcode,name,direction,status,note"]
    for op_hex, name, direction in rows:
        lines.append(f"{op_hex},{name},{direction},formula-verified,test")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_real_opcodes_csv_passes_with_all_18_collisions_preserved(tmp_path: Path) -> None:
    real_csv = _find_real_opcodes_csv()
    if real_csv is None:
        pytest.skip("kritika_zero/server-source/src/main/resources/opcodes.csv not present")

    report_path = tmp_path / "l190_report.json"
    rc = audit_mod.main(["--opcodes-csv", str(real_csv), "--json-out", str(report_path)])
    assert rc == 0

    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["status"] == "PASS"
    sec = data["opcode_audit"]
    assert sec["total_entries"] == 1614
    assert sec["distinct_opcodes"] == 1596
    assert sec["formula_mismatch_count"] == 0
    assert sec["violations_count"] == 0

    collisions = sec["known_hash_collisions"]
    assert collisions["total_groups"] == 18
    assert collisions["same_direction_count"] == 10
    assert collisions["cross_direction_count"] == 8

    catalog = audit_mod.load_opcodes_csv(real_csv)
    for opcode, expected_pairs in audit_mod.KNOWN_HASH_COLLISIONS.items():
        actual_pairs = {(e.direction, e.name) for e in catalog.by_opcode[opcode]}
        assert actual_pairs == expected_pairs
        for direction, name in expected_pairs:
            directed_names = {e.name for e in catalog.by_direction_opcode[(direction, opcode)]}
            assert name in directed_names


def test_system_reserved_heartbeat_0x0237_whitelisted(tmp_path: Path) -> None:
    csv_path = _write_csv(tmp_path / "opcodes.csv", SAMPLE_ENTRIES)
    client_path = tmp_path / "client.json"
    client_path.write_text(
        json.dumps([
            {"opcode": "0x0237", "name": "FrameCodec::OP_HEARTBEAT", "direction": "BOTH"},
            {"opcode": "0x4BDE", "name": "Apple::Protocol::FromServer::StageSystem::JoinVillage", "direction": "S2C"},
        ]),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.json"
    rc = audit_mod.main([
        "--opcodes-csv", str(csv_path),
        "--client-packets", str(client_path),
        "--json-out", str(report_path),
    ])
    assert rc == 0
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["opcode_audit"]["violations_count"] == 0
    reserved_ops = {item["opcode"] for item in data["opcode_audit"]["system_reserved_frames"]}
    assert "0x0237" in reserved_ops


def test_mutation_a_unapproved_duplicate_opcode_blocked(tmp_path: Path) -> None:
    mutated = list(SAMPLE_ENTRIES) + [
        ("0x4BDE", "Apple::Protocol::FromServer::StageSystem::InjectedDuplicate", "S2C"),
    ]
    csv_path = _write_csv(tmp_path / "dup.csv", mutated)
    report_path = tmp_path / "dup_report.json"
    rc = audit_mod.main(["--opcodes-csv", str(csv_path), "--json-out", str(report_path)])
    assert rc != 0

    violations = json.loads(report_path.read_text(encoding="utf-8"))["opcode_audit"]["violations"]
    dup_hits = [v for v in violations if v["code"] == "OPCODE_DUPLICATE_UNAPPROVED"]
    assert dup_hits
    assert any(
        v["packet_name"] == "Apple::Protocol::FromServer::StageSystem::InjectedDuplicate"
        and v["observed_opcode"] == "0x4BDE"
        for v in dup_hits
    )


def test_mutation_b_direction_reversal_blocked(tmp_path: Path) -> None:
    csv_path = _write_csv(tmp_path / "opcodes.csv", SAMPLE_ENTRIES)
    client_path = tmp_path / "reversed.json"
    client_path.write_text(
        json.dumps([
            {"opcode": "0x67EE", "name": "Apple::Protocol::ToServer::StageSystem::JoinVillage", "direction": "S2C"},
        ]),
        encoding="utf-8",
    )
    report_path = tmp_path / "rev_report.json"
    rc = audit_mod.main([
        "--opcodes-csv", str(csv_path),
        "--client-packets", str(client_path),
        "--json-out", str(report_path),
    ])
    assert rc != 0

    violations = json.loads(report_path.read_text(encoding="utf-8"))["opcode_audit"]["violations"]
    rev_hits = [v for v in violations if v["code"] == "OPCODE_DIRECTION_REVERSAL"]
    assert len(rev_hits) == 1
    assert rev_hits[0]["packet_name"] == "Apple::Protocol::ToServer::StageSystem::JoinVillage"
    assert rev_hits[0]["observed_opcode"] == "0x67EE"


def test_mutation_c_shadow_unregistered_opcode_blocked(tmp_path: Path) -> None:
    csv_path = _write_csv(tmp_path / "opcodes.csv", SAMPLE_ENTRIES)
    client_path = tmp_path / "shadow.json"
    client_path.write_text(
        json.dumps([
            {"opcode": "0xDEAD", "name": "Apple::Protocol::ToServer::ShadowSystem::Backdoor", "direction": "C2S"},
        ]),
        encoding="utf-8",
    )
    report_path = tmp_path / "shadow_report.json"
    rc = audit_mod.main([
        "--opcodes-csv", str(csv_path),
        "--client-packets", str(client_path),
        "--json-out", str(report_path),
    ])
    assert rc != 0

    violations = json.loads(report_path.read_text(encoding="utf-8"))["opcode_audit"]["violations"]
    shadow_hits = [v for v in violations if v["code"] == "OPCODE_SHADOW_UNREGISTERED"]
    assert len(shadow_hits) == 1
    assert shadow_hits[0]["packet_name"] == "Apple::Protocol::ToServer::ShadowSystem::Backdoor"
    assert shadow_hits[0]["observed_opcode"] == "0xDEAD"


def test_mutation_d_prefix_omission_drift_0xa425_vs_0x4bde(tmp_path: Path) -> None:
    assert audit_mod.compute_opcode("FromServer::StageSystem::JoinVillage") == 0xA425
    assert audit_mod.compute_opcode("Apple::Protocol::FromServer::StageSystem::JoinVillage") == 0x4BDE

    csv_path = _write_csv(tmp_path / "opcodes.csv", SAMPLE_ENTRIES)
    client_path = tmp_path / "drift.json"
    client_path.write_text(
        json.dumps([
            {"opcode": "0xA425", "name": "FromServer::StageSystem::JoinVillage", "direction": "S2C"},
        ]),
        encoding="utf-8",
    )
    report_path = tmp_path / "drift_report.json"
    rc = audit_mod.main([
        "--opcodes-csv", str(csv_path),
        "--client-packets", str(client_path),
        "--json-out", str(report_path),
    ])
    assert rc != 0

    violations = json.loads(report_path.read_text(encoding="utf-8"))["opcode_audit"]["violations"]
    drift_hits = [v for v in violations if v["code"] == "OPCODE_FORMULA_DRIFT"]
    assert len(drift_hits) == 1
    hit = drift_hits[0]
    assert hit["packet_name"] == "FromServer::StageSystem::JoinVillage"
    assert hit["observed_opcode"] == "0xA425"
    assert hit["expected_opcode"] == "0x4BDE"
    assert hit["prefix_omission_detected"] is True
    assert hit["canonical_name"] == "Apple::Protocol::FromServer::StageSystem::JoinVillage"


def test_mutation_e_composite_index_preserves_collisions_without_overwrite(tmp_path: Path) -> None:
    rows = []
    for opcode, pairs in sorted(audit_mod.KNOWN_HASH_COLLISIONS.items()):
        for direction, name in sorted(pairs):
            rows.append((audit_mod.format_hex(opcode), name, direction))
    csv_path = _write_csv(tmp_path / "all_18_collisions.csv", rows)

    catalog = audit_mod.load_opcodes_csv(csv_path)
    assert len(catalog.entries) == 36
    assert len(catalog.by_opcode) == 18

    report = audit_mod.run_audit(csv_path)
    assert report["status"] == "PASS"
    col_summary = report["opcode_audit"]["known_hash_collisions"]
    assert col_summary["total_groups"] == 18
    assert col_summary["same_direction_count"] == 10
    assert col_summary["cross_direction_count"] == 8

    same_dir_entries = catalog.by_direction_opcode[("C2S", 0x06D8)]
    assert {e.name for e in same_dir_entries} == {
        "Apple::Protocol::ToServer::EventSystem::RequestPlayingAttendRoulette",
        "Apple::Protocol::ToServer::FriendSystem::BestFriendRequestCancel",
    }
    assert len(catalog.by_direction_opcode[("S2C", 0x021F)]) == 1
    assert len(catalog.by_direction_opcode[("C2S", 0x021F)]) == 1
