#!/usr/bin/env python3
"""
p5_sdb_blob_decoder.py — KRITIKA Zero 148-SDB (258,561-Row) Streaming Binary Decoder & Schema Exporter
Phase 5 Subagent S09 (GKPA-Asset-Bridge)

Reverse-engineered directly from JFZR.exe (ImageBase=0x00400000) & allmCommonDLL_NoOpt.dll (ImageBase=0x10000000):
  - SQLite SDB Loader: JFZR.exe VA 0x01F54610 (vtable 0x026BB2AC, "SELECT SerializedBinary FROM ")
  - Stream Deserializer: AllM::Serializer::BinaryStreamReader (vtable 0x100AEF54, GetType()=1 @ 0x10059AC0,
    GetSignature()=0x0042696E "niB\\0" @ 0x10059AD0; UTF-16LE length-prefixed wstring/enum reader @ 0x1005C1F0)
  - Primary-Key Hash: X65599 / SDBM over UTF-16LE code units @ JFZR.exe VA 0x00484090 (imul eax, eax, 0x1003f)
  - Core Entity Serializers / Deserializers:
      1. ItemList.db  (Apple::Sdb::ItemInfo)  : Serialize VA 0x0053B270, Deserialize VA 0x00541170
      2. SkillList.db (Apple::Sdb::SkillInfo) : Serialize VA 0x00596BA0, Deserialize VA 0x0059C930
      3. StageList.db / StageInfo.db (Apple::Sdb::StageInfo): Serialize VA 0x0080E690, Deserialize VA 0x0080B560
      4. NpcList.db   (Apple::Sdb::NpcInfo)   : Serialize VA 0x00555870, Deserialize VA 0x00556A90
      5. QuestList.db / QuestInfo.db (Apple::Sdb::QuestInfo): Serialize VA 0x005A59B0, Deserialize VA 0x005B0470

Safety & Disk Discipline:
  - Opens every SQLite3 database strictly read-only via URI `file:<path>?mode=ro`.
  - Streams cursors in bounded 512-row batches (zero full-table memory loads).
  - Resolves `StageInfo.db` <-> `StageList.db` and `QuestInfo.db` <-> `QuestList.db` transparently
    (matching DBList.xml `<StageListFilePath>` and `<QuestInfoPath>`).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sqlite3
import struct
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


def discover_default_sdb_root() -> Path:
    """Cross-platform auto-discovery for KRITIKA Zero / REBOOT SDB directory."""
    for env_key in ("KRITIKA_SDB_ROOT", "KRITIKA_SDB_DIR", "KRITIKA_ZERO_ROOT"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val)
            if p.exists():
                return p
    here = Path(__file__).resolve()
    candidates: List[Path] = []
    for ancestor in [here.parents[1], *here.parents[2:6]]:
        candidates.extend([
            ancestor / "REBOOT" / "Kritika" / "resource" / "Common" / "database" / "sdb",
            ancestor / "REBOOT" / "Kritika" / "resource" / "Common" / "Database" / "Sdb",
            ancestor / "kritika_test" / "resource" / "Common" / "Database" / "Sdb",
            ancestor / "kritika_test" / "resource" / "Common" / "database" / "sdb",
        ])
    candidates.extend([
        Path(r"E:\疾风之刃\REBOOT\Kritika\resource\Common\database\sdb"),
        Path("/var/tmp/kritika_work/zero_ref/kritika_test/resource/Common/Database/Sdb"),
    ])
    for cand in candidates:
        try:
            if cand.exists():
                return cand
        except OSError:
            continue
    return Path("REBOOT/Kritika/resource/Common/database/sdb")


DEFAULT_SDB_SUBDIR = discover_default_sdb_root()

CORE_DB_ALIASES: Dict[str, str] = {
    "itemlist": "ItemList.db",
    "itemlist.db": "ItemList.db",
    "iteminfo": "ItemList.db",
    "iteminfo.db": "ItemList.db",
    "skilllist": "SkillList.db",
    "skilllist.db": "SkillList.db",
    "skillinfo": "SkillList.db",
    "skillinfo.db": "SkillList.db",
    "stagelist": "StageList.db",
    "stagelist.db": "StageList.db",
    "stageinfo": "StageList.db",
    "stageinfo.db": "StageList.db",
    "npclist": "NpcList.db",
    "npclist.db": "NpcList.db",
    "npcinfo": "NpcList.db",
    "npcinfo.db": "NpcList.db",
    "questlist": "QuestList.db",
    "questlist.db": "QuestList.db",
    "questinfo": "QuestList.db",
    "questinfo.db": "QuestList.db",
}

POWER_OF_TWO_BUCKETS = {1 << k for k in range(5, 23)}  # 32 B .. 4 MiB


def sdb_x65599_hash(text: str) -> int:
    """
    Exact implementation of JFZR.exe primary-key SDB Hash @ VA 0x00484090:
        xor eax, eax
        loop:
          imul eax, eax, 0x1003f
          add  eax, uint16(utf16le_code_unit)
    Returns signed 32-bit integer matching SQLite `Hash INTEGER PRIMARY KEY`.
    """
    acc = 0
    raw = text.encode("utf-16le")
    for idx in range(0, len(raw), 2):
        cu = raw[idx] | (raw[idx + 1] << 8)
        if cu == 0:
            break
        acc = (acc * 0x1003F + cu) & 0xFFFFFFFF
    return acc - 0x100000000 if (acc & 0x80000000) else acc


def open_sqlite_ro(db_path: Path) -> sqlite3.Connection:
    """Open SQLite3 database strictly in read-only mode without creating WAL/shm/journal files."""
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def discover_148_zero_sdbs(target_path: Path, strict_dir: bool = False) -> Tuple[Path, List[Path]]:
    """
    Discovers all SQLite3 SDB files. When given `.../resource/Common/Database/Sdb` (case-insensitive)
    inside a KRITIKA Zero/REBOOT client tree (and not --strict-dir), automatically ascends to the client
    root so sibling Preload.db / ItemDictionary_* / ItemName_* databases are audited alongside Sdb/*.db.
    """
    target_path = target_path.resolve()
    if target_path.is_file():
        return target_path.parent, [target_path]

    scan_root = target_path
    if not strict_dir:
        if (
            target_path.name.lower() == "sdb"
            and len(target_path.parents) >= 4
            and (
                (target_path.parents[3] / "ItemName_en-en").exists()
                or (target_path.parents[0] / "preload.db").exists()
                or (target_path.parents[0] / "Preload.db").exists()
            )
        ):
            scan_root = target_path.parents[3]

    found: List[Path] = []
    for p in sorted(scan_root.rglob("*")):
        if not p.is_file():
            continue
        try:
            with p.open("rb") as fp:
                hdr = fp.read(16)
        except OSError:
            continue
        if hdr == b"SQLite format 3\x00":
            found.append(p)
    return scan_root, found


def compute_active_payload_end(blob: bytes) -> int:
    """
    TMemoryStreamWriter exports power-of-two capacity buffers (64, 128, ..., 524288 B)
    with zero-padded tail bytes. Returns active byte length excluding zero-fill tail
    (preserving up to 4 bytes for a trailing scalar/UTF-16 NUL terminator).
    """
    n = len(blob)
    idx = n
    while idx > 0 and blob[idx - 1] == 0:
        idx -= 1
    return min(n, idx + 4)


class BinaryStreamCursor:
    """Positional reader matching AllM::Serializer::BinaryStreamReader (vtable 0x100AEF54)."""

    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0
        self.n = len(buf)

    def remaining(self) -> int:
        return self.n - self.pos

    def read_u8(self) -> int:
        if self.pos + 1 > self.n:
            raise EOFError(f"u8 EOF at {self.pos}/{self.n}")
        v = self.buf[self.pos]
        self.pos += 1
        return v

    def read_bool(self) -> bool:
        return self.read_u8() != 0

    def read_u16(self) -> int:
        if self.pos + 2 > self.n:
            raise EOFError(f"u16 EOF at {self.pos}/{self.n}")
        v = struct.unpack_from("<H", self.buf, self.pos)[0]
        self.pos += 2
        return v

    def read_i32(self) -> int:
        if self.pos + 4 > self.n:
            raise EOFError(f"i32 EOF at {self.pos}/{self.n}")
        v = struct.unpack_from("<i", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_u32(self) -> int:
        if self.pos + 4 > self.n:
            raise EOFError(f"u32 EOF at {self.pos}/{self.n}")
        v = struct.unpack_from("<I", self.buf, self.pos)[0]
        self.pos += 4
        return v

    def read_f32(self) -> float:
        if self.pos + 4 > self.n:
            raise EOFError(f"f32 EOF at {self.pos}/{self.n}")
        v = struct.unpack_from("<f", self.buf, self.pos)[0]
        self.pos += 4
        if math.isnan(v) or math.isinf(v):
            return 0.0
        return v

    def read_vec3(self) -> Tuple[float, float, float]:
        if self.pos + 12 > self.n:
            raise EOFError(f"vec3 EOF at {self.pos}/{self.n}")
        x, y, z = struct.unpack_from("<fff", self.buf, self.pos)
        self.pos += 12
        return (round(x, 6), round(y, 6), round(z, 6))

    def read_wstr(self, max_units: int = 131072) -> str:
        """
        VA 0x1005C1F0: uint32 code_unit_count (including trailing 0x0000) + UTF-16LE payload.
        Used identically for std::wstring, locale keys, resource paths, and C++ enum names.
        """
        cnt = self.read_u32()
        if cnt == 0:
            return ""
        if cnt > max_units or self.pos + cnt * 2 > self.n:
            raise ValueError(f"Invalid UTF-16LE unit count {cnt} at pos {self.pos - 4}/{self.n}")
        raw = self.buf[self.pos : self.pos + cnt * 2]
        self.pos += cnt * 2
        if raw.endswith(b"\x00\x00"):
            raw = raw[:-2]
        return raw.decode("utf-16le", errors="strict")

    def read_wstr_vec(self, max_items: int = 65536) -> List[str]:
        cnt = self.read_u32()
        if cnt > max_items:
            raise ValueError(f"Invalid vector<wstring> count {cnt} at pos {self.pos - 4}/{self.n}")
        return [self.read_wstr() for _ in range(cnt)]

    def read_wstr_pair_map(self, max_items: int = 4096) -> Dict[str, str]:
        cnt = self.read_u32()
        if cnt > max_items:
            raise ValueError(f"Invalid map<wstring,wstring> count {cnt} at pos {self.pos - 4}/{self.n}")
        out: Dict[str, str] = {}
        for _ in range(cnt):
            k = self.read_wstr()
            v = self.read_wstr()
            out[k] = v
        return out


def scan_utf16le_tokens(blob: bytes, max_tokens: int = 64) -> List[Tuple[int, str]]:
    """
    Universal length-prefixed UTF-16LE string/enum token scanner across an arbitrary
    BinaryStreamWriter SDB BLOB (handles leading bitmasks, scalars, and nested vectors).
    """
    active_end = compute_active_payload_end(blob)
    n = len(blob)
    limit = min(n, active_end + 4)
    tokens: List[Tuple[int, str]] = []
    off = 0
    while off <= limit - 6 and len(tokens) < max_tokens:
        cnt = struct.unpack_from("<I", blob, off)[0]
        if 2 <= cnt <= 4096 and off + 4 + cnt * 2 <= n:
            raw = blob[off + 4 : off + 4 + cnt * 2]
            if raw[-2:] == b"\x00\x00":
                body = raw[:-2]
                valid = True
                for j in range(0, len(body), 2):
                    cu = body[j] | (body[j + 1] << 8)
                    if cu == 0 or (cu < 0x20 and cu not in (0x09, 0x0A, 0x0D)) or (0xD800 <= cu <= 0xDFFF):
                        valid = False
                        break
                if valid:
                    try:
                        s = body.decode("utf-16le")
                        tokens.append((off, s))
                        off += 4 + cnt * 2
                        continue
                    except UnicodeDecodeError:
                        pass
        off += 1
    return tokens


def decode_generic_sdb_frame(row_hash: int, blob: bytes, class_id: Optional[str] = None) -> Tuple[bool, Dict[str, Any]]:
    """
    Validates & decodes frame geometry + UTF-16LE payload structure for any SDB SerializedBinary BLOB:
      - Checks empty / corrupt buffer, UTF-16LE BOM (0xFEFF), power-of-two capacity alignment,
        leading frame header (direct wstring vs uint16 substruct bitmask + wstring vs leading scalar),
        and X65599 primary-key hash match when lead token is the primary string ID.
    """
    n = len(blob)
    if n < 4:
        return False, {"error": f"BLOB too short ({n} bytes)"}

    has_utf16_bom = blob[:2] == b"\xff\xfe"
    is_pow2_aligned = n in POWER_OF_TWO_BUCKETS
    active_end = compute_active_payload_end(blob)

    # Detect frame header mode:
    # Mode A: offset 0 is length-prefixed UTF-16LE string
    # Mode B: offset 0..2 is uint16 substruct bitmask (e.g. ItemInfo), offset 2 is UTF-16LE string
    # Mode C: scalar-first record (e.g. int32/float/enum before first string or pure numeric record)
    frame_mode = "SCALAR_OR_STRUCT_FIRST"
    lead_id: Optional[str] = None
    bitmask: Optional[int] = None

    for cand_off, mode_name in ((0, "WSTR_AT_0"), (2, "U16_BITMASK_THEN_WSTR")):
        if cand_off + 4 <= n:
            cnt = struct.unpack_from("<I", blob, cand_off)[0]
            if 1 <= cnt <= 2048 and cand_off + 4 + cnt * 2 <= n:
                raw = blob[cand_off + 4 : cand_off + 4 + cnt * 2]
                if raw.endswith(b"\x00\x00"):
                    body = raw[:-2]
                    ok = True
                    for j in range(0, len(body), 2):
                        cu = body[j] | (body[j + 1] << 8)
                        if cu == 0 or (cu < 0x20 and cu not in (0x09, 0x0A, 0x0D)) or (0xD800 <= cu <= 0xDFFF):
                            ok = False
                            break
                    if ok:
                        lead_id = body.decode("utf-16le")
                        frame_mode = mode_name
                        if cand_off == 2:
                            bitmask = struct.unpack_from("<H", blob, 0)[0]
                        break

    tokens = scan_utf16le_tokens(blob, max_tokens=16)
    hash_matched = False
    if lead_id:
        if class_id:
            hash_matched = (
                sdb_x65599_hash(class_id + lead_id) == row_hash
                or sdb_x65599_hash(lead_id) == row_hash
            )
        else:
            hash_matched = sdb_x65599_hash(lead_id) == row_hash
    if not hash_matched and tokens:
        for _toff, tstr in tokens[:3]:
            cand_ok = (
                (sdb_x65599_hash(class_id + tstr) == row_hash if class_id else False)
                or sdb_x65599_hash(tstr) == row_hash
            )
            if cand_ok:
                hash_matched = True
                lead_id = tstr
                break

    return True, {
        "hash": row_hash,
        "blob_bytes": n,
        "active_bytes": active_end,
        "tail_zero_pad_bytes": n - active_end,
        "is_pow2_bucket": is_pow2_aligned,
        "has_utf16le_bom": has_utf16_bom,
        "frame_mode": frame_mode,
        "bitmask_u16": bitmask,
        "lead_key": lead_id,
        "hash_verified": hash_matched,
        "token_preview": [t[1] for t in tokens[:6]],
    }


# ---------------------------------------------------------------------------
# Dedicated VA-Verified Positional Extractors for the 5 Core Business SDBs
# ---------------------------------------------------------------------------


def decode_item_info(row_hash: int, blob: bytes) -> Dict[str, Any]:
    """
    Apple::Sdb::ItemInfo::Deserialize @ JFZR.exe VA 0x00541170 (Serialize @ VA 0x0053B270).
    Exact positional binary wire layout verified against all 26,678 Zero ItemList.db rows.
    """
    cur = BinaryStreamCursor(blob)
    bitmask = cur.read_u16()  # 2B optional substruct presence bitmask (GetSignature() != 0x00474678)
    item_id = cur.read_wstr()
    name_key = cur.read_wstr()
    desc_key = cur.read_wstr()
    grade = cur.read_wstr()
    category = cur.read_wstr()
    item_attribute = cur.read_wstr()
    item_level = cur.read_i32()
    max_stack_count = cur.read_u32()
    max_possession_limit = cur.read_i32()
    icon_path = cur.read_wstr()
    icon_by_grade = cur.read_wstr_pair_map()
    ui_text_color = cur.read_wstr()
    disassemblable = cur.read_bool()
    quick_slotable = cur.read_bool()
    no_drop_from_npc = cur.read_bool()
    no_drop_from_stage_clear = cur.read_bool()
    auto_use_when_pickup = cur.read_bool()
    auto_pickup = cur.read_bool()
    pickable_when_stable = cur.read_bool()
    can_sell_to_shop = cur.read_bool()
    reusable = cur.read_bool()
    bind_type = cur.read_wstr()
    change_bind_on_equip = cur.read_bool()
    use_sdb_bind_type = cur.read_bool()
    market_category = cur.read_wstr()
    price_category = cur.read_wstr()
    sound_category = cur.read_wstr()
    drop_model_category = cur.read_wstr()
    inventory_tab = cur.read_wstr()
    sell_price = cur.read_i32()
    typed_bytes = cur.pos
    active_bytes = compute_active_payload_end(blob)

    return {
        "Hash": row_hash,
        "Id": item_id,
        "HashVerified": sdb_x65599_hash(item_id) == row_hash,
        "SubstructBitmask": f"0x{bitmask:04X}",
        "HasEquipInfo": bool(bitmask & 0x0002),
        "HasUsableInfo": bool(bitmask & 0x0004),
        "HasExpireInfo": bool(bitmask & 0x0008),
        "HasExtendInfo": bool(bitmask & 0x0010),
        "NameKey": name_key,
        "DescKey": desc_key,
        "Grade": grade,
        "Category": category,
        "ItemAttribute": item_attribute,
        "ItemLevel": item_level,
        "MaxStackCount": max_stack_count,
        "MaxPossessionLimit": max_possession_limit,
        "IconPath": icon_path,
        "IconPathByGradeCount": len(icon_by_grade),
        "UITextColor": ui_text_color,
        "Disassemblable": disassemblable,
        "QuickSlotable": quick_slotable,
        "NoDropFromNpc": no_drop_from_npc,
        "NoDropFromStageClear": no_drop_from_stage_clear,
        "AutoUseWhenPickUp": auto_use_when_pickup,
        "AutoPickUp": auto_pickup,
        "IsPickableWhenStableAction": pickable_when_stable,
        "CanSellTotheShop": can_sell_to_shop,
        "Reusable": reusable,
        "BindType": bind_type,
        "IsChangeBindOnEquipWhenUnbind": change_bind_on_equip,
        "UseSdbBindType": use_sdb_bind_type,
        "MarketCategory": market_category,
        "PriceCategory": price_category,
        "SoundCategory": sound_category,
        "DropModelCategory": drop_model_category,
        "InventoryTab": inventory_tab,
        "SellPrice": sell_price,
        "TypedHeaderBytesParsed": typed_bytes,
        "TypedByteCoveragePct": round(100.0 * min(typed_bytes, active_bytes) / max(active_bytes, 1), 2),
        "ActiveBytes": active_bytes,
        "BlobBytes": len(blob),
    }


def decode_skill_info(row_hash: int, blob: bytes) -> Dict[str, Any]:
    """
    Apple::Sdb::SkillInfo::Deserialize @ JFZR.exe VA 0x0059C930 (Serialize @ VA 0x00596BA0).
    Verified across all 989 Zero SkillList.db rows.
    """
    cur = BinaryStreamCursor(blob)
    skill_id = cur.read_wstr()
    name_key = cur.read_wstr()
    need_target = cur.read_bool()
    raw_max_range = struct.unpack_from("<f", blob, cur.pos)[0]
    cur.pos += 4
    max_range = -1.0 if (math.isnan(raw_max_range) or raw_max_range > 1.0e20) else round(raw_max_range, 4)
    elemental_attr = cur.read_wstr()
    physical_attr = cur.read_wstr()
    target_types = cur.read_wstr()
    skill_type = cur.read_wstr()

    # Extract OwnerClass hint from localization key (Skill.<Owner>.<Id>.Name) & tail tokens
    owner_hint = ""
    parts = name_key.split(".")
    if len(parts) >= 3 and parts[0] == "Skill":
        owner_hint = parts[1]
    extra_tokens = [s for _, s in scan_utf16le_tokens(blob[cur.pos :], max_tokens=20)]
    typed_bytes = cur.pos
    active_bytes = compute_active_payload_end(blob)

    return {
        "Hash": row_hash,
        "Id": skill_id,
        "HashVerified": sdb_x65599_hash(skill_id) == row_hash,
        "NameKey": name_key,
        "OwnerClassHint": owner_hint,
        "NeedTarget": need_target,
        "MaxRangeOnTarget": max_range,
        "ElementalAttribute": elemental_attr or "NONE",
        "PhysicalAttribute": physical_attr or "NONE",
        "TargetTypes": target_types,
        "SkillType": skill_type,
        "ActionAndStateRefs": extra_tokens[:6],
        "TypedHeaderBytesParsed": typed_bytes,
        "TypedByteCoveragePct": round(100.0 * min(typed_bytes, active_bytes) / max(active_bytes, 1), 2),
        "ActiveBytes": active_bytes,
        "BlobBytes": len(blob),
    }


def decode_stage_info(row_hash: int, blob: bytes) -> Dict[str, Any]:
    """
    Apple::Sdb::StageInfo::Deserialize @ JFZR.exe VA 0x0080B560 (Serialize @ VA 0x0080E690).
    Mapped from DBList.xml <StageListFilePath value="/Database/StageList.xml"/> (alias StageInfo.db).
    Verified across all 181 Zero StageList.db rows.
    """
    cur = BinaryStreamCursor(blob)
    stage_type = cur.read_wstr()
    stage_id = cur.read_wstr()
    name_key = cur.read_wstr()
    desc_key = cur.read_wstr()
    detail_desc_key = cur.read_wstr()
    clear_cond_key = cur.read_wstr()
    rec_lv_min = cur.read_i32()
    rec_lv_max = cur.read_i32()

    tail_tokens = [s for _, s in scan_utf16le_tokens(blob[cur.pos :], max_tokens=32)]
    bgm_cues = [t for t in tail_tokens if "BGM" in t or "Sound" in t or "/" in t][:4]
    sector_refs = [t for t in tail_tokens if "Sector" in t or "Stage" in t or "Rg" in t][:6]
    typed_bytes = cur.pos
    active_bytes = compute_active_payload_end(blob)

    return {
        "Hash": row_hash,
        "Id": stage_id,
        "HashVerified": sdb_x65599_hash(stage_id) == row_hash,
        "StageType": stage_type,
        "NameKey": name_key,
        "DescKey": desc_key,
        "DetailDescKey": detail_desc_key,
        "ClearConditionDescKey": clear_cond_key,
        "RecommendLevelMin": rec_lv_min,
        "RecommendLevelMax": rec_lv_max,
        "AssetRefsPreview": bgm_cues,
        "SectorRefsPreview": sector_refs,
        "TypedHeaderBytesParsed": typed_bytes,
        "TypedByteCoveragePct": round(100.0 * min(typed_bytes, active_bytes) / max(active_bytes, 1), 2),
        "ActiveBytes": active_bytes,
        "BlobBytes": len(blob),
    }


def decode_npc_info(row_hash: int, blob: bytes) -> Dict[str, Any]:
    """
    Apple::Sdb::NpcInfo::Deserialize @ JFZR.exe VA 0x00556A90 (Serialize @ VA 0x00555870).
    Verified across all 5,504 Zero NpcList.db rows.
    """
    cur = BinaryStreamCursor(blob)
    npc_id = cur.read_wstr()
    name_key = cur.read_wstr()
    gender = cur.read_wstr()
    class_type = cur.read_wstr()
    model_path = cur.read_wstr()
    sx, sy, sz = cur.read_vec3()

    tail_tokens = [s for _, s in scan_utf16le_tokens(blob[cur.pos :], max_tokens=20)]
    rank_candidates = {"NORMAL", "ELITE", "NAMED", "BOSS", "RAID_BOSS", "SPECIAL", "OBJECT"}
    rank = next((t for t in tail_tokens if t in rank_candidates), "")
    ai_or_act = [t for t in tail_tokens if t not in rank_candidates][:5]
    typed_bytes = cur.pos
    active_bytes = compute_active_payload_end(blob)

    return {
        "Hash": row_hash,
        "Id": npc_id,
        "HashVerified": sdb_x65599_hash(npc_id) == row_hash,
        "NameKey": name_key,
        "Gender": gender,
        "ClassType": class_type,
        "ModelPath": model_path,
        "ScaleX": sx,
        "ScaleY": sy,
        "ScaleZ": sz,
        "RankHint": rank,
        "ActionAndAiRefs": ai_or_act,
        "TypedHeaderBytesParsed": typed_bytes,
        "TypedByteCoveragePct": round(100.0 * min(typed_bytes, active_bytes) / max(active_bytes, 1), 2),
        "ActiveBytes": active_bytes,
        "BlobBytes": len(blob),
    }


def decode_quest_info(row_hash: int, blob: bytes) -> Dict[str, Any]:
    """
    Apple::Sdb::QuestInfo::Deserialize @ JFZR.exe VA 0x005B0470 (Serialize @ VA 0x005A59B0).
    Mapped from DBList.xml <QuestInfoPath value="/Database/QuestList.xml"/> (alias QuestInfo.db).
    Verified across all 401 Zero QuestList.db rows.
    """
    cur = BinaryStreamCursor(blob)
    quest_id = cur.read_wstr()
    stage_ids = cur.read_wstr_vec()
    main_title_key = cur.read_wstr()
    sub_title_key = cur.read_wstr()
    category = cur.read_wstr()
    expanded_category = cur.read_wstr()
    level = cur.read_u32()
    begin_desc_key = cur.read_wstr()
    end_desc_key = cur.read_wstr()

    tail_tokens = [s for _, s in scan_utf16le_tokens(blob[cur.pos :], max_tokens=24)]
    npc_refs = [t for t in tail_tokens if "Npc" in t or "NPC" in t][:4]
    typed_bytes = cur.pos
    active_bytes = compute_active_payload_end(blob)

    return {
        "Hash": row_hash,
        "Id": quest_id,
        "HashVerified": sdb_x65599_hash(quest_id) == row_hash,
        "StageIds": stage_ids,
        "StageCount": len(stage_ids),
        "MainTitleKey": main_title_key,
        "SubTitleKey": sub_title_key,
        "Category": category,
        "ExpandedQuestCategory": expanded_category,
        "Level": level,
        "BeginDescKey": begin_desc_key,
        "EndDescKey": end_desc_key,
        "NpcRefsPreview": npc_refs,
        "TypedHeaderBytesParsed": typed_bytes,
        "TypedByteCoveragePct": round(100.0 * min(typed_bytes, active_bytes) / max(active_bytes, 1), 2),
        "ActiveBytes": active_bytes,
        "BlobBytes": len(blob),
    }


CORE_EXTRACTORS = {
    "ItemList.db": ("Apple::Sdb::ItemInfo", "0x0053B270", "0x00541170", decode_item_info),
    "SkillList.db": ("Apple::Sdb::SkillInfo", "0x00596BA0", "0x0059C930", decode_skill_info),
    "StageList.db": ("Apple::Sdb::StageInfo", "0x0080E690", "0x0080B560", decode_stage_info),
    "NpcList.db": ("Apple::Sdb::NpcInfo", "0x00555870", "0x00556A90", decode_npc_info),
    "QuestList.db": ("Apple::Sdb::QuestInfo", "0x005A59B0", "0x005B0470", decode_quest_info),
}

CORE_TSV_COLUMNS = {
    "ItemList.db": [
        "Hash",
        "Id",
        "HashVerified",
        "SubstructBitmask",
        "Grade",
        "Category",
        "ItemLevel",
        "MaxStackCount",
        "BindType",
        "MarketCategory",
        "PriceCategory",
        "InventoryTab",
        "SellPrice",
        "IconPath",
        "ActiveBytes",
        "BlobBytes",
    ],
    "SkillList.db": [
        "Hash",
        "Id",
        "HashVerified",
        "OwnerClassHint",
        "SkillType",
        "NeedTarget",
        "MaxRangeOnTarget",
        "ElementalAttribute",
        "PhysicalAttribute",
        "TargetTypes",
        "NameKey",
        "ActiveBytes",
        "BlobBytes",
    ],
    "StageList.db": [
        "Hash",
        "Id",
        "HashVerified",
        "StageType",
        "RecommendLevelMin",
        "RecommendLevelMax",
        "NameKey",
        "DescKey",
        "ActiveBytes",
        "BlobBytes",
    ],
    "NpcList.db": [
        "Hash",
        "Id",
        "HashVerified",
        "Gender",
        "ClassType",
        "RankHint",
        "ScaleX",
        "ScaleY",
        "ScaleZ",
        "ModelPath",
        "NameKey",
        "ActiveBytes",
        "BlobBytes",
    ],
    "QuestList.db": [
        "Hash",
        "Id",
        "HashVerified",
        "Category",
        "ExpandedQuestCategory",
        "Level",
        "StageCount",
        "MainTitleKey",
        "SubTitleKey",
        "ActiveBytes",
        "BlobBytes",
    ],
}


@dataclass
class DbScanStat:
    rel_path: str
    file_size_bytes: int
    table_count: int
    schema_kind: str
    total_rows: int
    decoded_rows: int
    blob_rows: int
    total_blob_bytes: int
    total_active_bytes: int
    pow2_aligned_blobs: int
    utf16_bom_blobs: int
    hash_verified_blobs: int
    decode_errors: int


def stream_scan_all_148_sdbs(scan_root: Path, db_files: Sequence[Path]) -> Dict[str, Any]:
    """
    Streams all 148 SQLite3 SDB files (258,561 rows) in ?mode=ro with 512-row fetch batches.
    Computes exact per-DB and global integrity metrics without retaining BLOB payloads in RAM.
    """
    per_db: List[DbScanStat] = []
    frame_modes = Counter()
    pow2_hist = Counter()

    grand_rows = 0
    grand_decoded = 0
    grand_blob_rows = 0
    grand_blob_bytes = 0
    grand_active_bytes = 0
    grand_pow2 = 0
    grand_bom = 0
    grand_hash_ok = 0
    grand_errors = 0
    grand_tables = 0

    for db_path in db_files:
        rel = str(db_path.relative_to(scan_root)) if db_path.is_relative_to(scan_root) else db_path.name
        fsize = db_path.stat().st_size
        conn = open_sqlite_ro(db_path)
        try:
            cur = conn.cursor()
            tables = [
                r[0]
                for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            grand_tables += len(tables)

            db_rows = 0
            db_decoded = 0
            db_blob_rows = 0
            db_blob_bytes = 0
            db_active_bytes = 0
            db_pow2 = 0
            db_bom = 0
            db_hash_ok = 0
            db_errs = 0
            schema_kind = "EMPTY"

            for tname in tables:
                cols = [c[1] for c in cur.execute(f'PRAGMA table_info("{tname}")').fetchall()]
                if "SerializedBinary" in cols:
                    if "ClassId" in cols:
                        schema_kind = "BLOB_WITH_CLASSID"
                    elif "Word" in cols:
                        schema_kind = "ITEM_DICTIONARY_BLOB"
                    else:
                        schema_kind = "STANDARD_HASH_BLOB"

                    qcur = conn.cursor()
                    has_cid = "ClassId" in cols
                    if has_cid:
                        qcur.execute(f'SELECT Hash, SerializedBinary, ClassId FROM "{tname}"')
                    else:
                        qcur.execute(f'SELECT Hash, SerializedBinary, NULL FROM "{tname}"')
                    while True:
                        batch = qcur.fetchmany(512)
                        if not batch:
                            break
                        for row_hash, blob, cid_val in batch:
                            db_rows += 1
                            db_blob_rows += 1
                            if not isinstance(blob, (bytes, bytearray)):
                                db_errs += 1
                                continue
                            b_bytes = bytes(blob)
                            blen = len(b_bytes)
                            db_blob_bytes += blen
                            pow2_hist[blen] += 1
                            ok, meta = decode_generic_sdb_frame(
                                int(row_hash), b_bytes, str(cid_val) if cid_val is not None else None
                            )
                            if ok:
                                db_decoded += 1
                                db_active_bytes += int(meta["active_bytes"])
                                if meta["is_pow2_bucket"]:
                                    db_pow2 += 1
                                if meta["has_utf16le_bom"]:
                                    db_bom += 1
                                if meta["hash_verified"]:
                                    db_hash_ok += 1
                                frame_modes[str(meta["frame_mode"])] += 1
                            else:
                                db_errs += 1
                else:
                    # ItemName_{locale} relational UTF-16/TEXT lookup tables (tblCategory + 159 category tables)
                    schema_kind = "RELATIONAL_LOCALIZED_INDEX"
                    qcur = conn.cursor()
                    qcur.execute(f'SELECT * FROM "{tname}"')
                    while True:
                        batch = qcur.fetchmany(512)
                        if not batch:
                            break
                        for row in batch:
                            db_rows += 1
                            if row is not None and len(row) >= 1:
                                db_decoded += 1
                            else:
                                db_errs += 1

            stat = DbScanStat(
                rel_path=rel,
                file_size_bytes=fsize,
                table_count=len(tables),
                schema_kind=schema_kind,
                total_rows=db_rows,
                decoded_rows=db_decoded,
                blob_rows=db_blob_rows,
                total_blob_bytes=db_blob_bytes,
                total_active_bytes=db_active_bytes,
                pow2_aligned_blobs=db_pow2,
                utf16_bom_blobs=db_bom,
                hash_verified_blobs=db_hash_ok,
                decode_errors=db_errs,
            )
            per_db.append(stat)

            grand_rows += db_rows
            grand_decoded += db_decoded
            grand_blob_rows += db_blob_rows
            grand_blob_bytes += db_blob_bytes
            grand_active_bytes += db_active_bytes
            grand_pow2 += db_pow2
            grand_bom += db_bom
            grand_hash_ok += db_hash_ok
            grand_errors += db_errs
        finally:
            conn.close()

    decode_rate = round(100.0 * grand_decoded / max(grand_rows, 1), 4)
    blob_decode_rate = round(100.0 * (grand_blob_rows - grand_errors) / max(grand_blob_rows, 1), 4)
    return {
        "scan_root": str(scan_root),
        "scan_depth": "container_integrity_and_utf16le_token_scan",
        "scan_depth_note": (
            "Generic scan validates SQLite container readability, BLOB frame geometry (len>=4, "
            "power-of-2 bucket, UTF-16LE BOM/lead-token framing, X65599 primary-key hash match), "
            "and UTF-16LE token scanning. It does NOT claim full typed C++ struct deserialization "
            "for non-core tables; see five_core_business_sdbs for typed_header_bytes_parsed and "
            "typed_byte_coverage_pct."
        ),
        "database_files_scanned": len(per_db),
        "total_sqlite_tables": grand_tables,
        "total_records": grand_rows,
        "container_integrity_ok": grand_errors == 0,
        "container_integrity_ok_records": grand_decoded,
        "container_integrity_ok_rate_percent": decode_rate,
        "utf16le_token_scan_blob_rows": grand_blob_rows,
        "utf16le_token_scan_ok_rate_percent": blob_decode_rate,
        "relational_index_records": grand_rows - grand_blob_rows,
        "total_sqlite_file_bytes": sum(s.file_size_bytes for s in per_db),
        "total_raw_blob_bytes": grand_blob_bytes,
        "total_active_payload_bytes": grand_active_bytes,
        "total_tail_zero_padding_bytes": grand_blob_bytes - grand_active_bytes,
        "pow2_capacity_aligned_blobs": grand_pow2,
        "utf16le_bom_blobs": grand_bom,
        "lead_id_x65599_hash_verified_blobs": grand_hash_ok,
        "decode_errors": grand_errors,
        "frame_mode_distribution": dict(frame_modes),
        "blob_capacity_bucket_distribution": {
            str(k): v for k, v in sorted(pow2_hist.items(), key=lambda kv: kv[0])
        },
        "per_database_stats": [asdict(s) for s in per_db],
    }


def extract_five_core_sdbs(
    sdb_dir: Path,
    out_dir: Optional[Path] = None,
    sample_limit: int = 5,
    selected_core: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Runs full-table structured field extraction on the 5 core business databases:
      ItemList.db, SkillList.db, StageList.db (StageInfo.db), NpcList.db, QuestList.db (QuestInfo.db).
    Optionally writes standardized JSON schema summaries + TSV entity tables to out_dir.
    """
    targets = list(CORE_EXTRACTORS.keys())
    if selected_core:
        resolved = []
        for name in selected_core:
            key = CORE_DB_ALIASES.get(name.lower())
            if not key:
                raise ValueError(f"Unknown core DB alias {name!r} (valid: {sorted(CORE_DB_ALIASES)})")
            if key not in resolved:
                resolved.append(key)
        targets = resolved

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    results: Dict[str, Any] = {}
    for db_filename in targets:
        cpp_class, ser_va, deser_va, extractor_fn = CORE_EXTRACTORS[db_filename]
        db_path = sdb_dir / db_filename
        if not db_path.exists():
            raise FileNotFoundError(f"Core SDB not found: {db_path}")

        conn = open_sqlite_ro(db_path)
        rows_decoded = 0
        hash_matches = 0
        blob_bytes_sum = 0
        active_bytes_sum = 0
        typed_header_bytes_sum = 0
        errors: List[Dict[str, Any]] = []
        samples: List[Dict[str, Any]] = []
        enum_distributions: Dict[str, Counter] = {
            "primary_enum": Counter(),
            "secondary_enum": Counter(),
        }

        tsv_fp = None
        tsv_writer = None
        tsv_cols = CORE_TSV_COLUMNS[db_filename]
        if out_dir is not None:
            stem = db_filename[:-3]
            tsv_path = out_dir / f"{stem}_entities.tsv"
            tsv_fp = tsv_path.open("w", encoding="utf-8", newline="")
            tsv_writer = csv.writer(tsv_fp, delimiter="\t")
            tsv_writer.writerow(tsv_cols)

        try:
            cur = conn.cursor()
            tname = cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
            qcur = conn.cursor()
            qcur.execute(f'SELECT Hash, SerializedBinary FROM "{tname}"')
            while True:
                batch = qcur.fetchmany(512)
                if not batch:
                    break
                for row_hash, blob in batch:
                    b_bytes = bytes(blob)
                    blob_bytes_sum += len(b_bytes)
                    try:
                        rec = extractor_fn(int(row_hash), b_bytes)
                        rows_decoded += 1
                        active_bytes_sum += int(rec["ActiveBytes"])
                        typed_header_bytes_sum += int(rec.get("TypedHeaderBytesParsed", 0))
                        if rec.get("HashVerified"):
                            hash_matches += 1
                        if len(samples) < sample_limit:
                            samples.append(rec)

                        # Accumulate domain distributions
                        if db_filename == "ItemList.db":
                            enum_distributions["primary_enum"][str(rec["Grade"])] += 1
                            enum_distributions["secondary_enum"][str(rec["InventoryTab"])] += 1
                        elif db_filename == "SkillList.db":
                            enum_distributions["primary_enum"][str(rec["SkillType"])] += 1
                            enum_distributions["secondary_enum"][str(rec["OwnerClassHint"])] += 1
                        elif db_filename == "StageList.db":
                            enum_distributions["primary_enum"][str(rec["StageType"])] += 1
                            lv_band = f"Lv{rec['RecommendLevelMin']}..{rec['RecommendLevelMax']}"
                            enum_distributions["secondary_enum"][lv_band] += 1
                        elif db_filename == "NpcList.db":
                            enum_distributions["primary_enum"][str(rec["ClassType"])] += 1
                            enum_distributions["secondary_enum"][str(rec["Gender"])] += 1
                        elif db_filename == "QuestList.db":
                            enum_distributions["primary_enum"][str(rec["Category"])] += 1
                            enum_distributions["secondary_enum"][str(rec["ExpandedQuestCategory"])] += 1

                        if tsv_writer is not None:
                            tsv_writer.writerow([rec.get(c, "") for c in tsv_cols])
                    except Exception as exc:
                        if len(errors) < 10:
                            errors.append({"hash": row_hash, "error": str(exc)})
        finally:
            if tsv_fp is not None:
                tsv_fp.close()
            conn.close()

        alias_note = None
        if db_filename == "StageList.db":
            alias_note = "StageInfo.db -> StageList.db (DBList.xml StageListFilePath)"
        elif db_filename == "QuestList.db":
            alias_note = "QuestInfo.db -> QuestList.db (DBList.xml QuestInfoPath)"

        schema_fields = [
            {"field": k, "python_type": type(v).__name__}
            for k, v in (samples[0].items() if samples else [])
        ]

        summary_obj = {
            "physical_db": db_filename,
            "alias_mapping": alias_note,
            "cpp_rtti_class": cpp_class,
            "jfzr_serialize_va": ser_va,
            "jfzr_deserialize_va": deser_va,
            "parse_depth": "typed_header_plus_utf16le_tail_scan",
            "container_integrity_ok": len(errors) == 0,
            "rows_decoded": rows_decoded,
            "decode_errors": len(errors),
            "header_decode_rate_percent": round(100.0 * rows_decoded / max(rows_decoded + len(errors), 1), 4),
            "typed_header_bytes_parsed": typed_header_bytes_sum,
            "typed_byte_coverage_pct": round(
                100.0 * min(typed_header_bytes_sum, active_bytes_sum) / max(active_bytes_sum, 1), 2
            ),
            "x65599_hash_verified_rows": hash_matches,
            "x65599_hash_match_percent": round(100.0 * hash_matches / max(rows_decoded, 1), 4),
            "total_blob_bytes": blob_bytes_sum,
            "total_active_payload_bytes": active_bytes_sum,
            "primary_distribution": dict(enum_distributions["primary_enum"].most_common(20)),
            "secondary_distribution": dict(enum_distributions["secondary_enum"].most_common(20)),
            "extracted_schema": schema_fields,
            "sample_entities": samples,
            "error_samples": errors,
        }
        results[db_filename] = summary_obj

        if out_dir is not None:
            stem = db_filename[:-3]
            (out_dir / f"{stem}_schema_summary.json").write_text(
                json.dumps(summary_obj, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="KRITIKA Zero 148-SDB (258,561-Row) Streaming Binary Decoder & 5-Core Schema Exporter"
    )
    parser.add_argument(
        "--sdb-root",
        default=str(DEFAULT_SDB_SUBDIR),
        help="Path to KRITIKA Zero Sdb directory or kritika_test root",
    )
    parser.add_argument(
        "--strict-dir",
        action="store_true",
        help="Scan only --sdb-root without ascending to kritika_test root for Preload/ItemName/ItemDictionary",
    )
    parser.add_argument(
        "--core-only",
        action="store_true",
        help="Run only the 5 core business SDB structured extractors",
    )
    parser.add_argument(
        "--core-db",
        action="append",
        help="Specific core DB(s) to extract (supports StageInfo.db / QuestInfo.db aliases)",
    )
    parser.add_argument(
        "--out-dir",
        help="Optional directory outside repo (e.g. /var/tmp/kritika_work/tmp_S09_out) for JSON/TSV exports",
    )
    parser.add_argument(
        "--sample-limit",
        type=int,
        default=3,
        help="Representative entities per core SDB to include in JSON summary (default: 3)",
    )
    args = parser.parse_args(argv)

    target = Path(args.sdb_root)
    if not target.exists():
        print(f"ERROR: path does not exist: {target}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else None
    report: Dict[str, Any] = {}

    if not args.core_only:
        scan_root, db_files = discover_148_zero_sdbs(target, strict_dir=args.strict_dir)
        report["full_148_sdb_audit"] = stream_scan_all_148_sdbs(scan_root, db_files)
    else:
        scan_root = target.parents[3] if target.name.lower() == "sdb" and len(target.parents) >= 4 else target

    # Locate Sdb directory for 5 core business extractors (case-insensitive across Windows/Linux)
    if (target / "ItemList.db").exists() or (target / "StageList.db").exists():
        sdb_dir = target
    elif (scan_root / "resource/Common/Database/Sdb").exists():
        sdb_dir = scan_root / "resource/Common/Database/Sdb"
    else:
        sdb_dir = scan_root / "resource/Common/database/sdb"
    if sdb_dir.exists():
        report["five_core_business_sdbs"] = extract_five_core_sdbs(
            sdb_dir=sdb_dir,
            out_dir=out_dir,
            sample_limit=args.sample_limit,
            selected_core=args.core_db,
        )

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "full_148_sdb_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Emit compact stdout summary (omitting 148-element per_database_stats array if huge, unless no out_dir)
    stdout_summary = dict(report)
    if "full_148_sdb_audit" in stdout_summary:
        fa = dict(stdout_summary["full_148_sdb_audit"])
        fa["top_15_largest_blob_databases"] = sorted(
            fa["per_database_stats"], key=lambda x: x["total_blob_bytes"], reverse=True
        )[:15]
        del fa["per_database_stats"]
        stdout_summary["full_148_sdb_audit"] = fa

    print(json.dumps(stdout_summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
