#!/usr/bin/env python3
# 【模块职责】基于 (direction, opcode) 联合索引、原版 hash16(md5) 公式复算与分层白名单执行客户端 Opcode 双向审计。
# 【上游入口与下游输出】只读服务端 opcodes.csv 与可选客户端包清单 JSON，输出包含 opcode_audit 节点的结构化报告与退出码。
# 【线程模型与不变量】仅依赖 Python 3 标准库、单线程只读执行；绝不覆盖同号碰撞条目，绝不修改原版哈希公式或任何仓库存量文件。
# 【安全修改指南】修改碰撞白名单、系统保留帧或校验规则后运行 pytest tools/client_security_lab/test_l190_packet_hook_audit.py。
"""Bidirectional opcode auditor with composite (direction, opcode) indexing and tiered whitelists."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

PROTOCOL_PREFIX = "Apple::Protocol::"
VALID_DIRECTIONS = frozenset({"C2S", "S2C"})

_RAW_COLLISION_PAIRS: tuple[tuple[int, tuple[tuple[str, str], ...]], ...] = (
    (0x06D8, (("C2S", "ToServer::EventSystem::RequestPlayingAttendRoulette"), ("C2S", "ToServer::FriendSystem::BestFriendRequestCancel"))),
    (0x3DD6, (("S2C", "FromServer::FriendSystem::BreakMentorAgreeRequest"), ("S2C", "FromServer::PartySystem::SetLeader"))),
    (0x4498, (("C2S", "ToServer::CollectionSystem::UseSoulStone"), ("C2S", "ToServer::MarketSystem::RequestProductList"))),
    (0x498A, (("S2C", "FromServer::CashShopSystem::RequestBillingFail"), ("S2C", "FromServer::ShopSystem::SetSelectedSellItemsToFixedNpc"))),
    (0x6E21, (("S2C", "FromServer::PartySystem::CreatePartyResult"), ("S2C", "FromServer::RaidSystem::RequestStartRaid"))),
    (0x930F, (("S2C", "FromServer::MarketSystem::RequestMyProductList"), ("S2C", "FromServer::StageSystem::NotifyFailBuffIgnored"))),
    (0xC843, (("C2S", "ToServer::CashExchangeSystem::RequestBuyGoldInfo"), ("C2S", "ToServer::ItemTransformSystem::ReforgeDice"))),
    (0xD41F, (("C2S", "ToServer::FriendSystem::SearchAccount"), ("C2S", "ToServer::RankSystem::RequestVipRankList"))),
    (0xE727, (("S2C", "FromServer::InventorySystem::OpenItemPackageResult"), ("S2C", "FromServer::RankSystem::ListWorldBossContribution"))),
    (0xE7E5, (("S2C", "FromServer::EventSystem::SendEventRewardFailed"), ("S2C", "FromServer::EventSystem::SetEventInfoEnd"))),
    (0x021F, (("S2C", "FromServer::StageSystem::LicenseSet"), ("C2S", "ToServer::GuildSystem::ReceiveSiegeReward"))),
    (0x4719, (("S2C", "FromServer::ActorSystem::DpsStageInfosChange"), ("C2S", "ToServer::DailyTodoSystem::RequestResetDailyTodo"))),
    (0x584E, (("S2C", "FromServer::InventorySystem::ItemLockStateChangeList"), ("C2S", "ToServer::StageSystem::JoinTestVillage"))),
    (0x5C9F, (("S2C", "FromServer::ActionSystem::RollDice"), ("C2S", "ToServer::SessionSystem::UpdatePlayerOption"))),
    (0x729D, (("S2C", "FromServer::TradeSystem::PutGold"), ("C2S", "ToServer::ActionSystem::SetSkillInfiniteMode"))),
    (0x82C2, (("S2C", "FromServer::StageSystem::AdditionalNpcPopFailed"), ("C2S", "ToServer::StageSystem::GetChaosTowerRandomBuff"))),
    (0xB1CA, (("S2C", "FromServer::SubMissionSystem::OnActiveSubMissionChange"), ("C2S", "ToServer::MarketSystem::RequestBuyProductInfo"))),
    (0xBA74, (("S2C", "FromServer::StageSystem::StageReward"), ("C2S", "ToServer::GuildSystem::GetSiegeOwners"))),
)

KNOWN_HASH_COLLISIONS: dict[int, frozenset[tuple[str, str]]] = {
    op: frozenset((direction, PROTOCOL_PREFIX + suffix) for direction, suffix in pairs)
    for op, pairs in _RAW_COLLISION_PAIRS
}

SYSTEM_RESERVED_OPCODES: dict[int, dict[str, str]] = {
    0x0237: {
        "opcode": "0x0237",
        "name": "FrameCodec::OP_HEARTBEAT",
        "stream_hash": "0x73DE",
        "direction": "BOTH",
        "source": "FrameCodec.java:L23",
    },
}


@dataclass(frozen=True)
class OpcodeEntry:
    opcode: int
    name: str
    direction: str
    status: str = ""
    note: str = ""
    line_no: int = 0


@dataclass(frozen=True)
class AuditViolation:
    code: str
    packet_name: str
    direction: str
    observed_opcode: str
    expected_opcode: str | None
    message: str
    prefix_omission_detected: bool = False
    canonical_name: str | None = None


@dataclass(frozen=True)
class OpcodeCatalog:
    source_path: str
    entries: tuple[OpcodeEntry, ...]
    by_direction_opcode: dict[tuple[str, int], tuple[OpcodeEntry, ...]]
    by_opcode: dict[int, tuple[OpcodeEntry, ...]]
    by_name: dict[str, OpcodeEntry]


def hash16(text: str) -> int:
    h = 0
    for ch in text:
        h = (ord(ch) % 31 + h * 31) % 64000000
    return h & 0xFFFF


def compute_opcode(fullname: str) -> int:
    md5_hex = hashlib.md5(fullname.encode("utf-8")).hexdigest().lower()
    return hash16(md5_hex)


def format_hex(opcode: int) -> str:
    return f"0x{opcode:04X}"


def parse_opcode_int(raw: str | int) -> int:
    value = raw if isinstance(raw, int) else int(str(raw).strip(), 0)
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"Opcode out of u16 range: {raw!r}")
    return value


def expected_direction_from_name(name: str) -> str | None:
    if "::ToServer::" in name or name.startswith("ToServer::"):
        return "C2S"
    if "::FromServer::" in name or name.startswith("FromServer::"):
        return "S2C"
    return None


def detect_prefix_omission(name: str, observed_opcode: int) -> tuple[bool, str | None, int | None]:
    if name.startswith(PROTOCOL_PREFIX):
        stripped = name[len(PROTOCOL_PREFIX):]
        if compute_opcode(stripped) == observed_opcode:
            return True, name, compute_opcode(name)
        return False, None, None
    canonical = PROTOCOL_PREFIX + name
    if compute_opcode(name) == observed_opcode:
        return True, canonical, compute_opcode(canonical)
    return False, canonical, compute_opcode(canonical)


def load_opcodes_csv(csv_path: str | Path) -> OpcodeCatalog:
    path = Path(csv_path)
    entries: list[OpcodeEntry] = []
    by_dir_op: dict[tuple[str, int], list[OpcodeEntry]] = defaultdict(list)
    by_op: dict[int, list[OpcodeEntry]] = defaultdict(list)
    by_name: dict[str, OpcodeEntry] = {}

    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        cols = [col.strip() for col in next(csv.reader([line]))]
        if len(cols) < 3:
            raise ValueError(f"{path}:{line_no}: expected at least 3 columns")
        entry = OpcodeEntry(
            opcode=parse_opcode_int(cols[0]),
            name=cols[1],
            direction=cols[2].upper(),
            status=cols[3] if len(cols) > 3 else "",
            note=cols[4] if len(cols) > 4 else "",
            line_no=line_no,
        )
        entries.append(entry)
        by_dir_op[(entry.direction, entry.opcode)].append(entry)
        by_op[entry.opcode].append(entry)
        by_name.setdefault(entry.name, entry)

    return OpcodeCatalog(
        source_path=str(path),
        entries=tuple(entries),
        by_direction_opcode={k: tuple(v) for k, v in by_dir_op.items()},
        by_opcode={k: tuple(v) for k, v in by_op.items()},
        by_name=by_name,
    )


def _check_entry_direction(entry: OpcodeEntry) -> list[AuditViolation]:
    expected_hex = format_hex(compute_opcode(entry.name))
    if entry.direction not in VALID_DIRECTIONS:
        return [AuditViolation(
            code="OPCODE_DIRECTION_REVERSAL",
            packet_name=entry.name,
            direction=entry.direction,
            observed_opcode=format_hex(entry.opcode),
            expected_opcode=expected_hex,
            message=f"Invalid direction {entry.direction!r} at line {entry.line_no}",
        )]
    inferred = expected_direction_from_name(entry.name)
    if inferred is not None and inferred != entry.direction:
        return [AuditViolation(
            code="OPCODE_DIRECTION_REVERSAL",
            packet_name=entry.name,
            direction=entry.direction,
            observed_opcode=format_hex(entry.opcode),
            expected_opcode=expected_hex,
            message=f"Direction mismatch: expected {inferred}, got {entry.direction}",
        )]
    return []


def _check_entry_formula(entry: OpcodeEntry) -> list[AuditViolation]:
    expected = compute_opcode(entry.name)
    omitted, canonical, canonical_op = detect_prefix_omission(entry.name, entry.opcode)
    if entry.opcode != expected:
        msg = f"Formula mismatch: expected {format_hex(expected)}, got {format_hex(entry.opcode)}"
        if omitted:
            msg += " (missing Apple::Protocol:: prefix detected)"
        return [AuditViolation(
            code="OPCODE_FORMULA_DRIFT",
            packet_name=entry.name,
            direction=entry.direction,
            observed_opcode=format_hex(entry.opcode),
            expected_opcode=format_hex(expected),
            message=msg,
            prefix_omission_detected=omitted,
            canonical_name=canonical,
        )]
    if not entry.name.startswith(PROTOCOL_PREFIX) and canonical_op is not None:
        return [AuditViolation(
            code="OPCODE_FORMULA_DRIFT",
            packet_name=entry.name,
            direction=entry.direction,
            observed_opcode=format_hex(entry.opcode),
            expected_opcode=format_hex(canonical_op),
            message=f"Missing Apple::Protocol:: prefix: {format_hex(entry.opcode)} vs {format_hex(canonical_op)}",
            prefix_omission_detected=True,
            canonical_name=canonical,
        )]
    return []


def _audit_collisions(
    catalog: OpcodeCatalog,
) -> tuple[list[dict[str, Any]], list[AuditViolation]]:
    known_groups: list[dict[str, Any]] = []
    violations: list[AuditViolation] = []

    for opcode, group in sorted(catalog.by_opcode.items()):
        if len(group) <= 1:
            continue
        pair_set = {(e.direction, e.name) for e in group}
        approved = KNOWN_HASH_COLLISIONS.get(opcode)
        has_dup = len(pair_set) != len(group)
        all_ok = all(compute_opcode(e.name) == e.opcode for e in group)
        if approved is not None and not has_dup and all_ok and pair_set.issubset(approved):
            dirs = {e.direction for e in group}
            kind = "same_direction" if len(dirs) == 1 else "cross_direction"
            known_groups.append({
                "opcode": format_hex(opcode),
                "kind": kind,
                "entries": [{"direction": e.direction, "name": e.name} for e in group],
            })
            continue
        for entry in group:
            if approved is not None and (entry.direction, entry.name) in approved and not has_dup:
                continue
            violations.append(AuditViolation(
                code="OPCODE_DUPLICATE_UNAPPROVED",
                packet_name=entry.name,
                direction=entry.direction,
                observed_opcode=format_hex(opcode),
                expected_opcode=format_hex(compute_opcode(entry.name)),
                message=f"Unapproved duplicate opcode {format_hex(opcode)} for {entry.name}",
            ))
    return known_groups, violations


def _verify_known_client_packet(
    name: str, direction: str, opcode: int, auth_entry: OpcodeEntry
) -> list[AuditViolation]:
    violations: list[AuditViolation] = []
    if direction != auth_entry.direction:
        violations.append(AuditViolation(
            code="OPCODE_DIRECTION_REVERSAL",
            packet_name=name,
            direction=direction,
            observed_opcode=format_hex(opcode),
            expected_opcode=format_hex(auth_entry.opcode),
            message=f"Direction reversed: expected {auth_entry.direction}, got {direction}",
            canonical_name=auth_entry.name,
        ))
    if opcode != auth_entry.opcode or name != auth_entry.name:
        omitted, canonical, _ = detect_prefix_omission(name, opcode)
        msg = f"Opcode drift: expected {format_hex(auth_entry.opcode)}, got {format_hex(opcode)}"
        if omitted:
            msg += " (Apple::Protocol:: prefix omitted)"
        violations.append(AuditViolation(
            code="OPCODE_FORMULA_DRIFT",
            packet_name=name,
            direction=direction,
            observed_opcode=format_hex(opcode),
            expected_opcode=format_hex(auth_entry.opcode),
            message=msg,
            prefix_omission_detected=omitted,
            canonical_name=canonical or auth_entry.name,
        ))
    return violations


def _check_single_client_packet(
    catalog: OpcodeCatalog, pkt: dict[str, Any]
) -> list[AuditViolation]:
    name = str(pkt["name"]).strip()
    direction = str(pkt["direction"]).strip().upper()
    opcode = parse_opcode_int(pkt["opcode"])

    if opcode in SYSTEM_RESERVED_OPCODES:
        return []

    auth_entry = catalog.by_name.get(name)
    if auth_entry is None and not name.startswith(PROTOCOL_PREFIX):
        auth_entry = catalog.by_name.get(PROTOCOL_PREFIX + name)
    if auth_entry is not None:
        return _verify_known_client_packet(name, direction, opcode, auth_entry)

    if opcode in catalog.by_opcode:
        return [AuditViolation(
            code="OPCODE_DUPLICATE_UNAPPROVED",
            packet_name=name,
            direction=direction,
            observed_opcode=format_hex(opcode),
            expected_opcode=format_hex(compute_opcode(name)),
            message=f"Client packet collides with authoritative opcode {format_hex(opcode)}",
        )]
    return [AuditViolation(
        code="OPCODE_SHADOW_UNREGISTERED",
        packet_name=name,
        direction=direction,
        observed_opcode=format_hex(opcode),
        expected_opcode=None,
        message=f"Unregistered shadow opcode {format_hex(opcode)} not in opcodes.csv or system reserved list",
    )]


def audit_client_packets(
    catalog: OpcodeCatalog, client_packets: list[dict[str, Any]]
) -> list[AuditViolation]:
    violations: list[AuditViolation] = []
    seen_by_opcode: dict[int, list[tuple[str, str]]] = defaultdict(list)

    for pkt in client_packets:
        violations.extend(_check_single_client_packet(catalog, pkt))
        opcode = parse_opcode_int(pkt["opcode"])
        if opcode not in SYSTEM_RESERVED_OPCODES:
            seen_by_opcode[opcode].append((str(pkt["direction"]).strip().upper(), str(pkt["name"]).strip()))

    for opcode, pairs in sorted(seen_by_opcode.items()):
        if len(pairs) <= 1:
            continue
        approved = KNOWN_HASH_COLLISIONS.get(opcode)
        unique_pairs = set(pairs)
        if approved is not None and len(unique_pairs) == len(pairs) and unique_pairs.issubset(approved):
            continue
        for direction, name in pairs:
            violations.append(AuditViolation(
                code="OPCODE_DUPLICATE_UNAPPROVED",
                packet_name=name,
                direction=direction,
                observed_opcode=format_hex(opcode),
                expected_opcode=format_hex(compute_opcode(name)),
                message=f"Duplicate client packet opcode {format_hex(opcode)} for {name}",
            ))
    return violations


def run_audit(
    csv_path: str | Path, client_packets: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    catalog = load_opcodes_csv(csv_path)
    violations: list[AuditViolation] = []
    formula_mismatch_count = 0

    for entry in catalog.entries:
        violations.extend(_check_entry_direction(entry))
        formula_errs = _check_entry_formula(entry)
        if formula_errs:
            formula_mismatch_count += 1
        violations.extend(formula_errs)

    known_groups, collision_violations = _audit_collisions(catalog)
    violations.extend(collision_violations)

    checked_client = len(client_packets) if client_packets else 0
    if client_packets:
        violations.extend(audit_client_packets(catalog, client_packets))

    same_dir = sum(1 for g in known_groups if g["kind"] == "same_direction")
    cross_dir = sum(1 for g in known_groups if g["kind"] == "cross_direction")
    return {
        "status": "PASS" if not violations else "FAIL",
        "opcode_audit": {
            "opcodes_csv": catalog.source_path,
            "total_entries": len(catalog.entries),
            "distinct_opcodes": len(catalog.by_opcode),
            "distinct_directed_opcodes": len(catalog.by_direction_opcode),
            "formula_verified_count": len(catalog.entries) - formula_mismatch_count,
            "formula_mismatch_count": formula_mismatch_count,
            "known_hash_collisions": {
                "total_groups": len(known_groups),
                "same_direction_count": same_dir,
                "cross_direction_count": cross_dir,
                "groups": known_groups,
            },
            "system_reserved_frames": list(SYSTEM_RESERVED_OPCODES.values()),
            "client_packets_checked": checked_client,
            "violations_count": len(violations),
            "violations": [asdict(v) for v in violations],
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bidirectional packet hook and opcode auditor.")
    parser.add_argument("--opcodes-csv", required=True, help="Path to authoritative opcodes.csv")
    parser.add_argument("--client-packets", help="Optional JSON file with client packet definitions")
    parser.add_argument("--json-out", help="Optional output path for JSON audit report")
    args = parser.parse_args(argv)

    client_packets = None
    if args.client_packets:
        client_packets = json.loads(Path(args.client_packets).read_text(encoding="utf-8"))

    report = run_audit(args.opcodes_csv, client_packets=client_packets)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")

    audit = report["opcode_audit"]
    print(
        f"[{report['status']}] entries={audit['total_entries']} "
        f"distinct={audit['distinct_opcodes']} "
        f"collisions={audit['known_hash_collisions']['total_groups']} "
        f"violations={audit['violations_count']}"
    )
    return 0 if audit["violations_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
