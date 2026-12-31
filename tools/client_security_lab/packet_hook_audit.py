# 【模块职责】只读静态审计客户端协议帧布局、跨语言偏移、线协议帧头尾与服务端 Opcode 映射一致性。
# 【上游入口与下游输出】接受仓库根目录与可选 opcodes.csv/服务端目录，输出 JSON 报告与退出码。
# 【线程模型与不变量】纯单线程无状态只读分析，零第三方依赖，不执行 Hook、注入或封包修改。
# 【安全修改指南】不得修改原版 6B 帧头、3B CRC16 尾、流哈希白名单或 hash16(md5) 公式。
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

AUTH_HEADER_LEN, AUTH_CRYPT_OFFSET, AUTH_HEARTBEAT_OP = 6, 4, 0x0237
AUTH_STREAM_HASHES = {0x55E0, 0x73DE, 0xFCAA}
AUTH_TRAILER_LEN, AUTH_CRC16_POLY = 3, 0x8005
AUTH_DUL1_MAGIC, AUTH_DLR1_MAGIC = 0x314C5544, 0x31524C44
PROTO_PREFIX = "Apple::Protocol::"

C_TYPE_SIZES = {
    "uint64_t": 8, "int64_t": 8, "double": 8, "uint32_t": 4, "int32_t": 4,
    "float": 4, "uint16_t": 2, "int16_t": 2, "uint8_t": 1, "int8_t": 1,
}

BUILTIN_SUFFIXES = (
    ("0x0002", "FromServer::PvpSystem::ChannelListResult", "S2C"),
    ("0x008D", "ToServer::QuestSystem::GiveUp", "C2S"),
    ("0x0138", "ToServer::QuestSystem::Complete", "C2S"),
    ("0x0462", "FromServer::SessionSystem::Ping", "S2C"),
    ("0x04B2", "ToServer::QuestSystem::Accept", "C2S"),
    ("0x04CE", "FromServer::PlayerManagementSystem::CreatePlayer", "S2C"),
    ("0x066D", "FromServer::InventorySystem::InvenItemMoveResult", "S2C"),
    ("0x07D5", "FromServer::StageSystem::CreatePlayer", "S2C"),
    ("0x0880", "ToServer::PvpSystem::RequestLeaveRoom", "C2S"),
    ("0x0A45", "ToServer::SessionSystem::Alive", "C2S"),
    ("0x0B3F", "FromServer::PvpSystem::JoinRoomResult", "S2C"),
    ("0x0C5D", "ToServer::StageSystem::LocalPlayerDead", "C2S"),
    ("0x0C66", "ToServer::InventorySystem::Move", "C2S"),
    ("0x0C69", "FromServer::StageSystem::CreateOtherPlayer", "S2C"),
)

COLLISION_SUFFIXES = (
    (0x06D8, "C2S", "ToServer::EventSystem::RequestPlayingAttendRoulette",
     "ToServer::FriendSystem::BestFriendRequestCancel"),
    (0x3DD6, "S2C", "FromServer::FriendSystem::BreakMentorAgreeRequest",
     "FromServer::PartySystem::SetLeader"),
    (0x4498, "C2S", "ToServer::CollectionSystem::UseSoulStone",
     "ToServer::MarketSystem::RequestProductList"),
    (0x498A, "S2C", "FromServer::CashShopSystem::RequestBillingFail",
     "FromServer::ShopSystem::SetSelectedSellItemsToFixedNpc"),
    (0x6E21, "S2C", "FromServer::PartySystem::CreatePartyResult",
     "FromServer::RaidSystem::RequestStartRaid"),
    (0x930F, "S2C", "FromServer::MarketSystem::RequestMyProductList",
     "FromServer::StageSystem::NotifyFailBuffIgnored"),
    (0xC843, "C2S", "ToServer::CashExchangeSystem::RequestBuyGoldInfo",
     "ToServer::ItemTransformSystem::ReforgeDice"),
    (0xD41F, "C2S", "ToServer::FriendSystem::SearchAccount",
     "ToServer::RankSystem::RequestVipRankList"),
    (0xE727, "S2C", "FromServer::InventorySystem::OpenItemPackageResult",
     "FromServer::RankSystem::ListWorldBossContribution"),
    (0xE7E5, "S2C", "FromServer::EventSystem::SendEventRewardFailed",
     "FromServer::EventSystem::SetEventInfoEnd"),
)

