#!/usr/bin/env python3
"""Deterministic, Idempotent, Rollback-Capable 3-Tier VFX Overlay Compiler (Phase 5 S06).

Builds, verifies, applies, and rolls back 3 VFX tiers:
  1) cinematic-clarity
  2) esports-144hz
  3) handheld-eco

Enforces 100% Boss/Raid red-circle & AOE telegraph preservation, preserves original
UTF-16LE / UTF-8 BOMs and CRLF line terminators via Expat byte-span editing, validates
XML well-formedness on every output, and uses pure pathlib + atomic os.replace.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid
from xml.parsers import expat
import xml.etree.ElementTree as ET
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULES = REPO_ROOT / "config" / "p5-vfx-rules.json"


def _discover_resource_root() -> Path:
    candidates: list[Path] = []
    env_res = os.environ.get("KRITIKA_RESOURCE_DIR")
    if env_res:
        candidates.append(Path(env_res))
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    if env_root:
        candidates.append(Path(env_root) / "Resource")
    candidates.extend([
        REPO_ROOT / "Resource",
        REPO_ROOT.parent / "Resource",
        REPO_ROOT.parents[2] / "Resource" if len(REPO_ROOT.parents) > 2 else REPO_ROOT / "Resource",
        Path(r"E:\疾风之刃\Resource"),
    ])
    for cand in candidates:
        if (cand / "Common" / "Database" / "AoeVisualInfo.xml").is_file():
            return cand
    return Path(r"E:\疾风之刃\Resource")


DEFAULT_RES = _discover_resource_root()
DEFAULT_APPLEMAIN = DEFAULT_RES / "AppleMain"

MANIFEST_NAME = "p5_vfx_overlay.manifest.json"
CUSTOM_OPTION_PATCH_NAME = "CustomOptionPatch.xml"
SHA256_LIST_NAME = "p5_vfx_overlay.sha256"
SUITE_MANIFEST_NAME = "p5_vfx_suite.manifest.json"
BACKUP_DIR_REL = "vfx_overlay_backups"
ACTIVE_JOURNAL_NAME = "active_journal.json"
LOCK_DIR_NAME = ".p5-vfx-overlay.lock"

TIERS = ("cinematic-clarity", "esports-144hz", "handheld-eco")
MAX_XML_BYTES = 16 * (1 << 20)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def ensure_real_path(path: Path) -> Path:
    resolved = Path(os.path.abspath(path))
    for ancestor in (*reversed(resolved.parents), resolved):
        try:
            st = ancestor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError(f"Symlink or reparse point refused: {ancestor}")
    return resolved


def checked_rel_child(root: Path, rel_posix: str) -> Path:
    if not rel_posix or "\\" in rel_posix or ":" in rel_posix or rel_posix.startswith("/"):
        raise ValueError(f"Unsafe relative path: {rel_posix!r}")
    cur = root
    for part in rel_posix.split("/"):
        if part in ("", ".", ".."):
            raise ValueError(f"Unsafe path component in {rel_posix!r}")
        cur = cur / part
        try:
            st = cur.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError(f"Symlink or reparse component refused: {cur}")
    return cur


def pathlib_remove_tree(target: Path) -> None:
    """Pure pathlib post-order directory tree removal (no shutil.rmtree)."""
    target = ensure_real_path(target)
    if not target.exists():
        return
    if target.is_file():
        target.unlink()
        return
    entries = sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True)
    for item in entries:
        st = item.lstat()
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Refusing symlink inside managed directory: {item}")
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            item.rmdir()
    target.rmdir()


def atomic_write_bytes(dest: Path, payload: bytes) -> None:
    dest = ensure_real_path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".p5vfx-{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


@contextmanager
def directory_lock(lock_parent: Path):
    lock_parent = ensure_real_path(lock_parent)
    lock_parent.mkdir(parents=True, exist_ok=True)
    lock_dir = lock_parent / LOCK_DIR_NAME
    try:
        lock_dir.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"Concurrent VFX overlay operation locked at {lock_dir}") from exc
    try:
        yield
    finally:
        if lock_dir.exists():
            lock_dir.rmdir()


# ---------------------------------------------------------------------------
# Byte-Preserving Expat XML Span Editor
# ---------------------------------------------------------------------------

def _reject_dtd(*_args: Any) -> None:
    raise ValueError("XML DTD and external entities are prohibited")


class XmlByteEditor:
    """Edits exact attribute value spans in UTF-16LE or UTF-8 BOM XML without re-serializing."""

    def __init__(self, raw: bytes, label: str):
        if len(raw) > MAX_XML_BYTES:
            raise ValueError(f"Oversized XML ({len(raw)} bytes): {label}")
        if raw.startswith(b"\xfe\xff"):
            raise ValueError(f"Unsupported UTF-16BE BOM: {label}")
        self.raw = raw
        self.label = label
        if raw.startswith(b"\xff\xfe"):
            self.bom = b"\xff\xfe"
            self.encoding = "utf-16-le"
            self.encoding_label = "utf-16le"
        elif raw.startswith(b"\xef\xbb\xbf"):
            self.bom = b"\xef\xbb\xbf"
            self.encoding = "utf-8"
            self.encoding_label = "utf-8-sig"
        else:
            self.bom = b""
            self.encoding = "utf-8"
            self.encoding_label = "utf-8"

        decoded = raw[len(self.bom) :].decode(self.encoding)
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", decoded, re.IGNORECASE):
            raise ValueError(f"Prohibited DTD/ENTITY in {label}")

        self.gt_bytes = ">".encode(self.encoding)
        self.step = len(self.gt_bytes)
        self.edits: dict[tuple[int, int], bytes] = {}

        offsets: list[int] = []
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = _reject_dtd
        parser.ExternalEntityRefHandler = _reject_dtd
        parser.StartElementHandler = lambda _name, _attrs: offsets.append(parser.CurrentByteIndex)
        parser.Parse(raw, True)

        self.root = ET.fromstring(raw)
        nodes = list(self.root.iter())
        if len(offsets) != len(nodes):
            raise ValueError(f"Expat/ElementTree node count mismatch in {label}")
        self.node_offsets = {id(node): off for node, off in zip(nodes, offsets)}

    def set_value_attr(self, node: ET.Element, new_value: str) -> None:
        start = self.node_offsets[id(node)]
        end = self.raw.find(self.gt_bytes, start)
        while end >= 0 and ((end - start) % self.step != 0):
            end = self.raw.find(self.gt_bytes, end + 1)
        if end < 0:
            raise ValueError(f"Unterminated tag for <{node.tag}> in {self.label}")
        tag_text = self.raw[start : end + self.step].decode(self.encoding)
        m = re.search(r"""\bvalue\s*=\s*(["'])([^"'<>]*)\1""", tag_text)
        if m is None or m.group(2) != node.get("value"):
            raise ValueError(f"Cannot isolate value attribute span on <{node.tag}> in {self.label}")
        lo = start + len(tag_text[: m.start(2)].encode(self.encoding))
        hi = start + len(tag_text[: m.end(2)].encode(self.encoding))
        span = (lo, hi)
        if span in self.edits:
            raise ValueError(f"Duplicate XML span edit on <{node.tag}> in {self.label}")
        self.edits[span] = new_value.encode(self.encoding)

    def build_validated_bytes(self) -> bytes:
        chunks: list[bytes] = []
        cursor = 0
        for (lo, hi), replacement in sorted(self.edits.items()):
            if lo < cursor:
                raise ValueError(f"Overlapping byte edits in {self.label}")
            chunks.append(self.raw[cursor:lo])
            chunks.append(replacement)
            cursor = hi
        chunks.append(self.raw[cursor:])
        out = b"".join(chunks)

        # Verify BOM preserved, CRLF integrity preserved, and well-formed XML
        if self.bom and not out.startswith(self.bom):
            raise ValueError(f"BOM corrupted in {self.label}")
        text = out[len(self.bom) :].decode(self.encoding)
        if re.search(r"(?<!\r)\n|\r(?!\n)", text):
            raise ValueError(f"Mixed/non-CRLF line endings introduced in {self.label}")
        ET.fromstring(out)
        return out


# ---------------------------------------------------------------------------
# Boss / Danger AOE Readability Invariant Verifier
# ---------------------------------------------------------------------------

def verify_boss_aoe_invariants(resource_root: Path, rules: dict[str, Any]) -> dict[str, Any]:
    wl = rules["boss_aoe_protection_whitelist"]
    verified_files: dict[str, str] = {}
    for rel_path, meta in sorted(wl["immutable_files"].items()):
        p = checked_rel_child(resource_root, rel_path)
        if not p.is_file():
            raise ValueError(f"Protected Boss/AOE file missing from Resource: {rel_path}")
        raw = p.read_bytes()
        digest = sha256_bytes(raw)
        if digest != meta["sha256"]:
            raise ValueError(
                f"Protected Boss/AOE file SHA-256 mismatch on {rel_path}: expected {meta['sha256']}, got {digest}"
            )
        verified_files[rel_path] = digest

    # Semantic verification of AoeVisualInfo.xml & BuffFloorInfo.xml IDs
    aoe_editor = XmlByteEditor(
        checked_rel_child(resource_root, "Common/Database/AoeVisualInfo.xml").read_bytes(),
        "AoeVisualInfo.xml",
    )
    found_aoe_ids = [
        item.find("Id").get("value", "")
        for item in aoe_editor.root.findall(".//AoeVisualInfos/item")
        if item.find("Id") is not None
    ]
    found_gauge_ids = [
        item.find("key").get("value", "")
        for item in aoe_editor.root.findall(".//JustTimeGaugeInfo/item")
        if item.find("key") is not None
    ]
    if sorted(found_aoe_ids) != sorted(wl["protected_aoe_visual_ids"]):
        raise ValueError("AoeVisualInfos whitelist drift detected")
    if sorted(found_gauge_ids) != sorted(wl["protected_just_time_gauge_ids"]):
        raise ValueError("JustTimeGaugeInfo whitelist drift detected")

    bf_editor = XmlByteEditor(
        checked_rel_child(resource_root, "Common/Database/BuffFloorInfo.xml").read_bytes(),
        "BuffFloorInfo.xml",
    )
    active_bf_ids = [
        item.find("Id").get("value", "")
        for item in bf_editor.root.findall(".//BuffFloorInfos/item")
        if item.find("EffectPath") is not None and item.find("EffectPath").get("value", "") != ""
    ]
    if sorted(active_bf_ids) != sorted(wl["protected_buff_floor_ids"]):
        raise ValueError("BuffFloorInfo active visual zone whitelist drift detected")

    return {
        "immutable_file_sha256": verified_files,
        "protected_aoe_elements_verified": len(found_aoe_ids),
        "protected_just_time_gauges_verified": len(found_gauge_ids),
        "protected_buff_floor_zones_verified": len(active_bf_ids),
    }


# ---------------------------------------------------------------------------
# Per-File Deterministic Tier Transformers
# ---------------------------------------------------------------------------

def transform_damage_font(raw: bytes, cfg: dict[str, Any]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, "DamageFontInfo.xml")
    edit_count = 0
    max_dec = int(cfg["max_print_decimals"])
    for item in ed.root.findall(".//DamageFonts/item"):
        val = item.find("value")
        if val is None:
            continue
        for tag, new_v in (
            ("PlayTime", str(cfg["play_time_seconds"])),
            ("PositionRandomRange", str(cfg["position_random_range"])),
            ("StandardSize", str(cfg["standard_size"])),
        ):
            el = val.find(tag)
            if el is not None and el.get("value") != new_v:
                ed.set_value_attr(el, new_v)
                edit_count += 1
        for unit in val.findall(".//SimplifyInfos/item/value/NumericUnitInfos/item"):
            dec_el = unit.find("PrintDecimals")
            if dec_el is not None:
                cur_dec = int(dec_el.get("value", "0"))
                capped = min(cur_dec, max_dec)
                if str(capped) != dec_el.get("value"):
                    ed.set_value_attr(dec_el, str(capped))
                    edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


def transform_outline_info(raw: bytes, cfg: dict[str, Any]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, "OutlineInfo.xml")
    edit_count = 0
    target_dur = str(cfg["duration_seconds"])
    normal_sz = Decimal(str(cfg["normal_size"]))
    burst_max_sz = Decimal(str(cfg["burst_max_size"]))
    burst_max_vel = Decimal(str(cfg["burst_max_velocity"]))
    expected_red = cfg["preserve_boss_red_rgba"]

    for item in ed.root.findall(".//OutlineInfos/item"):
        col_el = item.find("Color")
        if col_el is None or col_el.get("value") != expected_red:
            raise ValueError("Refusing to alter unexpected OutlineInfo Color; Boss red alert color must remain intact")
        dur_el = item.find("Duration")
        if dur_el is not None and dur_el.get("value") != target_dur:
            ed.set_value_attr(dur_el, target_dur)
            edit_count += 1
        sz_el = item.find("Size")
        if sz_el is not None:
            cur_sz = Decimal(sz_el.get("value", "1.0"))
            new_sz = burst_max_sz if cur_sz > Decimal("2.0") else normal_sz
            new_sz_s = format(new_sz, "f")
            if sz_el.get("value") != new_sz_s:
                ed.set_value_attr(sz_el, new_sz_s)
                edit_count += 1
        t_items = item.findall(".//Params/item")
        for idx, t_node in enumerate(t_items):
            vel_el = t_node.find("VelocityOnSize")
            if vel_el is not None:
                cur_vel = Decimal(vel_el.get("value", "0"))
                if cur_vel > burst_max_vel:
                    new_v_s = str(int(burst_max_vel))
                    ed.set_value_attr(vel_el, new_v_s)
                    edit_count += 1
            # Update final segment EndTime to match new Duration
            if idx == len(t_items) - 1:
                end_el = t_node.find("EndTime")
                if end_el is not None and end_el.get("value") != target_dur:
                    ed.set_value_attr(end_el, target_dur)
                    edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


def transform_dev_option(raw: bytes, cfg: dict[str, str]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, "DevOptionInfo.xml")
    dev = ed.root.find("DevOptionInfo")
    if dev is None:
        raise ValueError("Missing <DevOptionInfo> root child")
    # Safety guard: combat HP bar, hit numbers, and collision must NEVER be disabled
    for must_true in ("ShowHpChanged", "ShowHpBar", "ShowVisualRuntimeEffect"):
        node = dev.find(must_true)
        if node is None or node.get("value") != "true":
            raise ValueError(f"Safety check failed on DevOptionInfo.{must_true}")
    bypass = dev.find("ByPassCollisionProcess")
    if bypass is None or bypass.get("value") != "false":
        raise ValueError("ByPassCollisionProcess must remain false")

    edit_count = 0
    for tag, new_val in sorted(cfg.items()):
        node = dev.find(tag)
        if node is None:
            raise ValueError(f"Missing verified DevOptionInfo tag: {tag}")
        if node.get("value") != new_val:
            ed.set_value_attr(node, new_val)
            edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


def transform_footprints(raw: bytes, cfg: dict[str, Any]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, "FootprintEffects.xml")
    mult = Decimal(str(cfg["interval_multiplier"]))
    new_scale = str(cfg["effect_scale"])
    edit_count = 0
    # Edit ONLY <EffectInfoList> visual dust particles; <SoundInfoList> footstep audio stays untouched!
    for eff_info in ed.root.findall(".//EffectInfoList/item"):
        iv_el = eff_info.find("Interval")
        if iv_el is not None:
            old_iv = Decimal(iv_el.get("value", "0.265"))
            scaled = (old_iv * mult).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            scaled_s = format(scaled.normalize(), "f")
            if iv_el.get("value") != scaled_s:
                ed.set_value_attr(iv_el, scaled_s)
                edit_count += 1
        sc_el = eff_info.find("EffectScale")
        if sc_el is not None and sc_el.get("value") != new_scale:
            ed.set_value_attr(sc_el, new_scale)
            edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


def transform_option_preset(raw: bytes, filename: str, overrides: dict[str, str]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, filename)
    opt = ed.root.find("Option")
    if opt is None:
        raise ValueError(f"Missing <Option> node in {filename}")
    edit_count = 0
    for key, new_val in sorted(overrides.items()):
        matches = opt.findall(key)
        if len(matches) != 1:
            raise ValueError(f"Expected exactly 1 <{key}> in {filename}, found {len(matches)}")
        node = matches[0]
        if node.get("value") != str(new_val):
            ed.set_value_attr(node, str(new_val))
            edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


def transform_cards_lod(raw: bytes, lod_cfg: dict[str, str]) -> tuple[bytes, str, int]:
    ed = XmlByteEditor(raw, "Cards.xml")
    gen = ed.root.find("General")
    if gen is None:
        raise ValueError("Missing <General> section in Cards.xml")
    edit_count = 0
    for section_name in ("Ultra", "High", "Medium", "Low"):
        sec = gen.find(section_name)
        if sec is None:
            continue
        for tag, new_val in sorted(lod_cfg.items()):
            node = sec.find(tag)
            if node is not None and node.get("value") != str(new_val):
                ed.set_value_attr(node, str(new_val))
                edit_count += 1
    return ed.build_validated_bytes(), ed.encoding_label, edit_count


# ---------------------------------------------------------------------------
# Build, Verify, Apply & Rollback Engine
# ---------------------------------------------------------------------------

def resolve_source_inputs(resource_root: Path, applemain_root: Path | None) -> dict[str, Path]:
    resource_root = ensure_real_path(resource_root)
    am_dir = ensure_real_path(applemain_root) if applemain_root else (resource_root / "AppleMain")
    if not (am_dir / "DefaultHigh.xml").is_file() and DEFAULT_APPLEMAIN.is_dir():
        am_dir = ensure_real_path(DEFAULT_APPLEMAIN)

    sources = {
        "Common/Database/DamageFontInfo.xml": checked_rel_child(resource_root, "Common/Database/DamageFontInfo.xml"),
        "Common/Database/OutlineInfo.xml": checked_rel_child(resource_root, "Common/Database/OutlineInfo.xml"),
        "Common/Database/DevOptionInfo.xml": checked_rel_child(resource_root, "Common/Database/DevOptionInfo.xml"),
        "Common/Database/Effect/FootprintEffects.xml": checked_rel_child(resource_root, "Common/Database/Effect/FootprintEffects.xml"),
        "AppleMain/DefaultHigh.xml": checked_rel_child(am_dir, "DefaultHigh.xml"),
        "AppleMain/DefaultMedium.xml": checked_rel_child(am_dir, "DefaultMedium.xml"),
        "AppleMain/DefaultLow.xml": checked_rel_child(am_dir, "DefaultLow.xml"),
        "AppleMain/Cards.xml": checked_rel_child(am_dir, "Cards.xml"),
    }
    for rel, path in sources.items():
        if not path.is_file():
            raise ValueError(f"Required VFX source XML missing ({rel}): {path}")
    return sources


def build_custom_option_patch_xml(tier_id: str, custom_opts: dict[str, str]) -> bytes:
    """Emit a clean UTF-8 XML descriptor for recommended_custom_option_infos.

    Preserves player keybindings inside option.xml <CustomOption> while making the
    tier's party/pet/alpha custom option values first-class, hash-verified bundle artifacts.
    """
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<CustomOptionPatch schema="1" tier="{tier_id}" target="option.xml:/allm/Option/CustomOption/OptionInfos">',
        '  <!-- Apply only under <OptionInfos> without touching <InputCommand> player keybindings. -->',
    ]
    for key, val in sorted(custom_opts.items()):
        lines.append(f'  <item key="{key}" value="{val}" />')
    lines.append("</CustomOptionPatch>")
    payload = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    ET.fromstring(payload)
    return payload


def compile_tier_in_memory(
    tier_id: str,
    rules: dict[str, Any],
    rules_sha256: str,
    resource_root: Path,
    applemain_root: Path | None,
) -> tuple[dict[str, bytes], bytes, bytes, bytes, dict[str, Any]]:
    if tier_id not in rules["tiers"]:
        raise ValueError(f"Unknown VFX tier: {tier_id!r}; choose from {TIERS}")
    invariants = verify_boss_aoe_invariants(resource_root, rules)
    protected_rels = set(rules["boss_aoe_protection_whitelist"]["immutable_files"].keys())
    sources = resolve_source_inputs(resource_root, applemain_root)

    tcfg = rules["tiers"][tier_id]
    compiled_files: dict[str, bytes] = {}
    manifest_rows: list[dict[str, Any]] = []

    for rel_path, src_path in sorted(sources.items()):
        if rel_path in protected_rels:
            raise ValueError(f"CRITICAL VIOLATION: attempted to include protected Boss/AOE file {rel_path}")
        orig_raw = src_path.read_bytes()
        if rel_path.endswith("DamageFontInfo.xml"):
            new_raw, enc, edits = transform_damage_font(orig_raw, tcfg["damage_font"])
        elif rel_path.endswith("OutlineInfo.xml"):
            new_raw, enc, edits = transform_outline_info(orig_raw, tcfg["outline"])
        elif rel_path.endswith("DevOptionInfo.xml"):
            new_raw, enc, edits = transform_dev_option(orig_raw, tcfg["dev_option"])
        elif rel_path.endswith("FootprintEffects.xml"):
            new_raw, enc, edits = transform_footprints(orig_raw, tcfg["footprint"])
        elif rel_path.endswith(("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml")):
            new_raw, enc, edits = transform_option_preset(orig_raw, Path(rel_path).name, tcfg["option_preset_overrides"])
        elif rel_path.endswith("Cards.xml"):
            new_raw, enc, edits = transform_cards_lod(orig_raw, tcfg["cards_general_lod"])
        else:
            raise ValueError(f"Unhandled source target: {rel_path}")

        compiled_files[rel_path] = new_raw
        manifest_rows.append({
            "edits_applied": edits,
            "encoding": enc,
            "original_bytes": len(orig_raw),
            "original_sha256": sha256_bytes(orig_raw),
            "overlay_bytes": len(new_raw),
            "overlay_sha256": sha256_bytes(new_raw),
            "path": rel_path,
        })

    custom_opts = tcfg.get("recommended_custom_option_infos", {})
    custom_patch_bytes = build_custom_option_patch_xml(tier_id, custom_opts)
    custom_patch_sha = sha256_bytes(custom_patch_bytes)

    manifest_doc = {
        "boss_aoe_invariants": invariants,
        "custom_option_patch": {
            "bytes": len(custom_patch_bytes),
            "file": CUSTOM_OPTION_PATCH_NAME,
            "keys": sorted(custom_opts.keys()),
            "sha256": custom_patch_sha,
        },
        "display_name": tcfg["display_name"],
        "fast_overlay_precedence_note": (
            "If KritikaLauncher.exe is launched with --fast-overlay, kritika_test/fast_overlay_p4 (path_6) "
            "shadows Resource/AppleMain/Default{High,Medium,Low}.xml. Regenerate fast_overlay_p4 after applying "
            "this VFX tier or launch without --fast-overlay so Default*.xml changes take effect."
        ),
        "files": manifest_rows,
        "phase": "P5-S06-VFX-Shader-Lab",
        "recommended_custom_option_infos": custom_opts,
        "rules_sha256": rules_sha256,
        "schema": 1,
        "tier": tier_id,
    }
    manifest_bytes = canonical_json_bytes(manifest_doc)
    sha_lines = [f"{row['overlay_sha256']}  Resource/{row['path']}" for row in manifest_rows]
    sha_lines.append(f"{custom_patch_sha}  {CUSTOM_OPTION_PATCH_NAME}")
    sha_lines.append(f"{sha256_bytes(manifest_bytes)}  {MANIFEST_NAME}")
    sha_list_bytes = ("\n".join(sha_lines) + "\n").encode("utf-8")
    return compiled_files, custom_patch_bytes, manifest_bytes, sha_list_bytes, manifest_doc


def verify_overlay_dir(overlay_dir: Path) -> dict[str, Any]:
    overlay_dir = ensure_real_path(overlay_dir)
    manifest_path = checked_rel_child(overlay_dir, MANIFEST_NAME)
    sha_path = checked_rel_child(overlay_dir, SHA256_LIST_NAME)
    if not manifest_path.is_file() or not sha_path.is_file():
        raise ValueError(f"Missing manifest or sha256 file in {overlay_dir}")

    manifest_raw = manifest_path.read_bytes()
    manifest = json.loads(manifest_raw.decode("utf-8"))
    if manifest.get("schema") != 1 or manifest.get("tier") not in TIERS:
        raise ValueError("Invalid p5_vfx_overlay.manifest.json schema or tier")

    protected = set(manifest.get("boss_aoe_invariants", {}).get("immutable_file_sha256", {}).keys())
    expected_sha_lines = []
    for row in manifest["files"]:
        rel = row["path"]
        if rel in protected:
            raise ValueError(f"Protected Boss/AOE file found in overlay manifest: {rel}")
        fpath = checked_rel_child(overlay_dir, f"Resource/{rel}")
        if not fpath.is_file():
            raise ValueError(f"Missing overlay payload file: Resource/{rel}")
        raw = fpath.read_bytes()
        if len(raw) != row["overlay_bytes"] or sha256_bytes(raw) != row["overlay_sha256"]:
            raise ValueError(f"SHA-256 or byte length mismatch on Resource/{rel}")
        # Full XML well-formedness, BOM & CRLF check
        ed = XmlByteEditor(raw, rel)
        if ed.encoding_label != row["encoding"]:
            raise ValueError(f"Encoding drift on Resource/{rel}: expected {row['encoding']}, got {ed.encoding_label}")
        expected_sha_lines.append(f"{row['overlay_sha256']}  Resource/{rel}")

    custom_patch_meta = manifest.get("custom_option_patch")
    if isinstance(custom_patch_meta, dict):
        patch_name = custom_patch_meta.get("file", CUSTOM_OPTION_PATCH_NAME)
        patch_path = checked_rel_child(overlay_dir, patch_name)
        if not patch_path.is_file():
            raise ValueError(f"Missing CustomOption patch file: {patch_name}")
        patch_raw = patch_path.read_bytes()
        if len(patch_raw) != custom_patch_meta.get("bytes") or sha256_bytes(patch_raw) != custom_patch_meta.get("sha256"):
            raise ValueError(f"SHA-256 or byte length mismatch on {patch_name}")
        ET.fromstring(patch_raw)
        expected_sha_lines.append(f"{custom_patch_meta['sha256']}  {patch_name}")

    expected_sha_lines.append(f"{sha256_bytes(manifest_raw)}  {MANIFEST_NAME}")
    actual_sha_text = sha_path.read_bytes().decode("utf-8")
    if actual_sha_text != "\n".join(expected_sha_lines) + "\n":
        raise ValueError("p5_vfx_overlay.sha256 digest list mismatch")

    return {
        "verified": True,
        "tier": manifest["tier"],
        "file_count": len(manifest["files"]),
        "manifest_sha256": sha256_bytes(manifest_raw),
    }


def write_tier_overlay(
    output_dir: Path,
    tier_id: str,
    rules: dict[str, Any],
    rules_sha256: str,
    resource_root: Path,
    applemain_root: Path | None,
) -> dict[str, Any]:
    output_dir = ensure_real_path(output_dir)
    res_check = ensure_real_path(resource_root)
    if output_dir == res_check or res_check in output_dir.parents or output_dir in res_check.parents:
        raise ValueError("Overlay output directory must be disjoint from Resource input tree")

    compiled_files, custom_patch_bytes, manifest_bytes, sha_list_bytes, manifest_doc = compile_tier_in_memory(
        tier_id, rules, rules_sha256, resource_root, applemain_root
    )

    edits_total = sum(r["edits_applied"] for r in manifest_doc["files"])
    # Idempotency fast-path: if output_dir already exists and matches byte-for-byte, return cleanly!
    if output_dir.is_dir() and (output_dir / MANIFEST_NAME).is_file():
        existing_manifest = (output_dir / MANIFEST_NAME).read_bytes()
        if existing_manifest == manifest_bytes and (output_dir / SHA256_LIST_NAME).is_file():
            if (output_dir / SHA256_LIST_NAME).read_bytes() == sha_list_bytes:
                verify_res = verify_overlay_dir(output_dir)
                return {
                    "action": "idempotent-noop",
                    "edits_total": edits_total,
                    "output": str(output_dir),
                    "tier": tier_id,
                    **verify_res,
                }

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = output_dir.parent / f".p5vfx-stage-{tier_id}-{uuid.uuid4().hex}"
    prev_dir = output_dir.parent / f"{output_dir.name}.previous"
    try:
        stage_dir.mkdir(parents=True, exist_ok=False)
        for rel_path, payload in sorted(compiled_files.items()):
            dst = checked_rel_child(stage_dir, f"Resource/{rel_path}")
            atomic_write_bytes(dst, payload)
        atomic_write_bytes(checked_rel_child(stage_dir, CUSTOM_OPTION_PATCH_NAME), custom_patch_bytes)
        atomic_write_bytes(checked_rel_child(stage_dir, MANIFEST_NAME), manifest_bytes)
        atomic_write_bytes(checked_rel_child(stage_dir, SHA256_LIST_NAME), sha_list_bytes)
        verify_overlay_dir(stage_dir)

        rotated_previous = False
        if output_dir.exists():
            if prev_dir.exists():
                pathlib_remove_tree(prev_dir)
            os.replace(output_dir, prev_dir)
            rotated_previous = True
        os.replace(stage_dir, output_dir)
    finally:
        if stage_dir.exists():
            pathlib_remove_tree(stage_dir)

    verify_res = verify_overlay_dir(output_dir)
    return {
        "action": "built-and-rotated" if rotated_previous else "built",
        "tier": tier_id,
        "output": str(output_dir),
        "edits_total": sum(r["edits_applied"] for r in manifest_doc["files"]),
        **verify_res,
    }


def apply_overlay_to_game(game_root: Path, overlay_dir: Path) -> dict[str, Any]:
    game_root = ensure_real_path(game_root)
    overlay_dir = ensure_real_path(overlay_dir)
    if not game_root.is_dir():
        raise ValueError(f"Target game root does not exist: {game_root}")
    if game_root == overlay_dir or overlay_dir in game_root.parents or game_root in overlay_dir.parents:
        raise ValueError("Overlay source directory and target game root must not overlap")

    verify_overlay_dir(overlay_dir)
    manifest_raw = checked_rel_child(overlay_dir, MANIFEST_NAME).read_bytes()
    manifest = json.loads(manifest_raw.decode("utf-8"))
    rows = manifest["files"]

    backup_root = checked_rel_child(game_root, BACKUP_DIR_REL)
    baseline_dir = checked_rel_child(backup_root, "original_baseline")
    journal_path = checked_rel_child(backup_root, ACTIVE_JOURNAL_NAME)

    with directory_lock(backup_root):
        active_journal = json.loads(journal_path.read_bytes().decode("utf-8")) if journal_path.is_file() else None
        allowed_current_hashes: dict[str, set[str]] = {}
        for row in rows:
            allowed_current_hashes[row["path"]] = {row["original_sha256"], row["overlay_sha256"]}
        if active_journal:
            for jrow in active_journal.get("files", []):
                allowed_current_hashes.setdefault(jrow["path"], set()).add(jrow["overlay_sha256"])

        # Preflight target files before any backup or write
        for row in rows:
            rel = row["path"]
            target_file = checked_rel_child(game_root, f"Resource/{rel}")
            if not target_file.is_file():
                raise ValueError(f"Target game file missing: Resource/{rel}")
            cur_sha = sha256_bytes(target_file.read_bytes())
            if cur_sha not in allowed_current_hashes[rel]:
                raise ValueError(
                    f"Refusing to overwrite modified file Resource/{rel} (sha256={cur_sha} matches neither original nor active VFX overlay)"
                )

        # Create immutable original baseline backup on first install
        if not baseline_dir.exists():
            stage_bkp = backup_root / f".baseline-stage-{uuid.uuid4().hex}"
            try:
                stage_bkp.mkdir(parents=True, exist_ok=False)
                for row in rows:
                    rel = row["path"]
                    orig_bytes = checked_rel_child(game_root, f"Resource/{rel}").read_bytes()
                    if sha256_bytes(orig_bytes) != row["original_sha256"]:
                        raise ValueError(f"Cannot seed original backup from non-original file: Resource/{rel}")
                    atomic_write_bytes(checked_rel_child(stage_bkp, f"Resource/{rel}"), orig_bytes)
                os.replace(stage_bkp, baseline_dir)
            finally:
                if stage_bkp.exists():
                    pathlib_remove_tree(stage_bkp)
        else:
            # Verify existing baseline backup integrity
            for row in rows:
                rel = row["path"]
                bkp_bytes = checked_rel_child(baseline_dir, f"Resource/{rel}").read_bytes()
                if sha256_bytes(bkp_bytes) != row["original_sha256"]:
                    raise ValueError(f"Corrupted baseline backup detected for Resource/{rel}")

        # Apply overlay atomically (idempotent skip if already matching overlay_sha256)
        written = 0
        for row in rows:
            rel = row["path"]
            dst = checked_rel_child(game_root, f"Resource/{rel}")
            src_bytes = checked_rel_child(overlay_dir, f"Resource/{rel}").read_bytes()
            if sha256_bytes(src_bytes) != row["overlay_sha256"]:
                raise ValueError(f"Overlay source checksum drift on Resource/{rel}")
            if sha256_bytes(dst.read_bytes()) != row["overlay_sha256"]:
                atomic_write_bytes(dst, src_bytes)
                written += 1
            if sha256_bytes(dst.read_bytes()) != row["overlay_sha256"]:
                raise ValueError(f"Post-install verification failed on Resource/{rel}")

        journal_doc = {
            "active_tier": manifest["tier"],
            "files": rows,
            "manifest_sha256": sha256_bytes(manifest_raw),
            "schema": 1,
        }
        atomic_write_bytes(journal_path, canonical_json_bytes(journal_doc))

    fast_overlay_p4_dir = game_root / "kritika_test" / "fast_overlay_p4"
    fast_overlay_shadowing = fast_overlay_p4_dir.is_dir() and any(
        (fast_overlay_p4_dir / name).is_file() for name in ("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml")
    )
    precedence_warning = (
        "WARNING: kritika_test/fast_overlay_p4 contains Default{High,Medium,Low}.xml which overrides Resource/AppleMain/Default*.xml "
        "when KritikaLauncher.exe is started with --fast-overlay (path_6 precedence). Rebuild fast_overlay_p4 or launch without --fast-overlay."
        if fast_overlay_shadowing
        else "Note: When using KritikaLauncher.exe --fast-overlay, path_6 (kritika_test/fast_overlay_p4) takes precedence over Resource/AppleMain/Default*.xml."
    )

    return {
        "action": "idempotent-already-applied" if written == 0 else "applied",
        "active_tier": manifest["tier"],
        "custom_option_patch_file": str(overlay_dir / CUSTOM_OPTION_PATCH_NAME) if (overlay_dir / CUSTOM_OPTION_PATCH_NAME).is_file() else None,
        "fast_overlay_p4_shadowing_detected": fast_overlay_shadowing,
        "files_updated": written,
        "files_verified": len(rows),
        "game_root": str(game_root),
        "precedence_note": precedence_warning,
    }


def rollback_game_or_overlay(game_root: Path | None, output_dir: Path | None) -> dict[str, Any]:
    if bool(game_root) == bool(output_dir):
        raise ValueError("Specify either --game-root (to restore game files) or --output (to swap .previous overlay generation)")

    if output_dir is not None:
        out = ensure_real_path(output_dir)
        prev = out.parent / f"{out.name}.previous"
        if not prev.is_dir():
            raise ValueError(f"No previous overlay generation found at {prev}")
        verify_overlay_dir(prev)
        swap_tmp = out.parent / f".p5vfx-swap-{uuid.uuid4().hex}"
        if out.exists():
            os.replace(out, swap_tmp)
            os.replace(prev, out)
            os.replace(swap_tmp, prev)
        else:
            os.replace(prev, out)
        res = verify_overlay_dir(out)
        return {"action": "overlay-generation-swapped", "output": str(out), **res}

    assert game_root is not None
    game = ensure_real_path(game_root)
    backup_root = checked_rel_child(game, BACKUP_DIR_REL)
    baseline_dir = checked_rel_child(backup_root, "original_baseline")
    journal_path = checked_rel_child(backup_root, ACTIVE_JOURNAL_NAME)
    if not journal_path.is_file() or not baseline_dir.is_dir():
        raise ValueError(f"No active P5 VFX overlay journal/backup found under {backup_root}")

    with directory_lock(backup_root):
        journal = json.loads(journal_path.read_bytes().decode("utf-8"))
        rows = journal["files"]
        # Verify backup hashes & current game file hashes before touching anything
        for row in rows:
            rel = row["path"]
            bkp_file = checked_rel_child(baseline_dir, f"Resource/{rel}")
            dst_file = checked_rel_child(game, f"Resource/{rel}")
            if not bkp_file.is_file() or sha256_bytes(bkp_file.read_bytes()) != row["original_sha256"]:
                raise ValueError(f"Backup checksum verification failed on Resource/{rel}")
            cur_sha = sha256_bytes(dst_file.read_bytes())
            if cur_sha not in (row["original_sha256"], row["overlay_sha256"]):
                raise ValueError(f"Refusing rollback: Resource/{rel} was externally modified after overlay install")

        restored = 0
        for row in rows:
            rel = row["path"]
            bkp_bytes = checked_rel_child(baseline_dir, f"Resource/{rel}").read_bytes()
            dst_file = checked_rel_child(game, f"Resource/{rel}")
            if sha256_bytes(dst_file.read_bytes()) != row["original_sha256"]:
                atomic_write_bytes(dst_file, bkp_bytes)
                restored += 1
            if sha256_bytes(dst_file.read_bytes()) != row["original_sha256"]:
                raise ValueError(f"Post-rollback original SHA-256 verification failed on Resource/{rel}")

        journal_path.unlink()
        pathlib_remove_tree(baseline_dir)

    if backup_root.is_dir() and not any(backup_root.iterdir()):
        backup_root.rmdir()

    return {
        "action": "rolled-back-to-exact-original",
        "previous_tier": journal.get("active_tier"),
        "files_restored": restored,
        "files_verified_original_sha256": len(rows),
        "game_root": str(game),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--resource-root", type=Path, default=DEFAULT_RES)
    parser.add_argument("--applemain-root", type=Path, default=None)
    parser.add_argument("--tier", choices=(*TIERS, "all"), default=None, help="Tier to compile (or 'all' for all 3 tiers)")
    parser.add_argument("--output", type=Path, default=None, help="Overlay output directory")
    parser.add_argument("--verify", action="store_true", help="Verify an existing compiled overlay directory")
    parser.add_argument("--apply", action="store_true", help="Apply a compiled tier overlay onto --game-root")
    parser.add_argument("--rollback", action="store_true", help="Losslessly roll back --game-root (or swap --output .previous)")
    parser.add_argument("--game-root", type=Path, default=None, help="Target game root directory for --apply / --rollback")
    parser.add_argument("--overlay", type=Path, default=None, help="Compiled tier overlay directory for --apply")
    args = parser.parse_args()

    mode_count = sum(bool(x) for x in (args.verify, args.apply, args.rollback, args.tier is not None))
    if mode_count != 1:
        parser.error("Specify exactly one action: --tier <tier> --output <dir> | --verify --output <dir> | --apply --game-root <dir> --overlay <dir> | --rollback (--game-root <dir> | --output <dir>)")

    if args.verify:
        if not args.output:
            parser.error("--verify requires --output")
        out = ensure_real_path(args.output)
        if (out / SUITE_MANIFEST_NAME).is_file():
            suite = json.loads((out / SUITE_MANIFEST_NAME).read_bytes().decode("utf-8"))
            results = {t: verify_overlay_dir(out / t) for t in suite["tiers"]}
            sys.stdout.buffer.write(canonical_json_bytes({"suite_verified": True, "tiers": results}))
        else:
            sys.stdout.buffer.write(canonical_json_bytes(verify_overlay_dir(out)))
        return 0

    if args.apply:
        if not args.game_root or not args.overlay:
            parser.error("--apply requires both --game-root and --overlay")
        sys.stdout.buffer.write(canonical_json_bytes(apply_overlay_to_game(args.game_root, args.overlay)))
        return 0

    if args.rollback:
        sys.stdout.buffer.write(canonical_json_bytes(rollback_game_or_overlay(args.game_root, args.output)))
        return 0

    # Build mode
    if not args.output:
        parser.error("Building --tier requires --output")
    rules_path = ensure_real_path(args.rules)
    rules_raw = rules_path.read_bytes()
    rules = json.loads(rules_raw.decode("utf-8"))
    rules_sha = sha256_bytes(rules_raw)

    out_root = ensure_real_path(args.output)
    if args.tier == "all":
        tier_reports = {}
        persisted_tiers = {}
        for t in TIERS:
            rep = write_tier_overlay(
                out_root / t, t, rules, rules_sha, args.resource_root, args.applemain_root
            )
            tier_reports[t] = rep
            persisted_tiers[t] = {
                "edits_total": rep["edits_total"],
                "file_count": rep["file_count"],
                "manifest_sha256": rep["manifest_sha256"],
                "tier": t,
                "verified": rep["verified"],
            }
        suite_persisted = {
            "phase": "P5-S06-VFX-Shader-Lab",
            "rules_sha256": rules_sha,
            "schema": 1,
            "tiers": persisted_tiers,
        }
        suite_bytes = canonical_json_bytes(suite_persisted)
        suite_file = out_root / SUITE_MANIFEST_NAME
        if not (suite_file.is_file() and suite_file.read_bytes() == suite_bytes):
            atomic_write_bytes(suite_file, suite_bytes)
        stdout_doc = {
            "phase": "P5-S06-VFX-Shader-Lab",
            "rules_sha256": rules_sha,
            "schema": 1,
            "tiers": tier_reports,
        }
        sys.stdout.buffer.write(canonical_json_bytes(stdout_doc))
    else:
        res = write_tier_overlay(
            out_root, args.tier, rules, rules_sha, args.resource_root, args.applemain_root
        )
        sys.stdout.buffer.write(canonical_json_bytes(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
