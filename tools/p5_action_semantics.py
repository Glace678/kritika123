#!/usr/bin/env python3
"""P5 Action Semantics Classifier & Frame-Rate Independent Combat Feel Rules Engine.

Classifies all 32 player action tables (Action/Player/*.xml, 3,130 actions) and
Monster/Boss action tables (1,920 NPC/Boss files, 105,703 actions) into five exact
mechanical archetypes WITHOUT filename/action-name regex guessing:
  - light_combo      (轻连段)
  - heavy_breaker    (重击破甲)
  - launcher_aerial  (浮空追击)
  - iframe_dodge     (无敌闪避取消)
  - ex_ultimate      (觉醒/EX 终结技)

Data sources (strictly read-only):
  1. Direct UTF-16LE / UTF-8 XML parsing under Resource/Common/Database/
     (ActionList.xml, ActionCommandGroup.xml, Skill/*.xml, Skill/SkillTooltip/*.xml,
     NpcList/02_EliteNpc..05_BossNpc/*.xml, ToughnessGaugeInfo.xml, and any physical
     Action/Player/*.xml present on disk).
  2. Authoritative SDB AST tables in jfzr.db (file:...?mode=ro) and KRITIKA Zero SDB
     ActionList.db / ActionCommandList.db / SkillList.db (file:...?mode=ro).

Supports deterministic rule generation (`generate`), idempotent overlay build (`build`),
UTF-16LE byte-span preserving installation (`apply`), lossless SHA-256 verified
restoration (`rollback`), and end-to-end verification (`verify`).
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any
from xml.parsers import expat
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent


def _discover_first(candidates: list[Path], want_dir: bool) -> Path:
    for cand in candidates:
        if (cand.is_dir() if want_dir else cand.is_file()):
            return cand
    return candidates[-1]


def _default_roots() -> tuple[Path, Path, Path]:
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    env_res = os.environ.get("KRITIKA_RESOURCE_DIR")
    env_db = os.environ.get("KRITIKA_DB_PATH")
    env_sdb = os.environ.get("KRITIKA_SDB_DIR")
    bases = [REPO_ROOT, REPO_ROOT.parent]
    if len(REPO_ROOT.parents) > 2:
        bases.append(REPO_ROOT.parents[2])
    bases.append(Path(r"E:\疾风之刃"))

    res_cands: list[Path] = []
    if env_res:
        res_cands.append(Path(env_res))
    if env_root:
        res_cands.append(Path(env_root) / "Resource")
    for b in bases:
        res_cands.append(b / "Resource")

    db_cands: list[Path] = []
    if env_db:
        db_cands.append(Path(env_db))
    if env_root:
        db_cands.append(Path(env_root) / "kritika_test" / "ser" / "data" / "jfzr.db")
    for b in bases:
        db_cands.append(b / "kritika_test" / "ser" / "data" / "jfzr.db")

    sdb_cands: list[Path] = []
    if env_sdb:
        sdb_cands.append(Path(env_sdb))
    if env_root:
        sdb_cands.append(Path(env_root) / "REBOOT" / "Kritika" / "resource" / "Common" / "database" / "sdb")
    for b in bases:
        sdb_cands.append(b / "REBOOT" / "Kritika" / "resource" / "Common" / "database" / "sdb")

    return (
        _discover_first(res_cands, want_dir=True),
        _discover_first(db_cands, want_dir=False),
        _discover_first(sdb_cands, want_dir=True),
    )


def sqlite_ro_uri(db_path: Path) -> str:
    return db_path.resolve().as_uri() + "?mode=ro"


DEFAULT_RESOURCE, DEFAULT_DB, DEFAULT_SDB_DIR = _default_roots()
DEFAULT_RULES_OUT = REPO_ROOT / "config/p5-action-combat-rules.json"

ARCHETYPES = (
    "light_combo",
    "heavy_breaker",
    "launcher_aerial",
    "iframe_dodge",
    "ex_ultimate",
)

DIFFICULTIES = ("NORMAL", "CHALLENGE", "MASTER", "HELL", "HERO")

LAUNCH_ATK_TYPES = frozenset(
    {
        "RISE",
        "BOUNDDOWN",
        "BOUNDROTATIONDOWN_Y",
        "BOUNDROTATIONDOWN_X",
        "BOUNDROTATIONDOWN_RANDOM",
        "BOUNDNORMAL",
        "BOUNDDOWNFAST",
        "ROTATIONDOWN_Y",
        "ROTATIONDOWN_X",
        "ROTATIONDOWN_RANDOM",
        "ROTATIONDOWN_X_ONLYAIR",
        "PVPJUMP",
        "DownAir",
        "BOUNDNORMAL_LEFT",
        "BOUNDNORMAL_RIGHT",
    }
)

HEAVY_ATK_TYPES = frozenset(
    {
        "DOWN",
        "NPC_DOWN",
        "NPC_STRONG",
        "ROLLINGDOWN",
        "DOWNFAST",
        "FASTDOWN",
        "SLOWDOWN",
    }
)

CATEGORY_PROFILES: dict[str, dict[str, Any]] = {
    "light_combo": {
        "hitstop_ms": {
            "base_ms": 26.0,
            "cap_ms": 34.0,
            "retrigger_cooldown_ms": 55.0,
            "min_play_speed": 0.06,
        },
        "dash_cancel_window": {
            "open_ratio": 0.58,
            "min_after_last_hitbox_ms": 25.0,
            "max_advance_ms": 45.0,
            "input_buffer_ms": 120.0,
            "command": "Dash",
            "next_action": "FastRun",
        },
        "hitstun_ms": {
            "ground_ms": 280.0,
            "aerial_ms": 340.0,
            "decay_per_hit_rate": 0.06,
            "min_floor_ms": 110.0,
        },
    },
    "heavy_breaker": {
        "hitstop_ms": {
            "base_ms": 52.0,
            "cap_ms": 66.0,
            "retrigger_cooldown_ms": 65.0,
            "min_play_speed": 0.05,
        },
        "dash_cancel_window": {
            "open_ratio": 0.68,
            "min_after_last_hitbox_ms": 35.0,
            "max_advance_ms": 40.0,
            "input_buffer_ms": 135.0,
            "command": "Dash",
            "next_action": "FastRun",
        },
        "hitstun_ms": {
            "ground_ms": 480.0,
            "aerial_ms": 520.0,
            "decay_per_hit_rate": 0.08,
            "min_floor_ms": 160.0,
            "toughness_break_bonus_rate": 1.35,
        },
    },
    "launcher_aerial": {
        "hitstop_ms": {
            "base_ms": 40.0,
            "cap_ms": 50.0,
            "retrigger_cooldown_ms": 60.0,
            "min_play_speed": 0.05,
        },
        "dash_cancel_window": {
            "open_ratio": 0.62,
            "min_after_last_hitbox_ms": 30.0,
            "max_advance_ms": 40.0,
            "input_buffer_ms": 130.0,
            "command": "Dash",
            "next_action": "FastRun",
        },
        "hitstun_ms": {
            "ground_ms": 420.0,
            "aerial_ms": 560.0,
            "decay_per_hit_rate": 0.07,
            "min_floor_ms": 140.0,
            "gravity_scale_base": 1.0,
            "gravity_accel_per_aerial_hit": 0.14,
            "max_gravity_scale": 2.4,
            "landing_protection_iframe_ms": 320.0,
        },
    },
    "iframe_dodge": {
        "hitstop_ms": {
            "base_ms": 0.0,
            "cap_ms": 0.0,
            "retrigger_cooldown_ms": 0.0,
            "min_play_speed": 1.0,
        },
        "iframe_window_ms": {
            "startup_ms": 0.0,
            "active_ms": 260.0,
            "recovery_cancel_open_ms": 220.0,
            "input_buffer_ms": 140.0,
            "shield_state": "UNHITABLE",
        },
        "hitstun_ms": {
            "ground_ms": 0.0,
            "aerial_ms": 0.0,
            "decay_per_hit_rate": 0.0,
            "min_floor_ms": 0.0,
        },
    },
    "ex_ultimate": {
        "hitstop_ms": {
            "base_ms": 68.0,
            "cap_ms": 80.0,
            "retrigger_cooldown_ms": 75.0,
            "min_play_speed": 0.04,
        },
        "dash_cancel_window": {
            "open_ratio": 0.84,
            "min_after_last_hitbox_ms": 60.0,
            "max_advance_ms": 35.0,
            "input_buffer_ms": 150.0,
            "command": "Dash",
            "next_action": "FastRun",
        },
        "hitstun_ms": {
            "ground_ms": 620.0,
            "aerial_ms": 680.0,
            "decay_per_hit_rate": 0.05,
            "min_floor_ms": 220.0,
            "toughness_break_bonus_rate": 1.60,
        },
    },
}

AI_DIFFICULTY_GRADIENT: dict[str, Any] = {
    "difficulties": list(DIFFICULTIES),
    "attack_desire_threshold": [0.48, 0.55, 0.61, 0.65, 0.68],
    "cooldown_speedup_rate": [1.00, 1.08, 1.18, 1.29, 1.38],
    "effective_cooldown_multiplier": [round(1.0 / r, 4) for r in (1.00, 1.08, 1.18, 1.29, 1.38)],
    "action_delay_bonus": [1.025, 1.060, 1.120, 1.200, 1.260],
    "action_fail_delay_ms": 600.0,
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


OVERRIDE_COLUMNS = [
    "file",
    "action_id",
    "category",
    "playtime_ms",
    "hit_segments",
    "dash_cancel_open_ms",
    "hitstop_cap_ms",
    "hitstop_retrigger_cooldown_ms",
    "hitstun_ground_ms",
    "hitstun_aerial_ms",
]


def pack_rules_lossless(rules: dict[str, Any]) -> dict[str, Any]:
    out = dict(rules)
    rows = out.get("declarative_action_overrides", [])
    if rows and isinstance(rows[0], dict):
        files = sorted({r["file"] for r in rows})
        cats = list(ARCHETYPES)
        f_idx = {f: i for i, f in enumerate(files)}
        c_idx = {c: i for i, c in enumerate(cats)}
        out["declarative_action_overrides_columns"] = list(OVERRIDE_COLUMNS)
        out["declarative_action_overrides_files"] = files
        out["declarative_action_overrides_categories"] = cats
        packed_rows = []
        for r in rows:
            prow = []
            for c in OVERRIDE_COLUMNS:
                val = r[c]
                if c == "file":
                    prow.append(f_idx[val])
                elif c == "category":
                    prow.append(c_idx[val])
                elif isinstance(val, float) and val.is_integer():
                    prow.append(int(val))
                else:
                    prow.append(val)
            packed_rows.append(prow)
        out["declarative_action_overrides"] = packed_rows
    return out


def unpack_rules_lossless(rules: dict[str, Any]) -> dict[str, Any]:
    out = dict(rules)
    cols = out.get("declarative_action_overrides_columns")
    rows = out.get("declarative_action_overrides", [])
    files = out.get("declarative_action_overrides_files")
    cats = out.get("declarative_action_overrides_categories")
    if cols and rows and isinstance(rows[0], list):
        unpacked = []
        for row in rows:
            item = {}
            for c, val in zip(cols, row):
                if c == "file" and files and isinstance(val, int):
                    item[c] = files[val]
                elif c == "category" and cats and isinstance(val, int):
                    item[c] = cats[val]
                elif c.endswith("_ms") and isinstance(val, (int, float)):
                    item[c] = float(val)
                else:
                    item[c] = val
            unpacked.append(item)
        out["declarative_action_overrides"] = unpacked
    return out


def deterministic_json_bytes(obj: Any) -> bytes:
    packed = pack_rules_lossless(obj) if isinstance(obj, dict) and "declarative_action_overrides" in obj else obj
    return (json.dumps(packed, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")


def _forbid_dtd(*_unused: Any) -> None:
    raise ValueError("DTD and external XML entities are forbidden")


def parse_xml_bytes(raw: bytes) -> ET.Element:
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _forbid_dtd
    parser.ExternalEntityRefHandler = _forbid_dtd
    parser.Parse(raw, True)
    return ET.fromstring(raw)


class BytePreservingXmlEditor:
    """Edits specific `value="..."` attributes in UTF-16LE or UTF-8 XML without touching BOM, comments, or whitespace."""

    def __init__(self, raw: bytes, require_utf16le: bool = False) -> None:
        self.raw = raw
        is_utf16le = raw.startswith(b"\xff\xfe")
        if require_utf16le and not is_utf16le:
            raise ValueError("Expected UTF-16LE BOM (0xFF 0xFE)")
        self.encoding = "utf-16-le" if is_utf16le else "utf-8"
        self.gt_bytes = ">".encode(self.encoding)
        self.edits: dict[tuple[int, int], bytes] = {}

        offsets: list[int] = []
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = _forbid_dtd
        parser.ExternalEntityRefHandler = _forbid_dtd
        parser.StartElementHandler = lambda _name, _attrs: offsets.append(parser.CurrentByteIndex)
        parser.Parse(raw, True)
        self.root = ET.fromstring(raw)
        elements = list(self.root.iter())
        if len(offsets) != len(elements):
            raise ValueError("XML element count mismatch between expat and ElementTree")
        self.offsets = dict(zip(elements, offsets))

    def replace_value(self, elem: ET.Element, new_value: str) -> None:
        start = self.offsets[elem]
        step = len(self.gt_bytes)
        end = self.raw.find(self.gt_bytes, start)
        while end >= 0 and (end - start) % step != 0:
            end = self.raw.find(self.gt_bytes, end + 1)
        if end < 0:
            raise ValueError(f"Unterminated XML tag for {elem.tag}")
        tag_text = self.raw[start : end + step].decode(self.encoding)
        match = re.search(r"""\bvalue\s*=\s*(["'])([^"'<>]*)\1""", tag_text)
        if not match or match.group(2) != elem.get("value"):
            raise ValueError(f"Cannot prove exact value span on {elem.tag}")
        byte_lo = start + len(tag_text[: match.start(2)].encode(self.encoding))
        byte_hi = start + len(tag_text[: match.end(2)].encode(self.encoding))
        if (byte_lo, byte_hi) in self.edits:
            raise ValueError("Duplicate edit on identical XML byte span")
        self.edits[(byte_lo, byte_hi)] = new_value.encode(self.encoding)

    def render(self) -> bytes:
        chunks: list[bytes] = []
        cursor = 0
        for (lo, hi), rep in sorted(self.edits.items()):
            if lo < cursor:
                raise ValueError("Overlapping XML byte edits")
            chunks.append(self.raw[cursor:lo])
            chunks.append(rep)
            cursor = hi
        chunks.append(self.raw[cursor:])
        return b"".join(chunks)


def xml_val(parent: ET.Element | None, tag: str, default: str = "") -> str:
    if parent is None:
        return default
    child = parent.find(tag)
    if child is None:
        return default
    return child.attrib.get("value", default)


def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        res = float(val)
        return res if res == res else default
    except (TypeError, ValueError):
        return default


def safe_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class ActionFeatureVector:
    file: str
    root_class: str
    action_id: str
    action_type: str
    playtime_ms: float
    hit_segments: int
    last_hitbox_spawn_ms: float
    total_power_rate: float
    native_freeze_ms: float
    has_superarmor_crash: bool
    has_superarmor_self: bool
    has_heavy_knockdown: bool
    has_launch_or_aerial: bool
    has_unhitable_iframe: bool
    unhitable_duration_ms: float
    horiz_move_units: float
    vert_move_units: float
    cooldown_ms: float
    consume_mp: float
    consume_np: float
    is_escape_skill: bool
    is_awakening_or_deadly: bool
    has_camera_or_cutscene: bool
    is_dash_target: bool
    dash_cancel_start_ms: float
    is_active_combat: bool
    category: str


def classify_feature_vector(
    *,
    playtime_ms: float,
    hit_segments: int,
    total_power_rate: float,
    has_superarmor_crash: bool,
    has_superarmor_self: bool,
    has_heavy_knockdown: bool,
    has_launch_or_aerial: bool,
    has_unhitable_iframe: bool,
    unhitable_duration_ms: float,
    horiz_move_units: float,
    cooldown_ms: float,
    consume_mp: float,
    consume_np: float,
    is_escape_skill: bool,
    is_awakening_or_deadly: bool,
    has_camera_or_cutscene: bool,
    is_dash_target: bool,
    has_outgoing_links: bool,
) -> str:
    """Classify purely from mechanical frame, hitbox, physics, i-frame, and resource attributes."""
    if (
        is_awakening_or_deadly
        or consume_np > 0.0
        or (has_camera_or_cutscene and (playtime_ms >= 1600.0 or unhitable_duration_ms >= 800.0 or cooldown_ms >= 30000.0))
        or (cooldown_ms >= 40000.0 and (playtime_ms >= 1500.0 or unhitable_duration_ms >= 900.0 or total_power_rate >= 1200.0))
        or (unhitable_duration_ms >= 1500.0 and hit_segments >= 2 and playtime_ms >= 1800.0)
    ):
        return "ex_ultimate"

    if (
        is_escape_skill
        or (is_dash_target and hit_segments == 0)
        or (
            has_unhitable_iframe
            and hit_segments == 0
            and 0.0 < playtime_ms <= 1250.0
            and (horiz_move_units > 0.0 or has_outgoing_links)
        )
    ):
        return "iframe_dodge"

    if has_launch_or_aerial and (hit_segments >= 1 or total_power_rate > 0.0 or cooldown_ms > 0.0):
        return "launcher_aerial"

    if (
        has_superarmor_crash
        or has_heavy_knockdown
        or (
            has_superarmor_self
            and (hit_segments >= 1 or total_power_rate > 0.0)
            and (playtime_ms >= 850.0 or cooldown_ms >= 8000.0 or consume_mp >= 50.0)
        )
        or (cooldown_ms >= 10000.0 and consume_mp >= 60.0 and playtime_ms >= 900.0)
        or (total_power_rate >= 450.0 and playtime_ms >= 950.0)
    ):
        return "heavy_breaker"

    return "light_combo"


def parse_resource_xml_metadata(resource_root: Path) -> dict[str, Any]:
    """Directly parse UTF-16LE XML metadata present under Resource/Common/Database/."""
    db_root = resource_root / "Common/Database"
    action_list_xml = db_root / "ActionList.xml"
    if not action_list_xml.is_file():
        raise FileNotFoundError(f"Missing ActionList.xml under {db_root}")

    al_raw = action_list_xml.read_bytes()
    al_root = parse_xml_bytes(al_raw)
    player_manifest: dict[str, str] = {}
    npc_manifest_count = 0
    for item in al_root.findall("./ActionList/item"):
        raw_val = item.attrib.get("value", "")
        if "/Database/Action/Player/" in raw_val:
            path_part, _, cls_id = raw_val.partition("|")
            rel = path_part.replace("/Database/", "")
            player_manifest[rel] = cls_id or Path(rel).stem.upper()
        elif "/Database/Action/" in raw_val:
            npc_manifest_count += 1

    # Parse all Skill/*.xml directly from disk
    xml_skills: dict[str, dict[str, Any]] = {}
    action_to_xml_skills: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skill_dir = db_root / "Skill"
    if skill_dir.is_dir():
        for sk_file in sorted(skill_dir.glob("*.xml")):
            root = parse_xml_bytes(sk_file.read_bytes())
            for item in root.findall("./Skills/item"):
                sid = xml_val(item, "Id")
                if not sid:
                    continue
                detail = item.find("SkillDetailInfo")
                alist = item.find("ActionListInfo")
                aids: set[str] = set()
                start_aid = xml_val(alist, "StartActionId")
                if start_aid:
                    aids.add(start_aid)
                if alist is not None:
                    arr = alist.find("ActionIdList")
                    if arr is not None:
                        for sub in arr.findall("item"):
                            v = sub.attrib.get("value", "").strip()
                            if v:
                                aids.add(v)
                entry = {
                    "skill_id": sid,
                    "owner_class": xml_val(item, "OwnerClassType"),
                    "skill_type": xml_val(item, "SkillType"),
                    "is_escape": xml_val(item, "IsEscapeSkill").lower() == "true",
                    "is_awakening": (
                        xml_val(item, "IsAwakeningSkill").lower() == "true"
                        or xml_val(item, "IsAwakenSkill").lower() == "true"
                    ),
                    "is_deadly": (
                        xml_val(item, "IsDeadlySkill").lower() == "true"
                        or xml_val(item, "DeadlySkillFullGaugeSpending").lower() == "true"
                    ),
                    "physical_attr": xml_val(item, "PhysicalAttribute"),
                    "elemental_attr": xml_val(item, "ElementalAttribute"),
                    "cooldown_ms": safe_float(xml_val(detail, "Cooldown")) * 1000.0,
                    "consume_mp": safe_float(xml_val(detail, "ConsumeMp")),
                    "consume_np": safe_float(xml_val(detail, "ConsumeNp")),
                    "attack_num": safe_int(xml_val(detail, "AttackNum")),
                    "attack_power_rate": safe_float(xml_val(detail, "AttackPowerRate")),
                }
                xml_skills[sid] = entry
                for aid in aids:
                    action_to_xml_skills[aid].append(entry)

    # Parse Skill/SkillTooltip/*.xml for SuperArmorCrash overrides directly from XML
    sac_skills: set[str] = set()
    tooltip_dir = skill_dir / "SkillTooltip"
    if tooltip_dir.is_dir():
        for tt_file in sorted(tooltip_dir.glob("*.xml")):
            root = parse_xml_bytes(tt_file.read_bytes())
            for elem in root.iter("item"):
                if elem.attrib.get("type", "").endswith("SuperArmorCrashOverrideInfo"):
                    if xml_val(elem, "SuperArmorCrash").lower() == "true":
                        sid = xml_val(elem, "SkillId")
                        if sid:
                            sac_skills.add(sid)

    # Parse Elite / Boss NpcList XMLs for native ToughnessGauge anchors
    toughness_npcs: list[dict[str, Any]] = []
    npc_dir = db_root / "NpcList"
    for tier_folder in ("02_EliteNpc", "03_ChampionNpc", "04_NamedNpc", "05_BossNpc"):
        folder = npc_dir / tier_folder
        if not folder.is_dir():
            continue
        for xml_path in sorted(folder.rglob("*.xml")):
            root = parse_xml_bytes(xml_path.read_bytes())
            for item in root.findall(".//item"):
                ntype = item.attrib.get("type", "")
                if not (ntype.endswith("::Npc") or ntype.endswith("::NamedNpc")):
                    continue
                nid = xml_val(item, "Id")
                dstat = item.find("DefaultStatus")
                if not nid or dstat is None:
                    continue
                kv: dict[str, str] = {}
                for pair in dstat.findall("item"):
                    k = xml_val(pair, "key")
                    v = xml_val(pair, "value")
                    if k:
                        kv[k] = v
                if kv.get("UseThoughnessGauge", "").lower() == "true" or safe_float(kv.get("MaxToughnessGauge")) > 0:
                    toughness_npcs.append(
                        {
                            "npc_id": nid,
                            "tier_folder": tier_folder,
                            "source_xml": str(xml_path.relative_to(db_root)),
                            "max_toughness_gauge": safe_float(kv.get("MaxToughnessGauge"), 0.0),
                            "tg_off_reset_time_s": safe_float(kv.get("TG_Off_ResetTime"), 15.0),
                            "tg_unhitable_time_s": safe_float(kv.get("TG_UnhitableTime"), 1.0),
                            "tg_superarmor_crash_rate": safe_float(kv.get("TG_SuperArmorCrashRate"), 1.0),
                        }
                    )

    return {
        "action_list_sha256": sha256_bytes(al_raw),
        "player_manifest": player_manifest,
        "npc_manifest_count": npc_manifest_count,
        "xml_skills": xml_skills,
        "action_to_xml_skills": action_to_xml_skills,
        "xml_sac_skills": sac_skills,
        "toughness_npcs": toughness_npcs,
    }


def parse_physical_player_action_xml(
    xml_path: Path,
    rel_file: str,
    root_class: str,
    action_to_skills: dict[str, list[dict[str, Any]]],
    sac_skills: set[str],
    projs: dict[str, dict[str, Any]],
) -> list[ActionFeatureVector]:
    """Parse a physical Action/Player/<Class>.xml file directly when present on disk."""
    root = parse_xml_bytes(xml_path.read_bytes())
    dash_targets: set[str] = set()
    dash_start_by_action: dict[str, float] = {}
    outgoing_links: dict[str, int] = defaultdict(int)

    for section in ("ActionCommands", "OverrideCommands"):
        for cmd_row in root.findall(f"{section}/item"):
            aid = xml_val(cmd_row, "Id")
            for link in cmd_row.findall("LinkedActions/item"):
                outgoing_links[aid] += 1
                cmd = xml_val(link, "Command")
                nxt = xml_val(link, "NextActionId")
                st = safe_float(xml_val(link, "StartTime"), -1.0)
                if cmd in ("Dash", "EmergencyEscape", "BackStep", "FrontStep") and nxt:
                    dash_targets.add(nxt)
                if cmd == "Dash" and nxt == "FastRun" and st > 0:
                    dash_start_by_action[aid] = st * 1000.0

    vectors: list[ActionFeatureVector] = []
    for act in root.findall("Actions/item"):
        aid = xml_val(act, "Id")
        if not aid:
            continue
        atype = xml_val(act, "ActionType", "ALL")
        playtime_s = safe_float(xml_val(act, "PlayTime"), -1.0)
        playtime_ms = playtime_s * 1000.0 if playtime_s > 0 else 0.0
        apr = safe_float(xml_val(act, "AttackPowerRate"), 0.0)
        drate = safe_float(xml_val(act, "DamageRate"), 0.0)
        exp_hits = safe_int(xml_val(act, "ExpectedHitCount"), 0)

        adm = act.find("AnimationDrivenMoving")
        hmove = abs(safe_float(xml_val(adm, "HorizontalMove"), 0.0))
        vmove = abs(safe_float(xml_val(adm, "VerticalMove"), 0.0))
        cmi = act.find("CameraMoveInfo")
        cam_anim = xml_val(cmi, "CameraMoveType") == "ANIMATION"
        cutscene = bool(xml_val(act.find("CutScene"), "FilePath"))

        proj_ids: list[tuple[str, float]] = []
        has_unhitable = False
        unhitable_ms = 0.0
        has_sa = False
        stance_air = False
        has_jump = False

        for st_node in act.findall("States/item"):
            sid = xml_val(st_node, "Id")
            st_s = safe_float(xml_val(st_node, "StartTime"), -1.0)
            et_s = safe_float(xml_val(st_node, "EndTime"), -1.0)
            params: dict[str, str] = {}
            pnode = st_node.find("Params")
            if pnode is not None:
                for pitem in pnode.findall("item"):
                    params[xml_val(pitem, "key")] = xml_val(pitem, "value")
            if "CreateProjectile" in sid and params.get("ProjectileId"):
                proj_ids.append((params["ProjectileId"], max(0.0, st_s * 1000.0)))
            if sid == "SetExtraShiledUnhitable" or (sid == "SetShieldState" and params.get("ShieldState") == "UNHITABLE"):
                has_unhitable = True
                s0 = max(0.0, st_s * 1000.0) if st_s >= 0 else 0.0
                e0 = et_s * 1000.0 if et_s >= 0 else (playtime_ms if playtime_ms > 0 else 350.0)
                unhitable_ms = max(unhitable_ms, max(0.0, e0 - s0))
            if sid == "SetShieldState" and params.get("ShieldState") == "SUPERARMOR":
                has_sa = True
            if sid == "SetStance" and params.get("StanceType") == "AIR":
                stance_air = True

        for jnode in act.findall("Jumps/item"):
            if (
                safe_float(xml_val(jnode, "InitSpeed")) > 0
                or safe_float(xml_val(jnode, "JumpHeight")) > 0
                or safe_float(xml_val(jnode, "ExtraForce")) != 0
            ):
                has_jump = True

        vectors.append(
            _build_vector_from_extracted(
                rel_file=rel_file,
                root_class=root_class,
                aid=aid,
                atype=atype,
                playtime_ms=playtime_ms,
                apr=apr,
                drate=drate,
                exp_hits=exp_hits,
                hmove=hmove,
                vmove=vmove,
                has_cam_or_cut=cam_anim or cutscene,
                proj_spawns=proj_ids,
                has_unhitable=has_unhitable,
                unhitable_ms=unhitable_ms,
                has_sa=has_sa,
                stance_air=stance_air,
                has_jump=has_jump,
                is_dash_target=aid in dash_targets,
                dash_cancel_start_ms=dash_start_by_action.get(aid, -1.0),
                has_outgoing_links=outgoing_links[aid] > 0,
                sk_list=action_to_skills.get(aid, []),
                sac_skills=sac_skills,
                projs=projs,
            )
        )
    return vectors


def _build_vector_from_extracted(
    *,
    rel_file: str,
    root_class: str,
    aid: str,
    atype: str,
    playtime_ms: float,
    apr: float,
    drate: float,
    exp_hits: int,
    hmove: float,
    vmove: float,
    has_cam_or_cut: bool,
    proj_spawns: list[tuple[str, float]],
    has_unhitable: bool,
    unhitable_ms: float,
    has_sa: bool,
    stance_air: bool,
    has_jump: bool,
    is_dash_target: bool,
    dash_cancel_start_ms: float,
    has_outgoing_links: bool,
    sk_list: list[dict[str, Any]],
    sac_skills: set[str],
    projs: dict[str, dict[str, Any]],
) -> ActionFeatureVector:
    hit_segments = 0
    proj_power_sum = 0.0
    last_hitbox_ms = 0.0
    has_launch_proj = False
    has_heavy_proj = False
    has_sac_proj = False
    native_freeze_ms = 0.0

    for pid, spawn_ms in proj_spawns:
        last_hitbox_ms = max(last_hitbox_ms, spawn_ms)
        p = projs.get(pid)
        if p is not None:
            if p["type"] == "ATTACK" or p["power"] > 0.0:
                hit_segments += max(1, p["max_rehit"])
                proj_power_sum += p["power"]
            if p["status_key"] == "AtkType":
                if p["status_val"] in LAUNCH_ATK_TYPES:
                    has_launch_proj = True
                elif p["status_val"] in HEAVY_ATK_TYPES:
                    has_heavy_proj = True
            if p["status_key"] == "AtkEffectToShieldState" and p["status_val"] == "SUPERARMOR_CRASH":
                has_sac_proj = True
            native_freeze_ms = max(native_freeze_ms, p["freeze_ms"])
            for psid in p["skill_ids"]:
                if psid in sac_skills:
                    has_sac_proj = True
        else:
            hit_segments += 1

    hit_segments = max(hit_segments, exp_hits)
    max_cd_ms = max((s["cooldown_ms"] for s in sk_list), default=0.0)
    max_mp = max((s["consume_mp"] for s in sk_list), default=0.0)
    max_np = max((s["consume_np"] for s in sk_list), default=0.0)
    max_sk_power = max((s["attack_power_rate"] for s in sk_list), default=0.0)
    is_escape = any(s["is_escape"] for s in sk_list)
    is_ult = any(s["is_awakening"] or s["is_deadly"] or s["consume_np"] > 0.0 for s in sk_list)
    has_sac_sk = any(s["skill_id"] in sac_skills or s["physical_attr"] == "SMASH" for s in sk_list)

    total_power = max(apr, drate, proj_power_sum, max_sk_power)
    has_launch_or_aerial = has_launch_proj or stance_air or has_jump or (vmove >= 0.5)
    has_sac = has_sac_proj or has_sac_sk

    category = classify_feature_vector(
        playtime_ms=playtime_ms,
        hit_segments=hit_segments,
        total_power_rate=total_power,
        has_superarmor_crash=has_sac,
        has_superarmor_self=has_sa,
        has_heavy_knockdown=has_heavy_proj,
        has_launch_or_aerial=has_launch_or_aerial,
        has_unhitable_iframe=has_unhitable,
        unhitable_duration_ms=unhitable_ms,
        horiz_move_units=hmove,
        cooldown_ms=max_cd_ms,
        consume_mp=max_mp,
        consume_np=max_np,
        is_escape_skill=is_escape,
        is_awakening_or_deadly=is_ult,
        has_camera_or_cutscene=has_cam_or_cut,
        is_dash_target=is_dash_target,
        has_outgoing_links=has_outgoing_links,
    )

    is_active_combat = (
        atype.upper() != "PASSIVE"
        and playtime_ms > 0.0
        and (hit_segments > 0 or total_power > 0.0 or max_cd_ms > 0.0 or category == "iframe_dodge")
    )

    return ActionFeatureVector(
        file=Path(rel_file).name,
        root_class=root_class,
        action_id=aid,
        action_type=atype,
        playtime_ms=round(playtime_ms, 3),
        hit_segments=hit_segments,
        last_hitbox_spawn_ms=round(last_hitbox_ms, 3),
        total_power_rate=round(total_power, 3),
        native_freeze_ms=round(native_freeze_ms, 3),
        has_superarmor_crash=has_sac,
        has_superarmor_self=has_sa,
        has_heavy_knockdown=has_heavy_proj,
        has_launch_or_aerial=has_launch_or_aerial,
        has_unhitable_iframe=has_unhitable,
        unhitable_duration_ms=round(unhitable_ms, 3),
        horiz_move_units=round(hmove, 3),
        vert_move_units=round(vmove, 3),
        cooldown_ms=round(max_cd_ms, 3),
        consume_mp=round(max_mp, 3),
        consume_np=round(max_np, 3),
        is_escape_skill=is_escape,
        is_awakening_or_deadly=is_ult,
        has_camera_or_cutscene=has_cam_or_cut,
        is_dash_target=is_dash_target,
        dash_cancel_start_ms=round(dash_cancel_start_ms, 3),
        is_active_combat=is_active_combat,
        category=category,
    )


def analyze_all_actions(
    resource_root: Path = DEFAULT_RESOURCE,
    db_path: Path = DEFAULT_DB,
    sdb_dir: Path = DEFAULT_SDB_DIR,
) -> dict[str, Any]:
    xml_meta = parse_resource_xml_metadata(resource_root)
    raw_manifest: dict[str, str] = {k.lstrip("/"): v for k, v in xml_meta["player_manifest"].items()}
    player_manifest: dict[str, str] = {}
    disk_player_dir = resource_root / "Common/Database/Action/Player"
    if disk_player_dir.is_dir():
        for xf in sorted(disk_player_dir.glob("*.xml")):
            rel = f"Action/Player/{xf.name}"
            player_manifest[rel] = raw_manifest.get(rel, "F_WARRIOR" if xf.name == "F_Gigongsa.xml" else xf.stem.upper())

    # Open jfzr.db strictly via cross-platform read-only URI (?mode=ro)
    conn = sqlite3.connect(sqlite_ro_uri(db_path), uri=True)
    for (sfile,) in conn.execute("SELECT DISTINCT src_file FROM ActionInfo WHERE src_file LIKE 'Action/Player/%.xml' ORDER BY src_file"):
        if sfile not in player_manifest:
            default_cls = "F_WARRIOR" if Path(sfile).name == "F_Gigongsa.xml" else Path(sfile).stem.upper()
            player_manifest[sfile] = raw_manifest.get(sfile, default_cls)
    if len(player_manifest) != 32:
        conn.close()
        raise ValueError(f"Expected 32 Action/Player/*.xml files, found {len(player_manifest)}")
    try:
        # Merge XML-parsed skills with SDB Skill rows
        action_to_skills: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for aid, slist in xml_meta["action_to_xml_skills"].items():
            action_to_skills[aid].extend(slist)
        seen_skill_ids = set(xml_meta["xml_skills"])

        for r in conn.execute(
            """
            SELECT Id, OwnerClassType, SkillType, IsEscapeSkill, IsAwakeningSkill, IsDeadlySkill,
                   IsAwakenSkill, DeadlySkillFullGaugeSpending, PhysicalAttribute, ElementalAttribute,
                   COALESCE(CAST(SkillDetailInfo_Cooldown AS REAL), 0.0),
                   COALESCE(CAST(SkillDetailInfo_ConsumeMp AS REAL), 0.0),
                   COALESCE(CAST(SkillDetailInfo_ConsumeNp AS REAL), 0.0),
                   COALESCE(CAST(SkillDetailInfo_AttackNum AS INTEGER), 0),
                   COALESCE(CAST(SkillDetailInfo_AttackPowerRate AS REAL), 0.0),
                   ActionListInfo_StartActionId, ActionListInfo_ActionIdList
            FROM Skill WHERE Id IS NOT NULL AND Id != ''
            """
        ):
            if r[0] in seen_skill_ids:
                continue
            entry = {
                "skill_id": r[0],
                "owner_class": r[1] or "",
                "skill_type": r[2] or "",
                "is_escape": str(r[3]).lower() == "true",
                "is_awakening": str(r[4]).lower() == "true" or str(r[6]).lower() == "true",
                "is_deadly": str(r[5]).lower() == "true" or str(r[7]).lower() == "true",
                "physical_attr": r[8] or "",
                "elemental_attr": r[9] or "",
                "cooldown_ms": float(r[10]) * 1000.0,
                "consume_mp": float(r[11]),
                "consume_np": float(r[12]),
                "attack_num": int(r[13]),
                "attack_power_rate": float(r[14]),
            }
            aids: set[str] = set()
            if r[15]:
                aids.add(r[15])
            if r[16]:
                for tok in str(r[16]).split("|"):
                    if tok.strip():
                        aids.add(tok.strip())
            for aid in aids:
                action_to_skills[aid].append(entry)

        sac_skills = set(xml_meta["xml_sac_skills"])
        for (sid,) in conn.execute("SELECT DISTINCT SkillId FROM SuperArmorCrashOverrideInfo WHERE SuperArmorCrash='true'"):
            if sid:
                sac_skills.add(sid)

        projs: dict[str, dict[str, Any]] = {}
        for r in conn.execute(
            """
            SELECT Id, Type, COALESCE(CAST(AttackPowerRate AS REAL), 0.0), SkillIds,
                   DefaultStatus_key, DefaultStatus_value,
                   COALESCE(CAST(FreezeInfo_Duration AS REAL), 0.0),
                   COALESCE(CAST(MaxReHitCount AS INTEGER), 1)
            FROM Projectile WHERE Id IS NOT NULL AND Id != ''
            """
        ):
            projs[r[0]] = {
                "type": r[1] or "",
                "power": float(r[2]),
                "skill_ids": [x for x in str(r[3] or "").split("|") if x],
                "status_key": r[4] or "",
                "status_val": r[5] or "",
                "freeze_ms": float(r[6]) * 1000.0,
                "max_rehit": max(1, int(r[7])),
            }

        # Preload SDB State, Jump, and LinkedAction tables for Player files
        states_by_act: dict[int, list[tuple[Any, ...]]] = defaultdict(list)
        for r in conn.execute(
            """
            SELECT CAST(_parent_row_id AS INTEGER), Id, StartTime, EndTime, Params_key, Params_value
            FROM State WHERE src_file LIKE 'Action/Player/%' AND _parent_table='ActionInfo'
            """
        ):
            states_by_act[r[0]].append(r[1:])

        jumps_by_act: dict[int, list[tuple[float, float, float]]] = defaultdict(list)
        for r in conn.execute(
            """
            SELECT CAST(_parent_row_id AS INTEGER),
                   COALESCE(CAST(InitSpeed AS REAL), 0.0),
                   COALESCE(CAST(ExtraForce AS REAL), 0.0),
                   COALESCE(CAST(JumpHeight AS REAL), 0.0)
            FROM Jump WHERE src_file LIKE 'Action/Player/%' AND _parent_table='ActionInfo'
            """
        ):
            jumps_by_act[r[0]].append((float(r[1]), float(r[2]), float(r[3])))

        dash_targets: set[tuple[str, str]] = set()
        dash_start_map: dict[tuple[str, str], float] = {}
        outgoing_links: dict[tuple[str, str], int] = defaultdict(int)
        for r in conn.execute(
            """
            SELECT ac.src_file, ac.Id, la.Command, la.NextActionId, la.StartTime, la.EndTime, la.ChangeTime
            FROM LinkedAction la
            JOIN ActionCommand ac ON la._parent_table='ActionCommand' AND CAST(la._parent_row_id AS INTEGER)=ac.row_id
            WHERE ac.src_file LIKE 'Action/Player/%'
            """
        ):
            sfile, aid, cmd, nxt, st_raw, et_raw, ct_raw = r
            outgoing_links[(sfile, aid)] += 1
            if cmd in ("Dash", "EmergencyEscape", "BackStep", "FrontStep") and nxt:
                dash_targets.add((sfile, nxt))
            st_val = safe_float(st_raw, -1.0)
            if cmd == "Dash" and nxt == "FastRun" and st_val > 0 and str(et_raw) in ("-1", "None", "") and str(ct_raw) in ("-1", "None", ""):
                dash_start_map[(sfile, aid)] = st_val * 1000.0

        all_vectors: list[ActionFeatureVector] = []
        for rel_file, root_class in sorted(player_manifest.items()):
            disk_xml = resource_root / "Common/Database" / rel_file
            if disk_xml.is_file():
                all_vectors.extend(
                    parse_physical_player_action_xml(
                        disk_xml, rel_file, root_class, action_to_skills, sac_skills, projs
                    )
                )
                continue

            rows = conn.execute(
                """
                SELECT row_id, Id, COALESCE(ActionType, 'ALL'),
                       COALESCE(CAST(PlayTime AS REAL), -1.0),
                       COALESCE(CAST(AttackPowerRate AS REAL), 0.0),
                       COALESCE(CAST(DamageRate AS REAL), 0.0),
                       COALESCE(CAST(ExpectedHitCount AS INTEGER), 0),
                       AnimationDrivenMoving_HorizontalMove,
                       AnimationDrivenMoving_VerticalMove,
                       CameraMoveInfo_CameraMoveType,
                       CutScene_FilePath
                FROM ActionInfo WHERE src_file=? AND Id IS NOT NULL AND Id != ''
                ORDER BY row_id
                """,
                (rel_file,),
            ).fetchall()

            for r in rows:
                rid, aid, atype, pt_s, apr, drate, exp_hits, hmove_raw, vmove_raw, cam_type, cutscene = r
                pt_ms = float(pt_s) * 1000.0 if float(pt_s) > 0 else 0.0
                proj_spawns: list[tuple[str, float]] = []
                has_unhitable = False
                unhitable_ms = 0.0
                has_sa = False
                stance_air = False
                for sid, st_raw, et_raw, pk, pv in states_by_act[rid]:
                    st_s = safe_float(st_raw, -1.0)
                    et_s = safe_float(et_raw, -1.0)
                    if sid and "CreateProjectile" in sid and pk == "ProjectileId" and pv:
                        proj_spawns.append((pv, max(0.0, st_s * 1000.0)))
                    if sid == "SetExtraShiledUnhitable" or (sid == "SetShieldState" and pv == "UNHITABLE"):
                        has_unhitable = True
                        s0 = max(0.0, st_s * 1000.0) if st_s >= 0 else 0.0
                        e0 = et_s * 1000.0 if et_s >= 0 else (pt_ms if pt_ms > 0 else 350.0)
                        unhitable_ms = max(unhitable_ms, max(0.0, e0 - s0))
                    if sid == "SetShieldState" and pv == "SUPERARMOR":
                        has_sa = True
                    if sid == "SetStance" and pv == "AIR":
                        stance_air = True

                has_jump = any(ispd > 0 or jh > 0 or ef != 0 for (ispd, ef, jh) in jumps_by_act[rid])
                all_vectors.append(
                    _build_vector_from_extracted(
                        rel_file=rel_file,
                        root_class=root_class,
                        aid=aid,
                        atype=atype,
                        playtime_ms=pt_ms,
                        apr=float(apr),
                        drate=float(drate),
                        exp_hits=int(exp_hits),
                        hmove=abs(safe_float(hmove_raw, 0.0)),
                        vmove=abs(safe_float(vmove_raw, 0.0)),
                        has_cam_or_cut=(cam_type == "ANIMATION") or bool(cutscene),
                        proj_spawns=proj_spawns,
                        has_unhitable=has_unhitable,
                        unhitable_ms=unhitable_ms,
                        has_sa=has_sa,
                        stance_air=stance_air,
                        has_jump=has_jump,
                        is_dash_target=(rel_file, aid) in dash_targets,
                        dash_cancel_start_ms=dash_start_map.get((rel_file, aid), -1.0),
                        has_outgoing_links=outgoing_links[(rel_file, aid)] > 0,
                        sk_list=action_to_skills.get(aid, []),
                        sac_skills=sac_skills,
                        projs=projs,
                    )
                )

        # Monster & Boss mechanical action summary from jfzr.db (read-only)
        npc_file_cnt, npc_action_cnt = conn.execute(
            """
            SELECT COUNT(DISTINCT src_file), COUNT(*)
            FROM ActionInfo
            WHERE (src_file LIKE 'Action/Npc/%' OR src_file LIKE 'Action/%Boss%' OR src_file LIKE 'Action/Monster%')
              AND Id IS NOT NULL AND Id != ''
            """
        ).fetchone()
        npc_superarmor_states = conn.execute(
            """
            SELECT COUNT(*) FROM State
            WHERE (src_file LIKE 'Action/Npc/%' OR src_file LIKE 'Action/%Boss%')
              AND Id='SetShieldState' AND Params_value='SUPERARMOR'
            """
        ).fetchone()[0]
        npc_unhitable_states = conn.execute(
            """
            SELECT COUNT(*) FROM State
            WHERE (src_file LIKE 'Action/Npc/%' OR src_file LIKE 'Action/%Boss%')
              AND (Id='SetExtraShiledUnhitable' OR (Id='SetShieldState' AND Params_value='UNHITABLE'))
            """
        ).fetchone()[0]
        npc_attack_spawns = conn.execute(
            """
            SELECT COUNT(*) FROM State
            WHERE (src_file LIKE 'Action/Npc/%' OR src_file LIKE 'Action/%Boss%')
              AND Id LIKE 'CreateProjectile%'
            """
        ).fetchone()[0]
    finally:
        conn.close()

    # Cross-check KRITIKA Zero SDB ActionList.db (read-only URI)
    sdb_crosscheck: dict[str, Any] = {"available": False}
    action_sdb = sdb_dir / "ActionList.db"
    if action_sdb.is_file():
        sconn = sqlite3.connect(sqlite_ro_uri(action_sdb), uri=True)
        try:
            total_sdb_rows = sconn.execute("SELECT COUNT(*) FROM ActionList").fetchone()[0]
            distinct_classes = sconn.execute("SELECT COUNT(DISTINCT ClassId) FROM ActionList").fetchone()[0]
            sdb_crosscheck = {
                "available": True,
                "action_list_sdb_rows": total_sdb_rows,
                "distinct_class_ids": distinct_classes,
            }
        finally:
            sconn.close()

    # Build per-class summary and frame-rate independent declarative overrides
    global_counts = Counter(v.category for v in all_vectors)
    active_counts = Counter(v.category for v in all_vectors if v.is_active_combat)

    per_class_summary: dict[str, Any] = {}
    by_file: dict[str, list[ActionFeatureVector]] = defaultdict(list)
    for v in all_vectors:
        by_file[v.file].append(v)

    declarative_overrides: list[dict[str, Any]] = []
    dash_cancel_xml_patches: list[dict[str, Any]] = []

    for fname, vecs in sorted(by_file.items()):
        cat_counter = Counter(v.category for v in vecs)
        active_vecs = [v for v in vecs if v.is_active_combat]
        samples = [
            {
                "action_id": v.action_id,
                "category": v.category,
                "playtime_ms": v.playtime_ms,
                "hit_segments": v.hit_segments,
                "total_power_rate": v.total_power_rate,
                "cooldown_ms": v.cooldown_ms,
                "consume_mp": v.consume_mp,
                "has_superarmor_crash": v.has_superarmor_crash,
                "has_launch_or_aerial": v.has_launch_or_aerial,
                "has_unhitable_iframe": v.has_unhitable_iframe,
            }
            for v in active_vecs[:5]
        ]
        per_class_summary[fname] = {
            "root_class": vecs[0].root_class if vecs else "",
            "total_actions": len(vecs),
            "active_combat_actions": len(active_vecs),
            "categories": {k: cat_counter.get(k, 0) for k in ARCHETYPES},
            "sample_vectors": samples,
        }

        for v in active_vecs:
            prof = CATEGORY_PROFILES[v.category]
            hs = prof["hitstop_ms"]
            hstun = prof["hitstun_ms"]
            if v.category == "iframe_dodge":
                cancel_open_ms = prof["iframe_window_ms"]["recovery_cancel_open_ms"]
            else:
                dc = prof["dash_cancel_window"]
                ratio_ms = round(v.playtime_ms * dc["open_ratio"], 2)
                after_hit_ms = round(v.last_hitbox_spawn_ms + dc["min_after_last_hitbox_ms"], 2)
                cancel_open_ms = min(max(ratio_ms, after_hit_ms), max(0.0, round(v.playtime_ms - 20.0, 2)))

            declarative_overrides.append(
                {
                    "action_id": v.action_id,
                    "category": v.category,
                    "dash_cancel_open_ms": round(cancel_open_ms, 2),
                    "file": fname,
                    "hit_segments": v.hit_segments,
                    "hitstop_cap_ms": hs["cap_ms"],
                    "hitstop_retrigger_cooldown_ms": hs["retrigger_cooldown_ms"],
                    "hitstun_aerial_ms": hstun["aerial_ms"],
                    "hitstun_ground_ms": hstun["ground_ms"],
                    "playtime_ms": v.playtime_ms,
                }
            )

            # Emit explicit LinkedAction Dash-Cancel window softening where an explicit Dash->FastRun window exists
            if (
                v.category != "iframe_dodge"
                and v.dash_cancel_start_ms > 0.0
                and v.dash_cancel_start_ms <= v.playtime_ms
                and v.dash_cancel_start_ms > v.last_hitbox_spawn_ms + 40.0
            ):
                max_adv = CATEGORY_PROFILES[v.category]["dash_cancel_window"]["max_advance_ms"]
                proposed_ms = max(
                    v.last_hitbox_spawn_ms + 25.0,
                    v.dash_cancel_start_ms - min(30.0, max_adv),
                )
                if 0.0 < proposed_ms < v.dash_cancel_start_ms:
                    dash_cancel_xml_patches.append(
                        {
                            "action_id": v.action_id,
                            "category": v.category,
                            "command": "Dash",
                            "file": fname,
                            "new_start_ms": round(proposed_ms, 1),
                            "next_action": "FastRun",
                            "old_start_ms": round(v.dash_cancel_start_ms, 1),
                        }
                    )

    return {
        "schema_version": 5,
        "engine_contract": "frame_rate_independent_milliseconds",
        "classifier_method": "multi_feature_mechanical_ast_no_filename_wildcards",
        "source_evidence": {
            "action_list_xml_sha256": xml_meta["action_list_sha256"],
            "player_action_files": len(player_manifest),
            "player_total_actions": len(all_vectors),
            "player_active_combat_actions": sum(1 for v in all_vectors if v.is_active_combat),
            "player_category_totals": {k: global_counts.get(k, 0) for k in ARCHETYPES},
            "player_active_category_totals": {k: active_counts.get(k, 0) for k in ARCHETYPES},
            "projectile_definitions": len(projs),
            "superarmor_crash_skills": len(sac_skills),
            "sdb_crosscheck": sdb_crosscheck,
        },
        "category_profiles": CATEGORY_PROFILES,
        "ai_difficulty_gradient": AI_DIFFICULTY_GRADIENT,
        "monster_boss_summary": {
            "npc_boss_action_files": npc_file_cnt,
            "npc_boss_total_actions": npc_action_cnt,
            "npc_superarmor_state_bindings": npc_superarmor_states,
            "npc_unhitable_phase_bindings": npc_unhitable_states,
            "npc_attack_projectile_spawns": npc_attack_spawns,
            "xml_toughness_gauge_npcs_count": len(xml_meta["toughness_npcs"]),
            "xml_toughness_gauge_npcs_sample": xml_meta["toughness_npcs"][:12],
        },
        "player_classes_summary": per_class_summary,
        "dash_cancel_xml_patches": dash_cancel_xml_patches,
        "declarative_action_overrides_count": len(declarative_overrides),
        "declarative_action_overrides": declarative_overrides,
    }


def apply_dash_cancel_patch_to_xml_bytes(raw: bytes, filename: str, patches: list[dict[str, Any]]) -> tuple[bytes, int]:
    """Byte-preserving UTF-16LE XML patcher for explicit Dash->FastRun cancel windows."""
    relevant = [p for p in patches if p["file"] == filename]
    if not relevant:
        return raw, 0
    editor = BytePreservingXmlEditor(raw, require_utf16le=raw.startswith(b"\xff\xfe"))
    applied = 0
    cmd_rows = [
        row
        for sec in ("ActionCommands", "OverrideCommands")
        for row in editor.root.findall(f"{sec}/item")
    ]
    for patch in relevant:
        matches = [
            link
            for row in cmd_rows
            if xml_val(row, "Id") == patch["action_id"]
            for link in row.findall("LinkedActions/item")
            if xml_val(link, "Command") == patch["command"] and xml_val(link, "NextActionId") == patch["next_action"]
        ]
        if len(matches) != 1:
            continue
        link = matches[0]
        st_node = link.find("StartTime")
        if st_node is None:
            continue
        cur_ms = round(safe_float(st_node.attrib.get("value"), -1.0) * 1000.0, 1)
        if abs(cur_ms - patch["old_start_ms"]) > 0.15:
            raise ValueError(f"Cancel window drift on {filename}:{patch['action_id']} ({cur_ms} vs {patch['old_start_ms']} ms)")
        new_sec_str = format((Decimal(str(patch["new_start_ms"])) / Decimal("1000")).normalize(), "f")
        editor.replace_value(st_node, new_sec_str)
        applied += 1
    return editor.render(), applied


def build_overlay_bundle(rules: dict[str, Any], target_resource_dir: Path, overlay_dir: Path) -> dict[str, Any]:
    """Idempotently build an overlay bundle (metadata rules outside Resource/ + physical Action/Player/*.xml byte patches)."""
    overlay_dir.mkdir(parents=True, exist_ok=True)
    manifest_entries: dict[str, dict[str, str]] = {}

    # 1. Emit declarative rules JSON into build metadata dir (NOT inside Resource/ because JFZR.exe never loads JSON there)
    metadata_rel = "metadata/P5ActionCombatRules.json"
    rules_bytes = deterministic_json_bytes(
        {
            "schema_version": rules["schema_version"],
            "engine_contract": rules["engine_contract"],
            "category_profiles": rules["category_profiles"],
            "ai_difficulty_gradient": rules["ai_difficulty_gradient"],
            "dash_cancel_xml_patches": rules["dash_cancel_xml_patches"],
        }
    )
    out_rules_file = overlay_dir / metadata_rel
    out_rules_file.parent.mkdir(parents=True, exist_ok=True)
    out_rules_file.write_bytes(rules_bytes)

    # 2. Patch any physical Action/Player/*.xml files present in target_resource_dir
    player_dir = target_resource_dir / "Common/Database/Action/Player"
    if player_dir.is_dir():
        for xml_file in sorted(player_dir.glob("*.xml")):
            before = xml_file.read_bytes()
            after, count = apply_dash_cancel_patch_to_xml_bytes(before, xml_file.name, rules["dash_cancel_xml_patches"])
            if count > 0 and after != before:
                rel = f"Common/Database/Action/Player/{xml_file.name}"
                dst = overlay_dir / "Resource" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(after)
                manifest_entries[rel] = {
                    "before_sha256": sha256_bytes(before),
                    "after_sha256": sha256_bytes(after),
                }

    manifest = {
        "schema_version": 5,
        "metadata_file": metadata_rel,
        "metadata_sha256": sha256_bytes(rules_bytes),
        "metadata_install_policy": "build-artifact-only (never copied into game Resource/)",
        "patched_files": manifest_entries,
    }
    (overlay_dir / "p5-overlay-manifest.json").write_bytes(deterministic_json_bytes(manifest))
    return manifest


def apply_overlay_bundle(game_root: Path, overlay_dir: Path, backup_dir: Path) -> dict[str, Any]:
    """Idempotently apply an overlay bundle with fail-closed tamper checks and lossless backup."""
    manifest = json.loads((overlay_dir / "p5-overlay-manifest.json").read_text(encoding="utf-8"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    res_root = game_root / "Resource"

    # Pre-validate all targets fail-closed before writing
    operations: list[tuple[str, Path, bytes | None, bytes]] = []
    for rel, hashes in sorted(manifest["patched_files"].items()):
        target = res_root / rel
        if not target.is_file():
            raise FileNotFoundError(f"Missing target file for apply: {target}")
        cur = target.read_bytes()
        cur_sha = sha256_bytes(cur)
        if cur_sha == hashes["after_sha256"]:
            continue  # Already applied (idempotent)
        if cur_sha != hashes["before_sha256"]:
            raise ValueError(f"Refusing to overwrite modified file {rel}: sha256={cur_sha}")
        new_bytes = (overlay_dir / "Resource" / rel).read_bytes()
        operations.append((rel, target, cur, new_bytes))

    backup_meta_path = backup_dir / "p5-backup-manifest.json"
    if not backup_meta_path.is_file():
        bmeta = {
            "schema_version": 5,
            "metadata_file": manifest.get("metadata_file", ""),
            "metadata_sha256": manifest.get("metadata_sha256", ""),
            "patched_files": manifest["patched_files"],
        }
        for rel, _target, orig_bytes, _new_bytes in operations:
            if orig_bytes is not None:
                bfile = backup_dir / "Original" / rel
                bfile.parent.mkdir(parents=True, exist_ok=True)
                bfile.write_bytes(orig_bytes)
        backup_meta_path.write_bytes(deterministic_json_bytes(bmeta))

    for _rel, target, _orig_bytes, new_bytes in operations:
        target.write_bytes(new_bytes)
    return {"applied_xml_files": len(operations), "resource_json_written": False}


def rollback_overlay_bundle(game_root: Path, backup_dir: Path) -> dict[str, Any]:
    """Idempotently and losslessly restore original bytes from backup_dir; fail-closed on tamper."""
    bmeta = json.loads((backup_dir / "p5-backup-manifest.json").read_text(encoding="utf-8"))
    res_root = game_root / "Resource"

    restores: list[tuple[Path, bytes]] = []
    for rel, hashes in sorted(bmeta["patched_files"].items()):
        target = res_root / rel
        if not target.is_file():
            raise FileNotFoundError(f"Target missing during rollback: {target}")
        cur_sha = sha256_bytes(target.read_bytes())
        if cur_sha == hashes["before_sha256"]:
            continue  # Already rolled back (idempotent)
        if cur_sha != hashes["after_sha256"]:
            raise ValueError(f"Tampered file detected during rollback on {rel}: sha256={cur_sha}")
        orig = (backup_dir / "Original" / rel).read_bytes()
        if sha256_bytes(orig) != hashes["before_sha256"]:
            raise ValueError(f"Corrupted backup for {rel}")
        restores.append((target, orig))

    # Support cleaning up legacy backups that wrote declarative_file into Resource/
    legacy_decl = bmeta.get("declarative_file")
    legacy_target = (res_root / legacy_decl) if legacy_decl else None
    if legacy_target is not None and legacy_target.is_file():
        if sha256_bytes(legacy_target.read_bytes()) != bmeta.get("declarative_after_sha256"):
            raise ValueError("Tampered legacy declarative rules file detected during rollback")

    for target, orig in restores:
        target.write_bytes(orig)
    if legacy_target is not None and legacy_target.is_file() and not bmeta.get("declarative_existed_before", False):
        legacy_target.unlink()
    return {"restored_xml_files": len(restores), "clean_rollback": True}


def run_self_verification(rules: dict[str, Any]) -> dict[str, Any]:
    """Verify 32-class completeness, monotonicity, UTF-16LE BOM byte-preservation, idempotency, and rollback."""
    ev = rules["source_evidence"]
    assert ev["player_action_files"] == 32, f"Expected 32 player files, got {ev['player_action_files']}"
    assert len(rules["player_classes_summary"]) == 32, f"Expected 32 summarized player XMLs, got {len(rules['player_classes_summary'])}"
    assert ev["player_total_actions"] == 3130, f"Expected 3130 player actions across 32 XMLs, got {ev['player_total_actions']}"
    assert ev["player_total_actions"] >= 3000, "Unexpectedly low player action count"
    for cat in ARCHETYPES:
        assert ev["player_category_totals"][cat] > 0, f"Empty category: {cat}"

    # Verify AI 5-difficulty strict monotonicity
    ai = rules["ai_difficulty_gradient"]
    assert ai["attack_desire_threshold"] == sorted(ai["attack_desire_threshold"])
    assert len(set(ai["attack_desire_threshold"])) == 5
    assert ai["cooldown_speedup_rate"] == sorted(ai["cooldown_speedup_rate"])
    assert len(set(ai["cooldown_speedup_rate"])) == 5
    assert ai["effective_cooldown_multiplier"] == sorted(ai["effective_cooldown_multiplier"], reverse=True)

    # Verify idempotent build + apply + rollback + tamper rejection on a synthetic UTF-16LE BOM fixture
    sample_xml = (
        '<?xml version="1.0" encoding="utf-16"?>\r\n'
        '<allm version="(0,0)">\r\n'
        '  <!-- Preserve comment & CRLF -->\r\n'
        '  <Actions type="array">\r\n'
        '    <item type="Apple::Sdb::ActionInfo">\r\n'
        '      <Id type="wstring" value="WolfDownAttack_End" />\r\n'
        '      <PlayTime type="float" value="1.10" />\r\n'
        '    </item>\r\n'
        '  </Actions>\r\n'
        '  <ActionCommands type="array">\r\n'
        '    <item type="Apple::Sdb::ActionCommand">\r\n'
        '      <Id type="wstring" value="WolfDownAttack_End" />\r\n'
        '      <LinkedActions type="array">\r\n'
        '        <item type="Apple::Sdb::ActionCommand::LinkedAction">\r\n'
        '          <Command type="wstring" value="Dash" />\r\n'
        '          <NextActionId type="wstring" value="FastRun" />\r\n'
        '          <StartTime type="float" value="0.7" />\r\n'
        '          <EndTime type="float" value="-1" />\r\n'
        '          <ChangeTime type="float" value="-1" />\r\n'
        '        </item>\r\n'
        '      </LinkedActions>\r\n'
        '    </item>\r\n'
        '  </ActionCommands>\r\n'
        '</allm>\r\n'
    )
    utf16_bytes = b"\xff\xfe" + sample_xml.encode("utf-16-le")
    fixture_rules = dict(rules)
    fixture_rules["dash_cancel_xml_patches"] = [
        {
            "action_id": "WolfDownAttack_End",
            "category": "heavy_breaker",
            "command": "Dash",
            "file": "Thief.xml",
            "new_start_ms": 670.0,
            "next_action": "FastRun",
            "old_start_ms": 700.0,
        }
    ]

    with tempfile.TemporaryDirectory(prefix="p5-action-sem-") as tmp:
        root = Path(tmp)
        game = root / "game"
        thief_path = game / "Resource/Common/Database/Action/Player/Thief.xml"
        thief_path.parent.mkdir(parents=True, exist_ok=True)
        thief_path.write_bytes(utf16_bytes)

        ov1 = root / "ov1"
        ov2 = root / "ov2"
        m1 = build_overlay_bundle(fixture_rules, game / "Resource", ov1)
        m2 = build_overlay_bundle(fixture_rules, game / "Resource", ov2)
        assert m1 == m2, "Overlay build is not idempotent"
        for p in ov1.rglob("*"):
            if p.is_file():
                rel = p.relative_to(ov1)
                assert p.read_bytes() == (ov2 / rel).read_bytes(), f"Non-deterministic bytes on {rel}"

        bkp = root / "backup"
        apply_res = apply_overlay_bundle(game, ov1, bkp)
        assert apply_res["resource_json_written"] is False
        assert not (game / "Resource/Common/Script/P5ActionCombatRules.json").exists()
        assert (ov1 / "metadata/P5ActionCombatRules.json").is_file()
        patched_bytes = thief_path.read_bytes()
        assert patched_bytes.startswith(b"\xff\xfe"), "UTF-16LE BOM lost"
        assert "<!-- Preserve comment & CRLF -->".encode("utf-16-le") in patched_bytes
        assert 'value="0.67"'.encode("utf-16-le") in patched_bytes

        # Idempotent second apply
        apply_overlay_bundle(game, ov1, bkp)
        assert thief_path.read_bytes() == patched_bytes

        # Lossless rollback (twice for idempotency)
        rollback_overlay_bundle(game, bkp)
        rollback_overlay_bundle(game, bkp)
        assert thief_path.read_bytes() == utf16_bytes, "Rollback was not byte-identical"

        # Tamper rejection check
        thief_path.write_bytes(utf16_bytes + b"\x00\x00")
        tamper_caught = False
        try:
            apply_overlay_bundle(game, ov1, bkp)
        except ValueError:
            tamper_caught = True
        assert tamper_caught, "Failed to reject tampered XML file"

    return {
        "verified": True,
        "player_files": ev["player_action_files"],
        "player_actions": ev["player_total_actions"],
        "active_combat_actions": ev["player_active_combat_actions"],
        "categories": ev["player_category_totals"],
        "npc_boss_files": rules["monster_boss_summary"]["npc_boss_action_files"],
        "npc_boss_actions": rules["monster_boss_summary"]["npc_boss_total_actions"],
        "idempotent_build_apply_rollback": True,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")

    g = sub.add_parser("generate", help="Analyze all 32 player XMLs + SDBs and write p5-action-combat-rules.json")
    g.add_argument("--resource", type=Path, default=DEFAULT_RESOURCE)
    g.add_argument("--db", type=Path, default=DEFAULT_DB)
    g.add_argument("--sdb-dir", type=Path, default=DEFAULT_SDB_DIR)
    g.add_argument("--out", type=Path, default=DEFAULT_RULES_OUT)
    g.add_argument("--verify", action="store_true")

    v = sub.add_parser("verify", help="Verify generated rules, 32-class coverage, idempotency, and lossless rollback")
    v.add_argument("--rules", type=Path, default=DEFAULT_RULES_OUT)

    b = sub.add_parser("build", help="Build idempotent overlay directory from rules")
    b.add_argument("--rules", type=Path, default=DEFAULT_RULES_OUT)
    b.add_argument("--resource", type=Path, required=True)
    b.add_argument("--overlay", type=Path, required=True)

    a = sub.add_parser("apply", help="Apply overlay bundle to game root with backup")
    a.add_argument("--game-root", type=Path, required=True)
    a.add_argument("--overlay", type=Path, required=True)
    a.add_argument("--backup", type=Path, required=True)

    rb = sub.add_parser("rollback", help="Losslessly rollback overlay bundle from backup")
    rb.add_argument("--game-root", type=Path, required=True)
    rb.add_argument("--backup", type=Path, required=True)

    args = ap.parse_args(argv)
    cmd = args.cmd or "generate"

    if cmd == "generate":
        rules = analyze_all_actions(args.resource, args.db, args.sdb_dir)
        out_bytes = deterministic_json_bytes(rules)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(out_bytes)
        summary = {"status": "generated", "out": str(args.out), "sha256": sha256_bytes(out_bytes)}
        if args.verify:
            summary["verification"] = run_self_verification(rules)
        print(json.dumps(summary, ensure_ascii=False))
        return 0

    if cmd == "verify":
        rules = unpack_rules_lossless(json.loads(args.rules.read_text(encoding="utf-8")))
        res = run_self_verification(rules)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if cmd == "build":
        rules = unpack_rules_lossless(json.loads(args.rules.read_text(encoding="utf-8")))
        manifest = build_overlay_bundle(rules, args.resource, args.overlay)
        print(json.dumps(manifest, ensure_ascii=False))
        return 0

    if cmd == "apply":
        res = apply_overlay_bundle(args.game_root, args.overlay, args.backup)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if cmd == "rollback":
        res = rollback_overlay_bundle(args.game_root, args.backup)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    raise ValueError(f"Unknown command: {cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