KNOWN_COLLISIONS = {
    (op, direction): frozenset({PROTO_PREFIX + first, PROTO_PREFIX + second})
    for op, direction, first, second in COLLISION_SUFFIXES
}

EXPECTED_DUEL_SPAN = (
    ("first_tick", 0, 8), ("last_tick", 8, 8), ("relative_from", 16, 24),
    ("relative_to", 40, 24), ("time", 64, 24), ("flags", 88, 4),
)


@dataclass(frozen=True)
class FieldSpec:
    name: str
    offset: int
    size: int
    type: str
    endian: str


@dataclass(frozen=True)
class PacketSpec:
    packet: str
    direction: str
    opcode: str
    total_bytes: int
    fields: list[FieldSpec]


@dataclass(frozen=True)
class AuditFinding:
    code: str
    packet: str
    field: str
    expected_offset: int
    actual_offset: int
    detail: str


def add_finding(
    findings: list[AuditFinding], code: str, packet: str,
    field: str, expected: int, actual: int, detail: str,
) -> None:
    findings.append(AuditFinding(code, packet, field, expected, actual, detail))


def calc_opcode(fullname: str) -> int:
    digest = hashlib.md5(fullname.encode("utf-8")).hexdigest()
    acc = 0
    for ch in digest:
        acc = (ord(ch) % 31 + acc * 31) % 64000000
    return acc & 0xFFFF


def parse_int(token: str) -> int:
    return int(token.strip(), 0)


def extract_enum_items(text: str, enum_name: str) -> list[str]:
    match = re.search(rf"enum\s+{enum_name}\s*\{{([^}}]+)\}}", text, re.S)
    if not match:
        return []
    items = []
    for part in match.group(1).split(","):
        cleaned = part.strip().split("=")[0].strip()
        if cleaned:
            items.append(cleaned)
    return items


def match_int(text: str, pattern: str, group: int = 1, flags: int = 0) -> int:
    matched = re.search(pattern, text, flags)
    return int(matched.group(group)) if matched else 0


def audit_arena_frame(
    repo_root: Path, findings: list[AuditFinding]
) -> tuple[PacketSpec, dict[str, int]]:
    text = (repo_root / "zenith/physics/arena_frame.hpp").read_text(encoding="utf-8")
    declared = match_int(text, r"constexpr\s+unsigned\s+frameBytes\s*=\s*(\d+)\s*;")
    counters = extract_enum_items(text, "Counter")
    fields_enum = extract_enum_items(text, "Field")
    if not re.search(r"value\s*>>\s*\(\s*8\s*\*\s*i\s*\)", text):
        add_finding(findings, "ENDIAN_MISMATCH", "DUL1_ArenaFrame", "put", 0, 0, "Snapshot::put 非小端")
    w_magic = match_int(text, r"put\(\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*\)", 2)
    w_tick = match_int(text, r"put\(\s*frame\.tick\s*,\s*(\d+)\s*\)")
    w_cnt = match_int(text, r"frame\.counts\s*\)\s*\{\s*put\([^,]+,\s*(\d+)\s*\)", 1, re.S)
    w_uid = match_int(text, r"put\(\s*value\.uid\s*,\s*(\d+)\s*\)")
    w_dbl = match_int(text, r"bits::copy<[^>]+>\(item\)\s*,\s*(\d+)\s*\)")
    w_st = match_int(text, r"value\.state\s*\)\s*\{\s*put\([^,]+,\s*(\d+)\s*\)", 1, re.S)
    actor_bytes = w_uid + 6 * w_dbl + len(fields_enum) * w_st
    counts_bytes = len(counters) * w_cnt
    off_tick, off_counts = w_magic, w_magic + w_tick
    off_left = off_counts + counts_bytes
    off_right = off_left + actor_bytes
    computed = off_right + actor_bytes
    event_idx = fields_enum.index("Event") if "Event" in fields_enum else -1
    check_arena_widths(declared, computed, w_magic, w_tick, off_left, off_right, findings)
    st_bytes = len(fields_enum) * w_st
    layout = [
        FieldSpec("magic", 0, w_magic, "u32", "little"),
        FieldSpec("tick", off_tick, w_tick, "u64", "little"),
        FieldSpec("counts", off_counts, counts_bytes, f"i32[{len(counters)}]", "little"),
        FieldSpec("left.uid", off_left, w_uid, "u64", "little"),
        FieldSpec("left.kinematics", off_left + w_uid, 6 * w_dbl, "f64[6]", "little"),
        FieldSpec("left.state", off_left + w_uid + 6 * w_dbl, st_bytes, f"i32[{len(fields_enum)}]", "little"),
        FieldSpec("right.uid", off_right, w_uid, "u64", "little"),
        FieldSpec("right.kinematics", off_right + w_uid, 6 * w_dbl, "f64[6]", "little"),
        FieldSpec("right.state", off_right + w_uid + 6 * w_dbl, st_bytes, f"i32[{len(fields_enum)}]", "little"),
    ]
    spec = PacketSpec("DUL1_ArenaFrame", "LOCAL", f"0x{AUTH_DUL1_MAGIC:08X}", computed, layout)
    meta = {
        "frame_bytes": computed, "tick": off_tick, "counts": off_counts,
        "left": off_left, "right": off_right, "actor_event": w_uid + 6 * w_dbl + event_idx * w_st,
    }
    return spec, meta


def check_arena_widths(
    declared: int, computed: int, w_magic: int, w_tick: int,
    off_left: int, off_right: int, findings: list[AuditFinding],
) -> None:
    if w_magic != 4:
        add_finding(findings, "FIELD_TRUNCATION", "DUL1_ArenaFrame", "magic", 4, w_magic, "magic 宽度非 4B")
    if w_tick != 8:
        add_finding(findings, "FIELD_TRUNCATION", "DUL1_ArenaFrame", "tick", 8, w_tick, "tick 宽度非 8B")
    if declared != 304 or computed != declared:
        msg = f"声明={declared} 实算={computed}"
        add_finding(findings, "FRAME_SIZE_MISMATCH", "DUL1_ArenaFrame", "frameBytes", 304, computed, msg)
    if off_left != 48:
        add_finding(findings, "OFFSET_DRIFT", "DUL1_ArenaFrame", "left", 48, off_left, "left 起始偏移漂移")
    if off_right != 176:
        add_finding(findings, "OFFSET_DRIFT", "DUL1_ArenaFrame", "right", 176, off_right, "right 起始偏移漂移")


def audit_duel_packet(
    repo_root: Path, arena_meta: dict[str, int], findings: list[AuditFinding]
) -> PacketSpec:
    text = (repo_root / "zenith/physics/duel_packet.hpp").read_text(encoding="utf-8")
    hdr_bytes = match_int(text, r"constexpr\s+unsigned\s+header\s*=\s*(\d+)\s*;")
    rec_bytes = match_int(text, r"constexpr\s+unsigned\s+record\s*=\s*(\d+)\s*;")
    m_mk = re.search(r"constexpr\s+unsigned\s+marker\s*=\s*(0x[0-9a-fA-F]+)\s*;", text)
    marker = parse_int(m_mk.group(1)) if m_mk else 0
    if hdr_bytes != 32 or rec_bytes != 20 or marker != AUTH_DLR1_MAGIC:
        add_finding(findings, "HEADER_LENGTH_MISMATCH", "DLR1_ClipHeader", "header", 32, hdr_bytes, "DLR1 异常")
    checks = (
        ("tick", r"wide\(\s*data\s*\+\s*(\d+)\s*\)", arena_meta["tick"]),
        ("counts", r"load\(\s*data\s*\+\s*(\d+)\s*\+\s*i\s*\*\s*4\s*\)", arena_meta["counts"]),
        ("left", r"actor\(\s*data\s*\+\s*(\d+)\s*,\s*out\.left\s*\)", arena_meta["left"]),
        ("right", r"actor\(\s*data\s*\+\s*(\d+)\s*,\s*out\.right\s*\)", arena_meta["right"]),
    )
    for field_name, pattern, expected in checks:
        matched = re.search(pattern, text)
        actual = int(matched.group(1)) if matched else -1
        if actual != expected:
            add_finding(findings, "OFFSET_DRIFT", "DUL1_ArenaFrame", field_name, expected, actual, "解码偏移漂移")
    names = ("marker", "bytes", "last", "count", "base", "history", "warm", "checksum")
    dlr_fields = [FieldSpec(name, idx * 4, 4, "u32", "little") for idx, name in enumerate(names)]
    return PacketSpec("DLR1_ClipHeader", "LOCAL", f"0x{AUTH_DLR1_MAGIC:08X}", hdr_bytes, dlr_fields)


def audit_touch_duel(repo_root: Path, arena_meta: dict[str, int], findings: list[AuditFinding]) -> None:
    rel = "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java"
    text = (repo_root / rel).read_text(encoding="utf-8")
    orders = re.findall(r"ByteOrder\.(LITTLE_ENDIAN|BIG_ENDIAN)", text)
    if not orders or any(item != "LITTLE_ENDIAN" for item in orders):
        add_finding(findings, "ENDIAN_MISMATCH", "DUL1_ArenaFrame", "ByteOrder", 0, 0, f"Java 端序异常: {orders}")
    java_checks = (
        ("actor.event", r"getInt\(\s*start\s*\+\s*(\d+)\s*\)", arena_meta["actor_event"]),
        ("left", r"first\.acknowledge\(\s*state\s*,\s*offset\s*\+\s*(\d+)\s*\)", arena_meta["left"]),
        ("right", r"second\.acknowledge\(\s*state\s*,\s*offset\s*\+\s*(\d+)\s*\)", arena_meta["right"]),
    )
    for field_name, pattern, expected in java_checks:
        matched = re.search(pattern, text)
        actual = int(matched.group(1)) if matched else -1
        if actual != expected:
            add_finding(findings, "CROSS_LANG_OFFSET_DRIFT", "DUL1_ArenaFrame",
                        field_name, expected, actual, "TouchDuel.java 跨语言偏移漂移")


def audit_zenith_exports(repo_root: Path, findings: list[AuditFinding]) -> PacketSpec:
    text = (repo_root / "engine_physics_next/zenith_exports.h").read_text(encoding="utf-8")
    match = re.search(r"typedef\s+struct\s+KpuDuelSpan\s*\{([^}]+)\}\s*KpuDuelSpan\s*;", text, re.S)
    body = match.group(1) if match else ""
    parsed: list[FieldSpec] = []
    offset, max_align = 0, 1
    for raw_line in body.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        fmatch = re.match(r"([a-zA-Z0-9_]+)\s+([a-zA-Z0-9_]+)(?:\[(\d+)\])?\s*;", line)
        if not fmatch:
            continue
        ctype, fname, arr_len = fmatch.group(1), fmatch.group(2), fmatch.group(3)
        elem = C_TYPE_SIZES.get(ctype, 0)
        count = int(arr_len) if arr_len else 1
        max_align = max(max_align, elem)
        aligned = (offset + elem - 1) // elem * elem if elem else offset
        if aligned != offset:
            msg = f"检测到 {aligned - offset}B 结构体填充"
            add_finding(findings, "STRUCT_PADDING_DRIFT", "KpuDuelSpan", fname, offset, aligned, msg)
        ftype = f"{ctype}[{count}]" if arr_len else ctype
        parsed.append(FieldSpec(fname, aligned, elem * count, ftype, "little"))
        offset = aligned + elem * count
    total = (offset + max_align - 1) // max_align * max_align if offset else 0
    check_duel_span_fields(parsed, total, findings)
    return PacketSpec("KpuDuelSpan", "ABI", "0x0000", total, parsed)


def check_duel_span_fields(parsed: list[FieldSpec], total: int, findings: list[AuditFinding]) -> None:
    by_name = {item.name: item for item in parsed}
    expected_names = {row[0] for row in EXPECTED_DUEL_SPAN}
    for item in parsed:
        if item.name not in expected_names:
            msg = f"意外新增填充字段 {item.name} ({item.size}B)"
            add_finding(findings, "STRUCT_PADDING_DRIFT", "KpuDuelSpan", item.name, 88, item.offset, msg)
    for fname, exp_off, exp_size in EXPECTED_DUEL_SPAN:
        actual = by_name.get(fname)
        if actual is None:
            add_finding(findings, "FIELD_TRUNCATION", "KpuDuelSpan", fname, exp_off, -1, "结构体缺失字段")
        elif actual.offset != exp_off or actual.size != exp_size:
            msg = f"偏移或尺寸漂移 size={actual.size}"
            add_finding(findings, "STRUCT_PADDING_DRIFT", "KpuDuelSpan", fname, exp_off, actual.offset, msg)
    if total != 96:
        add_finding(findings, "STRUCT_PADDING_DRIFT", "KpuDuelSpan", "sizeof", 96, total, f"总长漂移: {total}")


def audit_wire_contract(server_root: Path | None, findings: list[AuditFinding]) -> list[PacketSpec]:
    hdr_len, crypt_off, heartbeat = AUTH_HEADER_LEN, AUTH_CRYPT_OFFSET, AUTH_HEARTBEAT_OP
    stream_hashes, trailer_len, crc_poly = set(AUTH_STREAM_HASHES), AUTH_TRAILER_LEN, AUTH_CRC16_POLY
    if server_root is not None:
        base = server_root / "server-source/src/main/java/org/jfzr/protocol"
        hdr_len, crypt_off, heartbeat, stream_hashes = parse_frame_codec(base / "FrameCodec.java")
        trailer_len, crc_poly = parse_native_envelope(base / "NativeRequestEnvelope.java")
    if hdr_len != AUTH_HEADER_LEN or crypt_off != AUTH_CRYPT_OFFSET:
        msg = f"帧头长度或加密偏移异常 crypt={crypt_off}"
        add_finding(findings, "HEADER_LENGTH_MISMATCH", "FrameCodec_Header", "HEADER_LEN", 6, hdr_len, msg)
    if stream_hashes != AUTH_STREAM_HASHES:
        msg = f"流哈希集合漂移: {sorted(hex(v) for v in stream_hashes)}"
        add_finding(findings, "ILLEGAL_STREAM_HASH", "FrameCodec_Header", "stream_hash", 2, 2, msg)
    if heartbeat != AUTH_HEARTBEAT_OP:
        msg = f"心跳号漂移: 0x{heartbeat:04X}"
        add_finding(findings, "SHADOW_OPCODE", "FrameCodec_Header", "OP_HEARTBEAT", 4, 4, msg)
    if trailer_len != AUTH_TRAILER_LEN or crc_poly != AUTH_CRC16_POLY:
        msg = f"CRC16 尾长或多项式异常 poly=0x{crc_poly:04X}"
        add_finding(
            findings, "TRAILER_LENGTH_MISMATCH", "NativeRequestEnvelope_Trailer",
            "crc16_0x8005", AUTH_TRAILER_LEN, trailer_len, msg,
        )
    header_spec = PacketSpec(
        "FrameCodec_Header", "BIDIR", f"0x{heartbeat:04X}", hdr_len,
        [FieldSpec("total_length", 0, 2, "u16", "little"),
         FieldSpec("stream_hash", 2, 2, "u16", "little"),
         FieldSpec("opcode", 4, 2, "u16", "little")],
    )
    trailer_spec = PacketSpec(
        "NativeRequestEnvelope_Trailer", "C2S", "0x0000", trailer_len,
        [FieldSpec("seq", 0, 1, "u8", "none"), FieldSpec("crc16_0x8005", 1, 2, "u16", "big")],
    )
    return [header_spec, trailer_spec]


def parse_frame_codec(path: Path) -> tuple[int, int, int, set[int]]:
    text = path.read_text(encoding="utf-8")

    def read_const(name: str) -> int:
        matched = re.search(rf"{name}\s*=\s*(0x[0-9a-fA-F]+|\d+)\s*;", text)
        return parse_int(matched.group(1)) if matched else -1

    hashes = {read_const("HASH_NETSTREAM"), read_const("HASH_COMPRESSED"), read_const("HASH_ADDITIONAL")}
    return read_const("HEADER_LEN"), read_const("CRYPT_OFFSET"), read_const("OP_HEARTBEAT"), hashes


def parse_native_envelope(path: Path) -> tuple[int, int]:
    text = path.read_text(encoding="utf-8")
    m_tr = re.search(r"TRAILER_BYTES\s*=\s*(\d+)\s*;", text)
    m_poly = re.search(r"\?\s*(0x[0-9a-fA-F]+)\s*:\s*0", text)
    trailer = int(m_tr.group(1)) if m_tr else -1
    poly = parse_int(m_poly.group(1)) if m_poly else -1
    return trailer, poly


def load_opcodes(csv_arg: str | None) -> tuple[list[tuple[str, str, str, str]], str]:
    if not csv_arg or csv_arg == "builtin":
        rows = [(op, PROTO_PREFIX + sfx, dr, "formula-verified") for op, sfx, dr in BUILTIN_SUFFIXES]
        return rows, "builtin"
    rows = []
    with Path(csv_arg).open(encoding="utf-8", newline="") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = next(csv.reader([stripped]))
            if len(parts) >= 4:
                rows.append((parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip()))
    return rows, str(csv_arg)


def audit_opcodes(
    rows: list[tuple[str, str, str, str]], observed: list[int], findings: list[AuditFinding]
) -> int:
    seen_by_key: dict[tuple[int, str], list[str]] = {}
    registered_ops: set[int] = {AUTH_HEARTBEAT_OP}
    for hex_code, fullname, direction, status in rows:
        op_val = parse_int(hex_code)
        registered_ops.add(op_val)
        check_single_opcode(op_val, fullname, direction, status, findings)
        seen_by_key.setdefault((op_val, direction), []).append(fullname)
    for (op_val, direction), names in seen_by_key.items():
        if len(names) <= 1:
            continue
        allowed = KNOWN_COLLISIONS.get((op_val, direction))
        if allowed is None or len(set(names)) != len(names) or frozenset(names) != allowed:
            msg = f"未授权重复 Opcode 0x{op_val:04X} ({direction})"
            add_finding(findings, "DUPLICATE_OPCODE", names[-1], "opcode", 4, 4, msg)
    for obs in observed:
        if obs not in registered_ops:
            msg = f"未登记影子 Opcode 0x{obs:04X}"
            add_finding(findings, "SHADOW_OPCODE", f"Unregistered_0x{obs:04X}", "opcode", 4, 4, msg)
    return len(rows)


def check_single_opcode(
    op_val: int, fullname: str, direction: str, status: str, findings: list[AuditFinding]
) -> None:
    is_to = "::ToServer::" in fullname
    is_from = "::FromServer::" in fullname
    if not fullname.startswith(PROTO_PREFIX) or (not is_to and not is_from) or status != "formula-verified":
        msg = f"非官方命名或未校验影子 Opcode: status={status}"
        add_finding(findings, "SHADOW_OPCODE", fullname, "opcode", 4, 4, msg)
        return
    expected_dir = "C2S" if is_to else "S2C"
    if direction != expected_dir:
        msg = f"期望 {expected_dir} 实测 {direction}"
        add_finding(findings, "DIRECTION_REVERSED", fullname, "direction", 4, 4, msg)
    expected_op = calc_opcode(fullname)
    if op_val != expected_op:
        msg = f"期望 0x{expected_op:04X} 实测 0x{op_val:04X}"
        add_finding(findings, "HASH_FORMULA_MISMATCH", fullname, "opcode", 4, 4, msg)


def run_audit(
    repo_root: Path, opcodes_csv: str | None = None,
    server_root: Path | None = None, observed_opcodes: list[int] | None = None,
) -> dict:
    findings: list[AuditFinding] = []
    arena_spec, arena_meta = audit_arena_frame(repo_root, findings)
    dlr_spec = audit_duel_packet(repo_root, arena_meta, findings)
    audit_touch_duel(repo_root, arena_meta, findings)
    span_spec = audit_zenith_exports(repo_root, findings)
    wire_specs = audit_wire_contract(server_root, findings)
    rows, source = load_opcodes(opcodes_csv)
    opcode_count = audit_opcodes(rows, observed_opcodes or [], findings)
    packets = [arena_spec, dlr_spec, span_spec] + wire_specs
    summary = {
        "packets_audited": len(packets), "opcodes_audited": opcode_count,
        "finding_count": len(findings), "opcode_source": source,
    }
    return {
        "passed": len(findings) == 0, "summary": summary,
        "packets": [asdict(item) for item in packets],
        "findings": [asdict(item) for item in findings],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JFZR 洁净室双向协议偏移与 Opcode 审计器")
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--opcodes-csv", type=str, default="builtin")
    parser.add_argument("--server-root", type=Path, default=None)
    parser.add_argument("--observed-opcodes", type=str, default="")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    observed = [parse_int(tok) for tok in args.observed_opcodes.split(",") if tok.strip()]
    report = run_audit(args.repo_root, args.opcodes_csv, args.server_root, observed)
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
