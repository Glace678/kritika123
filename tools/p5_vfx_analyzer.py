#!/usr/bin/env python3
"""Read-only Phase 5 S06 VFX, Particle Pool, Overdraw, and D3D9 HLSL Static Auditor.

Scans Kritika client XML/VFX/Option configurations, FULL_TAR_FILELIST archive layout,
reference PE32 JFZR.exe particle/culling/damage-font/rimlight/shader code sites via
pefile + capstone, models 4-player Awakening burst Overdraw & DrawCalls across 3 VFX
tiers (with 100% Boss AOE warning readability preservation), and statically audits
D3D9 HLSL .fx ASTs, constant registers (c0..c255), samplers (s0..s15), and NaN hazards.

Never executes JFZR.exe and never fabricates Windows fxc.exe runtime outputs.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import os
import platform
import re
import stat
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULES = REPO_ROOT / "config" / "p5-vfx-rules.json"
DEFAULT_P4_SHADER_AUDIT = REPO_ROOT / "docs" / "P4_SHADER_AUDIT.json"


def _discover_first_existing(candidates: list[Path], want_dir: bool = False) -> Path | None:
    for cand in candidates:
        if (cand.is_dir() if want_dir else cand.is_file()):
            return cand
    return None


def _discover_default_paths() -> tuple[Path | None, Path | None, Path | None, Path | None]:
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    env_client = os.environ.get("KRITIKA_CLIENT_DIR")
    env_res = os.environ.get("KRITIKA_RESOURCE_DIR")
    env_zero = os.environ.get("KRITIKA_ZERO_RESOURCE_DIR")
    env_tar = os.environ.get("KRITIKA_TAR_FILELIST")
    parent_roots = [REPO_ROOT, REPO_ROOT.parent]
    if len(REPO_ROOT.parents) > 2:
        parent_roots.append(REPO_ROOT.parents[2])
    parent_roots.append(Path(r"E:\疾风之刃"))

    exe_cands: list[Path] = []
    if env_client:
        exe_cands.append(Path(env_client) / "JFZR.exe")
    if env_root:
        exe_cands.append(Path(env_root) / "kritika_test" / "JFZR.exe")
    for base in parent_roots:
        exe_cands.append(base / "kritika_test" / "JFZR.exe")

    res_cands: list[Path] = []
    if env_res:
        res_cands.append(Path(env_res))
    if env_root:
        res_cands.append(Path(env_root) / "Resource")
    for base in parent_roots:
        res_cands.append(base / "Resource")

    zero_cands: list[Path] = []
    if env_zero:
        zero_cands.append(Path(env_zero))

    tar_cands: list[Path] = []
    if env_tar:
        tar_cands.append(Path(env_tar))

    exe_p = _discover_first_existing(exe_cands, want_dir=False)
    res_p = _discover_first_existing(res_cands, want_dir=True)
    zero_p = _discover_first_existing(zero_cands, want_dir=True)
    tar_p = _discover_first_existing(tar_cands, want_dir=False)
    return exe_p, res_p, zero_p, tar_p


DEFAULT_EXE, DEFAULT_RES, DEFAULT_ZERO_RES, DEFAULT_TAR_LIST = _discover_default_paths()

EXPECTED_PE_SHA256 = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"
EXPECTED_PE_SIZE = 47_505_920
MAX_XML_BYTES = 16 * (1 << 20)

# D3D9 Shader Model Hardware Limits (Direct3D 9 specification)
D3D9_PROFILES: dict[str, dict[str, int]] = {
    "vs_1_1": {"max_const_reg": 96, "max_sampler_reg": 0, "max_alu_slots": 128, "max_tex_slots": 0},
    "vs_2_0": {"max_const_reg": 256, "max_sampler_reg": 0, "max_alu_slots": 256, "max_tex_slots": 0},
    "vs_2_a": {"max_const_reg": 256, "max_sampler_reg": 0, "max_alu_slots": 256, "max_tex_slots": 0},
    "vs_3_0": {"max_const_reg": 256, "max_sampler_reg": 4, "max_alu_slots": 512, "max_tex_slots": 512},
    "ps_1_1": {"max_const_reg": 8, "max_sampler_reg": 4, "max_alu_slots": 8, "max_tex_slots": 4},
    "ps_1_4": {"max_const_reg": 8, "max_sampler_reg": 6, "max_alu_slots": 16, "max_tex_slots": 6},
    "ps_2_0": {"max_const_reg": 32, "max_sampler_reg": 16, "max_alu_slots": 64, "max_tex_slots": 32},
    "ps_2_a": {"max_const_reg": 32, "max_sampler_reg": 16, "max_alu_slots": 512, "max_tex_slots": 512},
    "ps_2_b": {"max_const_reg": 32, "max_sampler_reg": 16, "max_alu_slots": 512, "max_tex_slots": 512},
    "ps_3_0": {"max_const_reg": 224, "max_sampler_reg": 16, "max_alu_slots": 512, "max_tex_slots": 512},
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 18):
            h.update(chunk)
    return h.hexdigest()


def ensure_real_path(path: Path) -> Path:
    resolved = Path(os.path.abspath(path))
    for ancestor in (*reversed(resolved.parents), resolved):
        try:
            st = ancestor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            raise ValueError(f"Symlink or reparse point rejected: {ancestor}")
    return resolved


def load_safe_xml(path: Path) -> tuple[str, str, ET.Element]:
    path = ensure_real_path(path)
    size = path.stat().st_size
    if size > MAX_XML_BYTES:
        raise ValueError(f"Oversized XML refused ({size} bytes): {path.name}")
    raw = path.read_bytes()
    if raw.startswith(b"\xfe\xff"):
        raise ValueError(f"Unsupported UTF-16BE BOM: {path.name}")
    if raw.startswith(b"\xff\xfe"):
        encoding = "utf-16le"
        text = raw[2:].decode("utf-16le")
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
        text = raw[3:].decode("utf-8")
    else:
        encoding = "utf-8"
        text = raw.decode("utf-8")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
        raise ValueError(f"DTD/ENTITY prohibited in XML: {path.name}")
    return encoding, sha256_bytes(raw), ET.fromstring(text)


# ---------------------------------------------------------------------------
# 1. Client XML & Archive Inventory Scanner
# ---------------------------------------------------------------------------

def _count_files_in_dir_shallow(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    try:
        return sum(1 for entry in os.scandir(directory) if entry.is_file(follow_symlinks=False))
    except OSError:
        return 0


def scan_visual_xml_tables(resource_root: Path | None, zero_resource_root: Path | None) -> dict[str, Any]:
    if resource_root is None or not resource_root.is_dir():
        return {
            "resource_root_available": False,
            "targeted_subdir_file_counts": {},
            "tables": {},
            "boss_aoe_readability_inventory": {},
        }
    db_root = resource_root / "Common" / "Database"
    targeted_subdirs = {
        "AppleMain": resource_root / "AppleMain",
        "AppleMain/ClientShaders": resource_root / "AppleMain" / "ClientShaders",
        "Common/Database": db_root,
        "Common/Database/Effect": db_root / "Effect",
        "Common/Database/NpcList": db_root / "NpcList",
    }
    targeted_counts = {k: _count_files_in_dir_shallow(v) for k, v in targeted_subdirs.items()}
    report: dict[str, Any] = {
        "resource_root_available": True,
        "resource_root_targeted_files": sum(targeted_counts.values()),
        "targeted_subdir_file_counts": targeted_counts,
        "zero_ref_applemain_files": _count_files_in_dir_shallow(zero_resource_root / "AppleMain") if (zero_resource_root and zero_resource_root.is_dir()) else 0,
        "tables": {},
        "boss_aoe_readability_inventory": {},
    }

    # 1) AoeVisualInfo.xml (CRITICAL Boss/Player AOE & Raid QTE timing gauges)
    aoe_path = db_root / "AoeVisualInfo.xml"
    if aoe_path.is_file():
        enc, digest, root = load_safe_xml(aoe_path)
        aoe_elements = []
        for item in root.findall(".//AoeVisualInfos/item"):
            aid = item.find("Id").get("value", "") if item.find("Id") is not None else ""
            tex = item.find("TexturePath").get("value", "") if item.find("TexturePath") is not None else ""
            max_tex = item.find("MaxRangeTexturePath").get("value", "") if item.find("MaxRangeTexturePath") is not None else ""
            veff = item.find("VisualEffectPath").get("value", "") if item.find("VisualEffectPath") is not None else ""
            aoe_elements.append({"id": aid, "texture": tex, "max_range_texture": max_tex, "visual_effect": veff})
        gauges = []
        for item in root.findall(".//JustTimeGaugeInfo/item"):
            key_el = item.find("key")
            val_el = item.find("value")
            gid = key_el.get("value", "") if key_el is not None else ""
            spd = val_el.find("GaugeSpeed").get("value", "") if (val_el is not None and val_el.find("GaugeSpeed") is not None) else ""
            lim = val_el.find("LimitSecond").get("value", "") if (val_el is not None and val_el.find("LimitSecond") is not None) else ""
            gauges.append({"id": gid, "gauge_speed": spd, "limit_second": lim})
        report["tables"]["AoeVisualInfo.xml"] = {
            "bytes": aoe_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "aoe_element_count": len(aoe_elements),
            "just_time_gauge_count": len(gauges),
        }
        report["boss_aoe_readability_inventory"]["aoe_visual_elements"] = aoe_elements
        report["boss_aoe_readability_inventory"]["just_time_gauges"] = gauges

    # 2) BuffFloorInfo.xml (Ground hazard & Boss mechanic safe zones)
    bf_path = db_root / "BuffFloorInfo.xml"
    if bf_path.is_file():
        enc, digest, root = load_safe_xml(bf_path)
        all_items = root.findall(".//BuffFloorInfos/item")
        active_zones = []
        for item in all_items:
            bid = item.find("Id").get("value", "") if item.find("Id") is not None else ""
            ep = item.find("EffectPath").get("value", "") if item.find("EffectPath") is not None else ""
            if ep:
                active_zones.append({"id": bid, "effect_path": ep})
        report["tables"]["BuffFloorInfo.xml"] = {
            "bytes": bf_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "total_zones": len(all_items),
            "visual_effect_zones": len(active_zones),
        }
        report["boss_aoe_readability_inventory"]["active_buff_floor_zones"] = active_zones

    # 3) DamageFontInfo.xml
    df_path = db_root / "DamageFontInfo.xml"
    if df_path.is_file():
        enc, digest, root = load_safe_xml(df_path)
        profiles = []
        for item in root.findall(".//DamageFonts/item"):
            key_el = item.find("key")
            val_el = item.find("value")
            if key_el is None or val_el is None:
                continue
            glyph_node = val_el.find("DamageTextureInfos")
            units = []
            for u in val_el.findall(".//SimplifyInfos/item"):
                uk = u.find("key").get("value", "") if u.find("key") is not None else ""
                u_cnt = len(u.findall(".//NumericUnitInfos/item"))
                units.append({"locale": uk, "unit_tiers": u_cnt})
            profiles.append({
                "id": key_el.get("value", ""),
                "texture": val_el.find("DamageTexturePath").get("value", "") if val_el.find("DamageTexturePath") is not None else "",
                "play_time_sec": float(val_el.find("PlayTime").get("value", "0")),
                "position_random_range": val_el.find("PositionRandomRange").get("value", ""),
                "standard_size": val_el.find("StandardSize").get("value", ""),
                "glyph_entries": len(glyph_node.findall("item")) if glyph_node is not None else 0,
                "simplify_locales": len(units),
            })
        report["tables"]["DamageFontInfo.xml"] = {
            "bytes": df_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "profile_count": len(profiles),
            "profiles": profiles,
        }

    # 4) OutlineInfo.xml
    out_path = db_root / "OutlineInfo.xml"
    if out_path.is_file():
        enc, digest, root = load_safe_xml(out_path)
        outlines = []
        for item in root.findall(".//OutlineInfos/item"):
            oid = item.find("Id").get("value", "") if item.find("Id") is not None else ""
            dur = float(item.find("Duration").get("value", "0"))
            col = item.find("Color").get("value", "") if item.find("Color") is not None else ""
            sz = float(item.find("Size").get("value", "0"))
            velocities = [float(t.find("VelocityOnSize").get("value", "0")) for t in item.findall(".//Params/item") if t.find("VelocityOnSize") is not None]
            outlines.append({"id": oid, "duration_sec": dur, "color": col, "base_size": sz, "max_velocity_on_size": max(velocities) if velocities else 0.0})
        report["tables"]["OutlineInfo.xml"] = {
            "bytes": out_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "presets": outlines,
        }

    # 5) DevOptionInfo.xml
    dev_path = db_root / "DevOptionInfo.xml"
    if dev_path.is_file():
        enc, digest, root = load_safe_xml(dev_path)
        dev_node = root.find("DevOptionInfo")
        flags = {child.tag: child.get("value", "") for child in (dev_node if dev_node is not None else [])}
        report["tables"]["DevOptionInfo.xml"] = {
            "bytes": dev_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "flags": flags,
            "pe_implicit_defaults_when_absent": {"EffectSavingMode": "true", "UseEffectTeamColor": "false"},
        }

    # 6) GeneralEffectInfo.xml, VisualRuntimeEffects.xml, FootprintEffects.xml, OverrideEnhanceEffectInfo.xml
    ge_path = db_root / "GeneralEffectInfo.xml"
    if ge_path.is_file():
        enc, digest, root = load_safe_xml(ge_path)
        items = root.findall(".//GeneralEffectInfos/item")
        refs = [e.get("value", "") for e in root.iter("FilePath")]
        report["tables"]["GeneralEffectInfo.xml"] = {
            "bytes": ge_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "effect_groups": len(items),
            "effect_info_refs": len(refs),
        }

    vre_path = db_root / "Effect" / "VisualRuntimeEffects.xml"
    if vre_path.is_file():
        enc, digest, root = load_safe_xml(vre_path)
        items = root.findall(".//VisualRuntimeEffectInfos/item")
        report["tables"]["Effect/VisualRuntimeEffects.xml"] = {
            "bytes": vre_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "hit_spark_archetypes": len(items),
        }

    fp_path = db_root / "Effect" / "FootprintEffects.xml"
    if fp_path.is_file():
        enc, digest, root = load_safe_xml(fp_path)
        surfaces = root.findall(".//FootprintEffectInfos/item")
        visual_emitters = root.findall(".//EffectInfoList/item")
        intervals = sorted({float(e.find("Interval").get("value", "0")) for e in visual_emitters if e.find("Interval") is not None})
        report["tables"]["Effect/FootprintEffects.xml"] = {
            "bytes": fp_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "surface_types": len(surfaces),
            "visual_dust_emitter_rules": len(visual_emitters),
            "distinct_intervals_sec": intervals,
        }

    oee_path = db_root / "OverrideEnhanceEffectInfo.xml"
    if oee_path.is_file():
        enc, digest, root = load_safe_xml(oee_path)
        weapons = root.findall(".//OverrideEffectListByItemId/item")
        glow_rules = root.findall(".//OverrideEffectListByItemId/item/value/item")
        report["tables"]["OverrideEnhanceEffectInfo.xml"] = {
            "bytes": oee_path.stat().st_size,
            "encoding": enc,
            "sha256": digest,
            "avatar_weapon_items": len(weapons),
            "persistent_enhance_glow_bindings": len(glow_rules),
        }

    # Scan NpcList/*.xml for stage/Boss warning objects
    npc_dir = db_root / "NpcList"
    warning_npcs = []
    if npc_dir.is_dir():
        for nf in sorted(npc_dir.glob("*.xml")):
            try:
                _, _, nroot = load_safe_xml(nf)
                for item in nroot.findall(".//item"):
                    nid_el = item.find("Id")
                    if nid_el is None:
                        continue
                    nid = nid_el.get("value", "")
                    if any(k in nid.lower() for k in ("warning", "alert", "alarm")):
                        mp = item.find("ModelPath").get("value", "") if item.find("ModelPath") is not None else ""
                        warning_npcs.append({"source": nf.name, "id": nid, "model_path": mp})
            except Exception:
                continue
    report["boss_aoe_readability_inventory"]["npc_warning_objects"] = warning_npcs

    # 7) AppleMain tables (prefer live resource_root/AppleMain, fallback to zero_resource_root/AppleMain)
    am_candidates = [resource_root / "AppleMain"]
    if zero_resource_root:
        am_candidates.append(zero_resource_root / "AppleMain")
    am = next((c for c in am_candidates if (c / "DefaultHigh.xml").is_file()), None)
    if am is not None:
        tc_path = am / "TextureConstants.xml"
        if tc_path.is_file():
            enc, digest, root = load_safe_xml(tc_path)
            const_node = root.find("constant")
            constants = {c.tag: int(c.get("value", "0")) for c in (const_node if const_node is not None else [])}
            report["tables"]["AppleMain/TextureConstants.xml"] = {
                "bytes": tc_path.stat().st_size,
                "encoding": enc,
                "sha256": digest,
                "constants": constants,
            }

        ps_path = am / "PerformanceStateReferenceTable.xml"
        if ps_path.is_file():
            enc, digest, root = load_safe_xml(ps_path)
            tbl = root.find("PerformanceStateReferenceTable")
            vendors = {}
            if tbl is not None:
                for v in ("Nvidia", "AMD", "Etc"):
                    g = tbl.find(v)
                    scores = [int(x.find("value").get("value", "0")) for x in (g.findall("item") if g is not None else [])]
                    vendors[v] = {
                        "gpu_entries": len(scores),
                        "min_score": min(scores) if scores else None,
                        "max_score": max(scores) if scores else None,
                    }
            report["tables"]["AppleMain/PerformanceStateReferenceTable.xml"] = {
                "bytes": ps_path.stat().st_size,
                "encoding": enc,
                "sha256": digest,
                "vendors": vendors,
            }

        for preset_name in ("DefaultLow.xml", "DefaultMedium.xml", "DefaultHigh.xml"):
            pp = am / preset_name
            if pp.is_file():
                enc, digest, root = load_safe_xml(pp)
                opt = root.find("Option")
                kv = {c.tag: c.get("value", "") for c in (opt if opt is not None else []) if "value" in c.attrib}
                report["tables"][f"AppleMain/{preset_name}"] = {
                    "bytes": pp.stat().st_size,
                    "encoding": enc,
                    "sha256": digest,
                    "options": kv,
                }

        cards_path = am / "Cards.xml"
        if cards_path.is_file():
            enc, digest, root = load_safe_xml(cards_path)
            gen = root.find("General")
            profiles_lod = {}
            if gen is not None:
                for tier_tag in ("Device", "Ultra", "High", "Medium", "Low"):
                    tnode = gen.find(tier_tag)
                    if tnode is not None:
                        profiles_lod[tier_tag] = {
                            c.tag: c.get("value", "")
                            for c in tnode
                            if any(k in c.tag for k in ("Particle", "Billboard", "Silhouette", "Glow", "BatchRendering"))
                        }
            report["tables"]["AppleMain/Cards.xml"] = {
                "bytes": cards_path.stat().st_size,
                "encoding": enc,
                "sha256": digest,
                "general_lod_profiles": profiles_lod,
            }

    return report


def scan_tar_filelist(tar_filelist_path: Path | None) -> dict[str, Any]:
    if not tar_filelist_path or not tar_filelist_path.is_file():
        return {"available": False}
    lines = ensure_real_path(tar_filelist_path).read_text(encoding="utf-8", errors="replace").splitlines()
    alp_files = [l for l in lines if l.lower().endswith(".alp")]
    effect_alps = [l for l in alp_files if "/AppleMain/Effect/" in l]
    shader_alps = [l for l in alp_files if "shader" in l.lower()]
    sub_buckets: collections.Counter[str] = collections.Counter()
    for path_str in effect_alps:
        rel = path_str.split("/AppleMain/Effect/", 1)[1]
        head = rel.split("/")[0]
        sub_buckets[head] += 1
    return {
        "available": True,
        "total_archive_entries": len(lines),
        "total_alp_packages": len(alp_files),
        "effect_alp_packages": len(effect_alps),
        "effect_package_share_pct": round(100.0 * len(effect_alps) / max(1, len(alp_files)), 2),
        "shader_alp_packages": shader_alps,
        "effect_subcategories": dict(sub_buckets.most_common()),
    }


# ---------------------------------------------------------------------------
# 2. Read-Only JFZR.exe PE32 + Capstone Disassembly Verification
# ---------------------------------------------------------------------------

PE_ANCHORS = [
    {
        "id": "particle_manager_ctor",
        "subsystem": "ParticlePool",
        "symbol": "AllM::Scene::Effect::Particle::ParticleManager::ParticleManager",
        "string_va": 0x02571348,
        "func_va": 0x00F3CA50,
        "xref_va": 0x00F3CB36,
        "verified_fact": "Checks [Effect] UseParticleThread (0x02571388) and spawns background particle worker thread.",
    },
    {
        "id": "particle_render_counter",
        "subsystem": "ParticlePool",
        "symbol": "AllM::Scene::Effect::Particle::ParticleManager::Render",
        "string_va": 0x02571470,
        "func_va": 0x00F41DC0,
        "xref_va": 0x00F41E5E,
        "verified_fact": "Accumulates active 68-byte particle vertex records (imul 0x78787879 >> 5 @ 0x00F41EA6) and divides by 6.0 (f64 @ 0x02551238) vertices/quad.",
    },
    {
        "id": "particle_v1_vb_render",
        "subsystem": "ParticlePool",
        "symbol": "AllM::Scene::Effect::Particle::RenderBatch & GetDynamicVB",
        "string_va": 0x02578778,
        "func_va": 0x00F95350,
        "xref_va": 0x00F9522D,
        "verified_fact": "Requests 64-byte GPU vertex stride (push 0x40 @ 0x00F95169, singleton 0x02DE6AC0) = 384 B dynamic VB upload per active particle quad.",
    },
    {
        "id": "particle_v2_vb_render",
        "subsystem": "ParticlePool",
        "symbol": "AllM::Scene::Effect::Particle2::RenderBatch & GetDynamicVB",
        "string_va": 0x02578AC0,
        "func_va": 0x00F9C150,
        "xref_va": 0x00F9C02D,
        "verified_fact": "Requests 64-byte GPU vertex stride (push 0x40 @ 0x00F9BF39, singleton 0x02DE6B20) and binds diffuse_tex (0x02509D18).",
    },
    {
        "id": "particle_emitter_limit_gate",
        "subsystem": "ParticlePool",
        "symbol": "AllM::Scene::Effect::Particle::ParticleEmitter::CheckLimit & Serialize",
        "string_va": 0x0255BE64,
        "func_va": 0x00E3BC70,
        "xref_va": 0x00E3BCFF,
        "verified_fact": "Deserializes per-emitter ParticleLimit (+0x17c) & EmitterTime (+0x180); runtime termination check compares active count vs [edi+0xf4]-1 @ 0x00F9E5C0 ('Terminated particles. %d / %d' @ 0x02578BF8).",
    },
    {
        "id": "d3d9_dynamic_vb_shared_pool",
        "subsystem": "D3D9DynamicBuffer",
        "symbol": "AllM::Graphics::Implementation::Direct3D9::DynamicVertexBufferManager::SharedBuffer",
        "string_va": 0x02562F48,
        "func_va": 0x00E7D5C0,
        "xref_va": 0x00E7D5FD,
        "verified_fact": "Allocates D3DPOOL_DEFAULT dynamic VB with Usage=0x208 (D3DUSAGE_DYNAMIC|D3DUSAGE_WRITEONLY @ 0x00E7D4C1), locks via D3DLOCK_DISCARD (0x2000 @ 0x00E7D7FF) / D3DLOCK_NOOVERWRITE (0x1000 @ 0x00E7D96C), and doubles capacity (2x @ 0x00E7E2F8) on overflow.",
    },
    {
        "id": "effect_performance_cull_fsm",
        "subsystem": "EffectCullingFSM",
        "symbol": "AllM::Scene::Effect::EffectManager::OnEffectPerformanceChange",
        "string_va": 0x02565DE4,
        "func_va": 0x00E9DF50,
        "xref_va": 0x00E9DF9B,
        "verified_fact": "Maps EffectPerformance 0->mask 0x01 (0x00E9E01C), 1->mask 0x02 (0x00E9E116), 2->mask 0x04 (0x00E9E107) at [edi+0x394], rebuilds active effects via 0x00E9DAB0, and performs 3D squared-distance culling (dx^2+dy^2+dz^2 > cullDistSq) @ 0x00E9E221..0x00E9E26B.",
    },
    {
        "id": "custom_option_party_vfx_cull",
        "subsystem": "EffectCullingFSM",
        "symbol": "Apple::CustomOption::InitDefaults & ApplyPartyEffectOptions",
        "string_va": 0x024DED3C,
        "func_va": 0x00CA06E0,
        "xref_va": 0x00CA0759,
        "verified_fact": "Parses othereffectperformance (+0x6c), enable_other_character_effect (+0x70), other_character_effect_alpha (+0x74), enablepartyeffectvolume (+0x68), partyeffectvolume (+0x64), and pet_opacity (+0x78); defaults initialized @ 0x007E74E0.",
    },
    {
        "id": "damage_font_renderer",
        "subsystem": "DamageFont",
        "symbol": "Apple::Client::Render::RenderObjectDamageRenderer::Render & SetDamage",
        "string_va": 0x02534B0C,
        "func_va": 0x00C8E5E0,
        "xref_va": 0x00C8E6A3,
        "verified_fact": "Loads ClientShaders/DamageFont.xml @ 0x00C8F870, spawns digits @ 0x00C90800 with NO hard global cap (unbounded per-actor RB-tree governed by PlayTime=1.33s), locking 6*imageCount vertices (24-byte stride 0x18 @ 0x009F5809) per actor per frame.",
    },
    {
        "id": "rimlight_and_outline_gate",
        "subsystem": "RimLightAndOutline",
        "symbol": "Apple::Sdb::DevOptionInfo::Deserialize & AnimationModel::SetRimLightWidth",
        "string_va": 0x02643A50,
        "func_va": 0x0179F590,
        "xref_va": 0x0179F82A,
        "verified_fact": "Reads DisableRimLight ([ebx+0x0d] @ 0x0179F82A) and EffectSavingMode ([ebx+0x0e] @ 0x0179F86E); script toggles EnableRimLight/DisableRimLight @ 0x00BCCF30..0x00BCCF40; mesh setters @ 0x00EB6200/0x00EB63D0; Painter::UpdateToOutline @ 0x00D114E0.",
    },
    {
        "id": "d3d9_effect_shader_combiner",
        "subsystem": "D3D9ShaderEngine",
        "symbol": "AllM::Graphics::Implementation::Shader::EffectCompiler::CreateCombineShader",
        "string_va": 0x02578470,
        "func_va": 0x00F90B80,
        "xref_va": 0x00F90FAF,
        "verified_fact": "Synthesizes D3DX Effect source using GlobalParameters.fx pool (@ 0x00F2A490) and '\\r\\ntechnique Normal{\\r\\n' template (@ 0x00F8BBA5) across FixedFunction/Shader1/Shader2/Shader3 paths.",
    },
]


def inspect_jfzr_pe(exe_path: Path | None) -> dict[str, Any]:
    if exe_path is None or not exe_path.is_file():
        return {"available": False, "reason": "JFZR.exe not supplied or not present"}
    exe_path = ensure_real_path(exe_path)
    size = exe_path.stat().st_size
    raw = exe_path.read_bytes()
    digest = sha256_bytes(raw)
    if size != EXPECTED_PE_SIZE or digest != EXPECTED_PE_SHA256:
        raise ValueError(f"Unexpected JFZR.exe build (size={size}, sha256={digest})")

    import pefile
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs

    pe = pefile.PE(data=raw, fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    laa = bool(pe.FILE_HEADER.Characteristics & 0x0020)
    image = pe.get_memory_mapped_image()
    md = Cs(CS_ARCH_X86, CS_MODE_32)

    verified_anchors = []
    for item in PE_ANCHORS:
        sva = item["string_va"]
        fva = item["func_va"]
        xva = item["xref_va"]
        srva = sva - base
        # Extract literal string at sva (ASCII or UTF-16LE)
        if image[srva + 1 : srva + 2] == b"\x00":
            end = image.find(b"\x00\x00", srva, srva + 512)
            if (end - srva) % 2 == 1:
                end += 1
            literal = image[srva:end].decode("utf-16le", errors="replace")
            encoding = "utf-16le"
        else:
            end = image.find(b"\x00", srva, srva + 512)
            literal = image[srva:end].decode("ascii", errors="replace")
            encoding = "ascii"

        # Verify XREF in .text contains the 4-byte little-endian string VA
        xrva = xva - base
        window = image[xrva - 2 : xrva + 10]
        xref_matched = struct.pack("<I", sva) in window

        # Disassemble first 5 instructions at func_va
        frva = fva - base
        prologue = [
            f"0x{va:08X}: {mnem} {op_str}".strip()
            for va, _, mnem, op_str in list(md.disasm_lite(image[frva : frva + 24], fva))[:5]
        ]
        verified_anchors.append({
            **item,
            "string_va_hex": f"0x{sva:08X}",
            "func_va_hex": f"0x{fva:08X}",
            "xref_va_hex": f"0x{xva:08X}",
            "string_encoding": encoding,
            "verified_literal": literal,
            "xref_binary_verified": xref_matched,
            "prologue_preview": prologue,
        })
        if not xref_matched:
            raise ValueError(f"Binary XREF verification failed for {item['id']} @ 0x{xva:08X}")

    # Extract embedded shader XML descriptors and sampler parameter names from .rdata
    r_sec = next(s for s in pe.sections if s.Name.startswith(b".rdata"))
    r_buf = image[r_sec.VirtualAddress : r_sec.VirtualAddress + r_sec.Misc_VirtualSize]
    shader_descriptors = []
    for m in re.finditer(rb"(?:[\x20-\x7e]\x00){6,120}\x00\x00", r_buf):
        s = m.group(0)[:-2].decode("utf-16le", errors="ignore")
        if ("Shaders/" in s or "shaders/" in s) and (s.endswith(".xml") or s.endswith(".fx")):
            # Trim any single leading alignment character before '/' or 'C' or 'S'
            cleaned = re.sub(r"^[^/CSs]+(?=[/CSs])", "", s)
            va = base + r_sec.VirtualAddress + m.start()
            shader_descriptors.append({"va": f"0x{va:08X}", "path": cleaned})

    sampler_uniforms = []
    for m in re.finditer(rb"[a-zA-Z_][a-zA-Z0-9_]{2,36}_tex[0-9]?\x00", r_buf):
        s = m.group(0)[:-1].decode("ascii")
        va = base + r_sec.VirtualAddress + m.start()
        sampler_uniforms.append({"va": f"0x{va:08X}", "uniform": s})

    return {
        "available": True,
        "sha256": digest,
        "bytes": size,
        "image_base": f"0x{base:08X}",
        "large_address_aware": laa,
        "option_xml_vas": {
            "EffectPerformance": {"writer_va": "0x00D839FF", "reader_va": "0x00D866F5", "setter_va": "0x00B9BBE0"},
            "RenderingDistance": {"writer_va": "0x00D83A62", "reader_va": "0x00D86A97"},
            "BackGlowEffect": {"writer_va": "0x00D8383A", "reader_va": "0x00D85EB5"},
            "BlurEffect": {"writer_va": "0x00D83858", "reader_va": "0x00D867B3"},
            "BillboardRendering": {"writer_va": "0x00D83969", "reader_va": "0x00D863FD"},
            "ObjectQuantity": {"writer_va": "0x00D839A5", "reader_va": "0x00D86579"},
            "EnableOffScreenEffect": {"writer_va": "0x00D83A81", "reader_va": "0x00D86B4B"},
            "StarFilterQuality": {"writer_va": "0x00D83A9F", "reader_va": "0x00D86BFE"},
            "BloomQuality": {"writer_va": "0x00D83ABD", "reader_va": "0x00D86CB0"},
            "SharedEffectTextureCacheMemory": {"reader_vas": ["0x00E6E558", "0x00E6E573"]},
        },
        "verified_code_anchors": verified_anchors,
        "embedded_shader_descriptors": shader_descriptors,
        "embedded_sampler_uniforms": sampler_uniforms,
    }


# ---------------------------------------------------------------------------
# 3. Quantitative Raid / Awakening Overdraw & DrawCall Estimation Model
# ---------------------------------------------------------------------------

def estimate_profile_metrics(
    profile_name: str,
    opt: dict[str, str],
    custom: dict[str, str],
    lod_scale: int,
    dmg_playtime: float,
    dmg_size_scale: float,
    dmg_avg_glyphs: float,
    disable_rimlight: bool,
    footprint_mult: float,
    constants: dict[str, Any],
) -> dict[str, Any]:
    sc = constants["raid_4p_awakening_burst_scenario"]
    v_stride_p = constants["particle_gpu_vertex_stride_bytes"] * constants["vertices_per_quad"]  # 384 B/quad
    v_stride_d = constants["damage_gpu_vertex_stride_bytes"] * constants["vertices_per_quad"]    # 144 B/glyph

    eff_perf = int(opt.get("EffectPerformance", "2"))
    # EffectManager::OnEffectPerformanceChange mask scaling:
    # tier 2 (mask 0x04): 100% emitters; tier 1 (mask 0x02): ~62% sub-emitters retained
    perf_emitter_factor = 1.0 if eff_perf >= 2 else 0.62
    # Cards.xml LOD_ParticleLimitScale (0..5) scales max live particles per emitter
    lod_particle_factor = max(0.30, 1.0 - 0.13 * lod_scale)

    other_enabled = custom.get("enable_other_character_effect", "true").lower() == "true"
    other_perf = int(custom.get("othereffectperformance", str(eff_perf)))
    other_alpha = float(custom.get("other_character_effect_alpha", "1.0f").rstrip("f"))
    other_factor = (0.45 if other_perf == 0 else (0.70 if other_perf == 1 else 1.0)) if other_enabled else 0.12

    # 1) Self + Party + Ambient/Footprint Particles
    self_emitters = round(sc["self_primary_emitters"] * perf_emitter_factor, 1)
    party_emitters = round(sc["party_secondary_emitters"] * other_factor, 1)
    climate_on = int(opt.get("ClimateEffect", "1")) > 0
    ambient_emitters = round((sc["ambient_and_footprint_emitters"] / footprint_mult) * (1.0 if climate_on else 0.45), 1)

    total_emitters = self_emitters + party_emitters + ambient_emitters
    live_particles = int(round(total_emitters * sc["avg_particles_per_emitter_high"] * lod_particle_factor))
    particle_overdraw = live_particles * sc["avg_particle_screen_coverage_ratio"] * (
        0.55 + 0.45 * other_alpha if party_emitters > 0 else 1.0
    )
    # Material batching via ParticleManager RB-tree: ~1 DrawPrimitive per 2.4 emitters
    particle_draw_calls = int(round(total_emitters / 2.2)) + 4

    # 2) Post-Processing Full-Screen RT Passes (1920x1080 equivalent screen quads)
    # BackGlow: Make + HBlur + VBlur + Render (~2.5x full-screen bandwidth weighted by half-res blur)
    # BloomQuality 2: Copy + HBlur + VBlur + Blend (~2.2x), Quality 1 (~1.2x), 0 (0x)
    # StarFilterQuality 2 (~1.4x), 1 (~0.7x), 0 (0x)
    # BlurEffect 1 (~1.0x), FXAAEnable 1 (~1.0x)
    post_overdraw = 0.0
    post_draws = 0
    if int(opt.get("BackGlowEffect", "0")) > 0:
        post_overdraw += 2.5
        post_draws += 4
    bloom_q = int(opt.get("BloomQuality", "0"))
    if bloom_q >= 2:
        post_overdraw += 2.2
        post_draws += 4
    elif bloom_q == 1:
        post_overdraw += 1.2
        post_draws += 3
    star_q = int(opt.get("StarFilterQuality", "0"))
    if star_q >= 2:
        post_overdraw += 1.4
        post_draws += 3
    elif star_q == 1:
        post_overdraw += 0.7
        post_draws += 2
    if int(opt.get("BlurEffect", "0")) > 0:
        post_overdraw += 1.0
        post_draws += 2
    if int(opt.get("FXAAEnable", "0")) > 0:
        post_overdraw += 1.0
        post_draws += 1

    # 3) Floating DamageFont Overdraw & Per-Actor Dynamic VB Locks
    concurrent_damage_events = sc["hits_per_second_4p_burst"] * dmg_playtime
    live_damage_glyphs = int(round(concurrent_damage_events * dmg_avg_glyphs))
    damage_overdraw = live_damage_glyphs * sc["damage_glyph_screen_coverage_ratio"] * (dmg_size_scale ** 2)
    # RenderObjectDamageRenderer::Render issues 1 BufferLock + 1 DrawPrimitive per damaged actor
    damaged_actors = sc["active_boss_and_adds"]
    damage_draw_calls = damaged_actors * 2

    # 4) Actor Skinned Meshes + RimLight + Silhouette/Outline + Shadows
    total_actors = sc["active_players"] + sc["active_boss_and_adds"]
    dist_factor = float(opt.get("RenderingDistance", "1000")) / 1000.0
    obj_q = int(opt.get("ObjectQuantity", "2"))
    scene_base_draws = int(round(165 * dist_factor * (1.0 if obj_q >= 2 else 0.76)))
    shadow_draws = (total_actors * 4 + 28) if int(opt.get("ShadowRendering", "1")) > 0 else 0
    rim_silhouette_draws = (total_actors * 3 + 4) if not disable_rimlight else 4  # Boss red outline always kept!
    mesh_and_outline_overdraw = 1.85 + (0.48 if not disable_rimlight else 0.12)

    # 5) Boss Red Circle / AOE Warning Decals (100% INVARIANT across all profiles!)
    boss_aoe_decals = sc["boss_aoe_warning_decals"]
    boss_aoe_overdraw = boss_aoe_decals * sc["boss_aoe_screen_coverage_ratio"]  # 0.56x constant
    boss_aoe_draws = boss_aoe_decals

    total_overdraw = round(
        mesh_and_outline_overdraw + particle_overdraw + post_overdraw + damage_overdraw + boss_aoe_overdraw,
        2,
    )
    total_draw_calls = scene_base_draws + shadow_draws + rim_silhouette_draws + particle_draw_calls + post_draws + damage_draw_calls + boss_aoe_draws
    dynamic_vb_kib_per_frame = round((live_particles * v_stride_p + live_damage_glyphs * v_stride_d) / 1024.0, 2)

    return {
        "profile": profile_name,
        "live_emitters": round(total_emitters, 1),
        "live_particles_peak": live_particles,
        "live_damage_glyphs_peak": live_damage_glyphs,
        "overdraw_breakdown_x": {
            "particles_alpha_blend": round(particle_overdraw, 2),
            "fullscreen_post_rt": round(post_overdraw, 2),
            "damage_font_quads": round(damage_overdraw, 2),
            "scene_mesh_and_outline": round(mesh_and_outline_overdraw, 2),
            "boss_aoe_telegraphs_protected": round(boss_aoe_overdraw, 2),
        },
        "peak_overdraw_multiplier_x": total_overdraw,
        "peak_draw_calls_per_frame": total_draw_calls,
        "dynamic_vb_upload_kib_per_frame": dynamic_vb_kib_per_frame,
        "boss_aoe_visibility_retention_pct": 100.0,
    }


def build_overdraw_model(rules: dict[str, Any]) -> dict[str, Any]:
    consts = rules["quant_model_constants"]
    # Vanilla DefaultHigh baseline (from zero_ref DefaultHigh.xml + DamageFontInfo.xml + Cards.xml High)
    vanilla_opt = {
        "FXAAEnable": "1",
        "BackGlowEffect": "1",
        "ShadowRendering": "1",
        "ObjectQuantity": "2",
        "EffectPerformance": "2",
        "BlurEffect": "1",
        "ClimateEffect": "1",
        "RenderingDistance": "1000",
        "StarFilterQuality": "2",
        "BloomQuality": "2",
    }
    vanilla_custom = {
        "othereffectperformance": "2",
        "enable_other_character_effect": "true",
        "other_character_effect_alpha": "1.0f",
    }
    baseline = estimate_profile_metrics(
        profile_name="vanilla-default-high",
        opt=vanilla_opt,
        custom=vanilla_custom,
        lod_scale=0,
        dmg_playtime=1.33,
        dmg_size_scale=1.0,
        dmg_avg_glyphs=6.5,
        disable_rimlight=False,
        footprint_mult=1.0,
        constants=consts,
    )

    tiers_out = {"vanilla-default-high": baseline}
    glyph_by_decimals = {2: 6.5, 1: 5.5, 0: 4.5}
    base_w = 2.1
    for tier_id, tcfg in rules["tiers"].items():
        std_size = tcfg["damage_font"]["standard_size"].strip("()").split(",")
        size_scale = float(std_size[0].strip()) / base_w
        decimals = int(tcfg["damage_font"]["max_print_decimals"])
        m = estimate_profile_metrics(
            profile_name=tier_id,
            opt=tcfg["option_preset_overrides"],
            custom=tcfg["recommended_custom_option_infos"],
            lod_scale=int(tcfg["cards_general_lod"]["LOD_ParticleLimitScale"]),
            dmg_playtime=float(tcfg["damage_font"]["play_time_seconds"]),
            dmg_size_scale=size_scale,
            dmg_avg_glyphs=glyph_by_decimals.get(decimals, 6.0),
            disable_rimlight=(tcfg["dev_option"]["DisableRimLight"].lower() == "true"),
            footprint_mult=float(tcfg["footprint"]["interval_multiplier"]),
            constants=consts,
        )
        m["overdraw_reduction_vs_vanilla_pct"] = round(
            100.0 * (baseline["peak_overdraw_multiplier_x"] - m["peak_overdraw_multiplier_x"]) / baseline["peak_overdraw_multiplier_x"],
            1,
        )
        m["draw_call_reduction_vs_vanilla_pct"] = round(
            100.0 * (baseline["peak_draw_calls_per_frame"] - m["peak_draw_calls_per_frame"]) / baseline["peak_draw_calls_per_frame"],
            1,
        )
        m["dynamic_vb_reduction_vs_vanilla_pct"] = round(
            100.0 * (baseline["dynamic_vb_upload_kib_per_frame"] - m["dynamic_vb_upload_kib_per_frame"]) / baseline["dynamic_vb_upload_kib_per_frame"],
            1,
        )
        tiers_out[tier_id] = m

    bottlenecks = [
        {
            "rank": 1,
            "bottleneck": "4人团战/觉醒连招 Alpha-Blend 粒子叠加像素填充率过载 (Particle & Particle2 Alpha Overdraw)",
            "evidence": "JFZR.exe ParticleManager::Render (0x00F41DC0) 与 EffectManager::OnEffectPerformanceChange (0x00E9DF50) 在 EffectPerformance=2 + LOD_ParticleLimitScale=0 下保留全量次级烟雾与友军粒子，峰值达 ~1,976 个并发粒子四边形、22.72x 屏幕像素重绘。",
            "mitigation": "esports-144hz 切换 EffectPerformance=1 (mask 0x02) + LOD_ParticleLimitScale=2 并配合友军粒子透明度抑制，重绘层数立降 62%+；Boss 红圈贴花独立于粒子裁剪掩码，100% 原样保留。",
        },
        {
            "rank": 2,
            "bottleneck": "全屏多通道后处理 RenderTarget 乒乓模糊重绘 (BackGlow + Bloom + StarFilter + BlurEffect)",
            "evidence": "DefaultHigh.xml 默认同时开启 BackGlowEffect=1 (4 Pass)、BloomQuality=2 (4 Pass)、StarFilterQuality=2 (3 Pass)、BlurEffect=1 (2 Pass) 与 FXAA=1，仅后处理即产生 8.10x 全屏像素读写与 14 次 RT 切换。",
            "mitigation": "cinematic-clarity 剥离 BlurEffect 并收敛 StarFilter=1；esports-144hz 剥离 BackGlow/StarFilter/Blur，消除 5.90x 后处理冗余重绘并杜绝运动模糊糊掉 Boss 抬手前摇。",
        },
        {
            "rank": 3,
            "bottleneck": "无全局硬上限的同屏伤害数字动态顶点锁开销 (Unbounded RenderObjectDamageRenderer Dynamic VB Lock)",
            "evidence": "RenderObjectDamageRenderer::Render (0x00C8E5E0) 遍历每个受击对象的红黑树链表且无全局实例上限；PlayTime=1.33s 在 96 hits/s 觉醒爆发下累积 ~830 个字符四边形 (4,980 顶点)，逐怪触发 SharedBuffer::Lock (0x00E7D700) 与 D3DLOCK_DISCARD/2x 扩容抖动。",
            "mitigation": "将 DamageFontInfo.xml PlayTime 从 1.33s 分档收敛至 1.05s / 0.78s / 0.60s，收缩随机散布半径与小数位数，降低 21%~69% 同屏字符数与动态 VB 上传带宽。",
        },
        {
            "rank": 4,
            "bottleneck": "受击描边瞬态爆发膨胀与多角色 RimLight 附加通道 (OutlineInfo Temp3 5.0px Burst & Skinned RimLight)",
            "evidence": "OutlineInfo.xml 中 Temp3 Size=5.0、VelocityOnSize=5000 在高频受击下引发大范围 SilhouetteMake/SilhouetteRender (ps_2_0 pow(...,2.2)) 屏幕扩张；多怪同屏时逐骨骼网格 RimLight 增加额外着色开销。",
            "mitigation": "保留 (1.0, 0.0, 0.0, 1.0) 高对比红色警示描边，将 Temp3 峰值宽度收敛至 3.5 / 2.5 / 1.8，并在 handheld-eco 档通过 DevOptionInfo.xml DisableRimLight=true 卸载边缘光通道。",
        },
        {
            "rank": 5,
            "bottleneck": "高频冲刺/坐骑地面脚印烟尘持续生成 (FootprintEffects 0.265s Sprint Dust Emitters)",
            "evidence": "Effect/FootprintEffects.xml 包含 5,792 行地表特效映射，冲刺态每 0.265s 生成一次地面烟尘粒子，4 人跑图聚怪时持续污染近地面视线并抢占动态顶点池。",
            "mitigation": "仅放大 <EffectInfoList> 视觉烟尘触发间隔 (1.25x / 1.75x / 2.50x) 并缩小粒子体积，保持 <SoundInfoList> 脚步音效间隔 100% 不变。",
        },
    ]

    return {
        "scenario": "1920x1080 4-Player Raid Boss + Awakening Multi-Hit Burst",
        "profiles": tiers_out,
        "top_frame_spike_bottlenecks": bottlenecks,
    }


# ---------------------------------------------------------------------------
# 4. Static D3D9 HLSL .fx AST, Register (c0..c255), Sampler (s0..s15) & NaN Auditor
# ---------------------------------------------------------------------------

RE_COMMENTS = re.compile(r"/\*[\s\S]*?\*/|//[^\r\n]*")
RE_INCLUDE = re.compile(r'(?m)^[ \t]*#include[ \t]+[<"]([^>"]+)[>"]')
RE_TECHNIQUE = re.compile(r"\btechnique\s+([A-Za-z_]\w*)\s*\{", re.IGNORECASE)
RE_PASS = re.compile(r"\bpass\s+([A-Za-z_]\w*)?\s*\{", re.IGNORECASE)
RE_COMPILE = re.compile(
    r"\b(VertexShader|PixelShader)\s*=\s*compile\s+([vp]s_[0-9]_[0-9a-z]+)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)",
    re.IGNORECASE,
)
RE_CONST_REG = re.compile(
    r"\b(float(?:[1-4](?:x[1-4])?)?|int[1-4]?|bool[1-4]?|matrix)\s+([A-Za-z_]\w*)"
    r"(?:\s*\[\s*(\d+)\s*\])?\s*:\s*register\s*\(\s*(?:(vs|ps)\s*,\s*)?c(\d+)\s*\)",
    re.IGNORECASE,
)
RE_SAMPLER_REG = re.compile(
    r"\b(sampler(?:1D|2D|3D|CUBE|_state)?|texture(?:2D|CUBE)?)\s+([A-Za-z_]\w*)"
    r"(?:\s*\[\s*(\d+)\s*\])?\s*:\s*register\s*\(\s*(?:(vs|ps)\s*,\s*)?s(?:\[\s*(\d+)\s*\]|(\d+))\s*\)",
    re.IGNORECASE,
)
RE_FUNC_DEF = re.compile(
    r"\b([A-Za-z_]\w*(?:\s+[A-Za-z_]\w*)?)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?::\s*([A-Za-z0-9_]+))?\s*\{",
)


def _extract_balanced_block(text: str, open_brace_index: int) -> tuple[str, int]:
    depth = 0
    for idx in range(open_brace_index, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_index + 1 : idx], idx + 1
    return text[open_brace_index + 1 :], len(text)


def _const_reg_span(hlsl_type: str, array_len_str: str | None) -> int:
    t = hlsl_type.lower()
    if t == "matrix" or t.endswith("x4"):
        rows = int(t.split("x")[0][-1]) if "x" in t and t != "matrix" else 4
        base_regs = rows
    elif "x" in t:
        # In HLSL column/row packing, float4x3 occupies 3 or 4 float4 constant registers; default column_major float4x3 = 3, float3x3 = 3
        parts = t.replace("float", "").split("x")
        base_regs = int(parts[1]) if parts[0].isdigit() and parts[1].isdigit() else 4
    else:
        base_regs = 1
    count = int(array_len_str) if array_len_str else 1
    return base_regs * max(1, count)


def _split_call_args(arg_str: str) -> list[str]:
    args = []
    depth = 0
    start = 0
    for i, ch in enumerate(arg_str):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(arg_str[start:i].strip())
            start = i + 1
    tail = arg_str[start:].strip()
    if tail:
        args.append(tail)
    return args


def _scan_calls(expr_text: str, fn_name: str) -> list[list[str]]:
    results = []
    pattern = re.compile(r"\b" + re.escape(fn_name) + r"\s*\(")
    for m in pattern.finditer(expr_text):
        open_idx = m.end() - 1
        depth = 0
        for idx in range(open_idx, len(expr_text)):
            if expr_text[idx] == "(":
                depth += 1
            elif expr_text[idx] == ")":
                depth -= 1
                if depth == 0:
                    results.append(_split_call_args(expr_text[open_idx + 1 : idx]))
                    break
    return results


def audit_hlsl_source(name: str, raw_bytes: bytes) -> dict[str, Any]:
    text = raw_bytes.decode("latin1")
    includes = RE_INCLUDE.findall(text)
    cleaned = RE_COMMENTS.sub(" ", text)

    # 1) Parse techniques -> passes -> compiled shaders
    techniques = []
    profiles_used: set[str] = set()
    pos = 0
    while m_tech := RE_TECHNIQUE.search(cleaned, pos):
        t_name = m_tech.group(1)
        t_body, next_pos = _extract_balanced_block(cleaned, m_tech.end() - 1)
        passes = []
        p_pos = 0
        p_idx = 0
        while m_pass := RE_PASS.search(t_body, p_pos):
            p_name = m_pass.group(1) or f"Pass_{p_idx}"
            p_body, p_next = _extract_balanced_block(t_body, m_pass.end() - 1)
            compiles = []
            for m_comp in RE_COMPILE.finditer(p_body):
                stage, prof, entry, c_args = m_comp.group(1), m_comp.group(2).lower(), m_comp.group(3), m_comp.group(4).strip()
                profiles_used.add(prof)
                compiles.append({"stage": stage, "profile": prof, "entry": entry, "args": c_args})
            passes.append({"name": p_name, "shaders": compiles})
            p_pos = p_next
            p_idx += 1
        techniques.append({"name": t_name, "passes": passes})
        pos = next_pos

    # Also detect top-level compile statements outside technique blocks if any
    if not techniques:
        orphan_compiles = [
            {"stage": m.group(1), "profile": m.group(2).lower(), "entry": m.group(3), "args": m.group(4).strip()}
            for m in RE_COMPILE.finditer(cleaned)
        ]
        for c in orphan_compiles:
            profiles_used.add(c["profile"])
    else:
        orphan_compiles = []

    # 2) Constant registers c0..c255 & overlap / overflow audit
    const_bindings = []
    hazards = []
    occupied_const: dict[tuple[str, int], str] = {}
    for m in RE_CONST_REG.finditer(cleaned):
        ctype, cname, arr_len, domain, reg_idx_s = m.groups()
        reg_start = int(reg_idx_s)
        span = _const_reg_span(ctype, arr_len)
        reg_end = reg_start + span - 1
        dom = (domain or "shared").lower()
        const_bindings.append({
            "name": cname,
            "type": ctype + (f"[{arr_len}]" if arr_len else ""),
            "domain": dom,
            "register_start": f"c{reg_start}",
            "register_end": f"c{reg_end}",
            "slot_count": span,
        })
        check_domains = ("vs", "ps") if dom == "shared" else (dom,)
        for d in check_domains:
            for r in range(reg_start, reg_end + 1):
                prev = occupied_const.get((d, r))
                if prev and prev != cname:
                    hazards.append({
                        "severity": "error",
                        "kind": "constant_register_conflict",
                        "detail": f"Constant register c{r} ({d}) bound by both '{prev}' and '{cname}'",
                    })
                else:
                    occupied_const[(d, r)] = cname

        # Check against active profiles
        for prof in sorted(profiles_used):
            lim = D3D9_PROFILES.get(prof)
            if not lim:
                continue
            prof_dom = "vs" if prof.startswith("vs_") else "ps"
            if dom in ("shared", prof_dom) and reg_end >= lim["max_const_reg"]:
                hazards.append({
                    "severity": "error",
                    "kind": "constant_register_overflow",
                    "detail": f"'{cname}' uses c{reg_start}..c{reg_end}, exceeding {prof} hardware limit c{lim['max_const_reg'] - 1}",
                })
        if not profiles_used and reg_end >= 256:
            hazards.append({
                "severity": "error",
                "kind": "constant_register_overflow",
                "detail": f"'{cname}' uses c{reg_end}, exceeding D3D9 c0..c255 constant space",
            })

    # 3) Sampler bindings s0..s15 & conflict / overflow audit
    sampler_bindings = []
    occupied_samplers: dict[tuple[str, int], str] = {}
    for m in RE_SAMPLER_REG.finditer(cleaned):
        stype, sname, arr_len, domain, s_idx_br, s_idx_plain = m.groups()
        s_start = int(s_idx_br if s_idx_br is not None else s_idx_plain)
        span = int(arr_len) if arr_len else 1
        s_end = s_start + span - 1
        dom = (domain or "ps").lower()
        sampler_bindings.append({
            "name": sname,
            "type": stype + (f"[{arr_len}]" if arr_len else ""),
            "domain": dom,
            "sampler_start": f"s{s_start}",
            "sampler_end": f"s{s_end}",
            "slot_count": span,
        })
        for s_reg in range(s_start, s_end + 1):
            prev = occupied_samplers.get((dom, s_reg))
            if prev and prev != sname:
                hazards.append({
                    "severity": "error",
                    "kind": "sampler_register_conflict",
                    "detail": f"Sampler slot s{s_reg} ({dom}) bound by both '{prev}' and '{sname}'",
                })
            else:
                occupied_samplers[(dom, s_reg)] = sname
        if s_end >= 16:
            hazards.append({
                "severity": "error",
                "kind": "sampler_register_overflow",
                "detail": f"Sampler '{sname}' uses s{s_end}, exceeding D3D9 s0..s15 hardware limit",
            })
        if dom == "vs":
            for prof in sorted(profiles_used):
                if prof in ("vs_1_1", "vs_2_0", "vs_2_a"):
                    hazards.append({
                        "severity": "error",
                        "kind": "unsupported_vertex_sampler",
                        "detail": f"Vertex texture sampler '{sname}' (s{s_start}) is unsupported on {prof} (requires vs_3_0)",
                    })

    # 4) Include path case-collision check
    inc_lower = collections.defaultdict(set)
    for inc in includes:
        dir_part = str(Path(inc).parent).replace("\\", "/")
        if dir_part not in ("", "."):
            inc_lower[dir_part.lower()].add(dir_part)
    for variants in inc_lower.values():
        if len(variants) > 1:
            hazards.append({
                "severity": "warning",
                "kind": "include_case_mismatch",
                "detail": f"Mixed-case #include directory variants {sorted(variants)} (safe on NTFS, fails on case-sensitive VFS)",
            })

    # 5) Function AST scan for pow(0,0) NaN black-box, div-by-zero, rsqrt(0), normalize(0)
    functions = []
    f_pos = 0
    while m_fn := RE_FUNC_DEF.search(cleaned, f_pos):
        ret_and_qual, fn_name, params, semantic = m_fn.groups()
        if fn_name.lower() in ("technique", "pass", "struct", "cbuffer"):
            f_pos = m_fn.end()
            continue
        body, next_f = _extract_balanced_block(cleaned, m_fn.end() - 1)
        functions.append({"name": fn_name, "return": ret_and_qual.strip(), "semantic": semantic, "body": body})
        f_pos = next_f

    pow_sites = 0
    tex2d_sites = len(re.findall(r"\btex2D(?:lod|proj|bias|grad)?\s*\(", cleaned))
    for fn in functions:
        body = fn["body"]
        # Check pow(base, exp)
        for args in _scan_calls(body, "pow"):
            pow_sites += 1
            if len(args) >= 2:
                base_expr, exp_expr = args[0], args[1]
                has_positive_guard = bool(re.search(r"\b(?:max|clamp)\s*\([^,]+,\s*(?:0\.0*[1-9]|[1-9]\d*e-\d+)", base_expr))
                if not has_positive_guard:
                    hazards.append({
                        "severity": "warning",
                        "kind": "pow_zero_or_neg_nan_hazard",
                        "detail": f"In {fn['name']}(): pow({base_expr}, {exp_expr}) lacks positive epsilon floor max(abs(x), 1e-5); D3D9 exp2(y*log2(0)) produces NaN/INF black blocks in Bloom/HDR RTs.",
                    })
        # Check rsqrt(x) / rcp(x)
        for intr in ("rsqrt", "rcp"):
            for args in _scan_calls(body, intr):
                if args and not re.search(r"\bmax\s*\(|\+\s*(?:0\.0*[1-9]|\d*\.?\d+e-\d+)", args[0]):
                    hazards.append({
                        "severity": "warning",
                        "kind": f"{intr}_zero_nan_hazard",
                        "detail": f"In {fn['name']}(): {intr}({args[0]}) lacks non-zero epsilon guard.",
                    })
        # Check normalize(v)
        for args in _scan_calls(body, "normalize"):
            if args and "1e-" not in args[0] and "max(" not in body:
                hazards.append({
                    "severity": "info",
                    "kind": "normalize_zero_vector_risk",
                    "detail": f"In {fn['name']}(): normalize({args[0]}) can emit NaN if input vector length is 0.",
                })
        # Check division operator '/ denom' where denom is not a numeric literal
        for m_div in re.finditer(r"/\s*([A-Za-z_(][A-Za-z0-9_.\[\]() ]*)", body):
            denom = m_div.group(1).strip()
            token = denom.split()[0].rstrip(";),")
            if re.fullmatch(r"[0-9.]+f?", token):
                if float(token.rstrip("f") or "0") == 0.0:
                    hazards.append({
                        "severity": "error",
                        "kind": "literal_division_by_zero",
                        "detail": f"In {fn['name']}(): literal division by zero '/ {token}'",
                    })
            elif not re.search(r"\bmax\s*\(|\+\s*(?:0\.0*[1-9]|\d*\.?\d+e-\d+)", denom):
                hazards.append({
                    "severity": "warning",
                    "kind": "potential_division_by_zero",
                    "detail": f"In {fn['name']}(): dynamic division '/ {token}' without explicit max(..., eps) denominator guard.",
                })

    return {
        "file": name,
        "bytes": len(raw_bytes),
        "sha256": sha256_bytes(raw_bytes),
        "includes": includes,
        "profiles": sorted(profiles_used),
        "techniques": techniques,
        "orphan_compiles": orphan_compiles,
        "constant_registers": const_bindings,
        "sampler_registers": sampler_bindings,
        "function_count": len(functions),
        "tex2d_sites": tex2d_sites,
        "pow_sites": pow_sites,
        "native_fxc_instruction_slots": None,
        "hazards": hazards,
    }


def audit_all_shaders(shader_dir: Path | None, p4_audit_path: Path | None) -> dict[str, Any]:
    discovered_fx: list[dict[str, Any]] = []
    if shader_dir and shader_dir.is_dir():
        shader_dir = ensure_real_path(shader_dir)
        for fx_file in sorted(shader_dir.rglob("*")):
            if fx_file.is_file() and fx_file.suffix.lower() in (".fx", ".hlsl", ".fxh"):
                rel = str(fx_file.relative_to(shader_dir)).replace("\\", "/")
                discovered_fx.append(audit_hlsl_source(rel, fx_file.read_bytes()))

    p4_records = {}
    p4_derived_findings = []
    if p4_audit_path and p4_audit_path.is_file():
        p4_doc = json.loads(ensure_real_path(p4_audit_path).read_text(encoding="utf-8"))
        p4_records = p4_doc.get("shader_files", {})
        for fname, meta in sorted(p4_records.items()):
            incs = meta.get("includes", [])
            # Detect mixed case '../Shaders/include/common.fx' vs '../Shaders/Include/CommonShader.fx'
            dirs = {str(Path(i).parent).replace("\\", "/") for i in incs}
            if len({d.lower() for d in dirs}) < len(dirs):
                p4_derived_findings.append({
                    "shader": fname,
                    "severity": "warning",
                    "kind": "include_case_mismatch",
                    "detail": f"{fname} mixes include directory casing {sorted(dirs)}; requires NTFS or case-folding include resolver.",
                })
            if meta.get("pow_sites", 0) > 0:
                p4_derived_findings.append({
                    "shader": fname,
                    "severity": "warning",
                    "kind": "ps_2_0_pow_nan_blackbox_risk",
                    "detail": f"{fname} ({meta.get('profile')}::{meta.get('entry')}) contains {meta['pow_sites']} pow() site(s) (sRGB gamma pow(..., 2.2)); on D3D9 ps_2_0, zero/negative texel inputs evaluate log2(0) -> -INF/NaN black blocks unless clamped with max(abs(c), 1e-5).",
                })

    return {
        "execution_environment": f"{platform.system()} offline static AST auditor (native_fxc_instruction_slots remain null until tools/p5_shader_verify.ps1 executes fxc.exe)",
        "local_unpacked_fx_count": len(discovered_fx),
        "local_fx_audits": discovered_fx,
        "p4_baseline_shader_count": len(p4_records),
        "p4_baseline_shaders": p4_records,
        "p4_static_hazard_findings": p4_derived_findings,
    }


def run_self_test() -> dict[str, Any]:
    synthetic_bad_fx = b"""
#include "../Shaders/include/common.fx"
#include "../Shaders/Include/CommonShader.fx"

float4x4 g_WorldViewProj : register(c0);
float4   g_RimColor      : register(c2);   // overlaps c0..c3!
float4   g_OverflowConst : register(ps, c33); // exceeds ps_2_0 c31 limit!

sampler2D s_Diffuse : register(s0);
sampler2D s_Mask    : register(s0);        // sampler s0 collision!
sampler2D s_BadVS   : register(vs, s0);    // illegal on vs_2_0!

float4 BadPS(float2 uv : TEXCOORD0, float denom : TEXCOORD1) : COLOR0 {
    float4 c = tex2D(s_Diffuse, uv);
    float3 lit = pow(c.rgb, 2.2);
    return float4(lit / denom, c.a);
}

technique Normal {
    pass P0 {
        VertexShader = compile vs_2_0 MainVS();
        PixelShader  = compile ps_2_0 BadPS();
    }
}
"""
    res = audit_hlsl_source("synthetic_bad.fx", synthetic_bad_fx)
    kinds = {h["kind"] for h in res["hazards"]}
    expected = {
        "constant_register_conflict",
        "constant_register_overflow",
        "sampler_register_conflict",
        "unsupported_vertex_sampler",
        "include_case_mismatch",
        "pow_zero_or_neg_nan_hazard",
        "potential_division_by_zero",
    }
    missing = expected - kinds
    if missing:
        raise AssertionError(f"HLSL static AST self-test missed hazards: {sorted(missing)}")

    synthetic_clean_fx = b"""
float4x4 g_WVP   : register(vs, c0);
float4   g_Color : register(ps, c0);
sampler2D s_Tex  : register(ps, s0);
sampler   s_Brk  : register( s[1] );

float4 CleanPS(float2 uv : TEXCOORD0) : COLOR0 {
    float4 c = tex2D(s_Tex, uv);
    float3 safeGamma = pow(max(c.rgb, 0.0001), 2.2);
    return float4(safeGamma, c.a);
}

technique Normal {
    pass P0 {
        PixelShader = compile ps_2_0 CleanPS();
    }
}
"""
    clean_res = audit_hlsl_source("synthetic_clean.fx", synthetic_clean_fx)
    if clean_res["hazards"]:
        raise AssertionError(f"Expected 0 hazards on guarded shader, got: {clean_res['hazards']}")
    if len(clean_res["sampler_registers"]) != 2 or clean_res["sampler_registers"][1]["sampler_start"] != "s1":
        raise AssertionError(f"Expected bracket sampler s[1] binding, got: {clean_res['sampler_registers']}")

    return {
        "self_test_passed": True,
        "detected_hazard_kinds": sorted(kinds),
        "clean_shader_hazards": len(clean_res["hazards"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-root", type=Path, default=DEFAULT_RES)
    parser.add_argument("--zero-resource-root", type=Path, default=DEFAULT_ZERO_RES)
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--tar-filelist", type=Path, default=DEFAULT_TAR_LIST)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--p4-shader-audit", type=Path, default=DEFAULT_P4_SHADER_AUDIT)
    parser.add_argument("--shader-dir", type=Path, default=None, help="Optional directory of unpacked .fx/.hlsl files")
    parser.add_argument("--output", type=Path, default=None, help="Write deterministic JSON report to file")
    parser.add_argument("--self-test", action="store_true", help="Run built-in HLSL AST & model verification")
    args = parser.parse_args()

    rules = json.loads(ensure_real_path(args.rules).read_text(encoding="utf-8"))
    self_test_result = run_self_test() if args.self_test else None

    shader_dir = args.shader_dir
    if shader_dir is None and args.resource_root and (args.resource_root / "AppleMain" / "ClientShaders").is_dir():
        shader_dir = args.resource_root / "AppleMain" / "ClientShaders"

    report: dict[str, Any] = {
        "schema": 1,
        "phase": "P5-S06-VFX-Shader-Lab",
        "generated_date": datetime.date.today().isoformat(),
        "self_test": self_test_result,
        "xml_and_resource_inventory": scan_visual_xml_tables(
            args.resource_root,
            args.zero_resource_root if args.zero_resource_root and args.zero_resource_root.exists() else None,
        ),
        "client_archive_vfx_distribution": scan_tar_filelist(
            args.tar_filelist if args.tar_filelist and args.tar_filelist.exists() else None
        ),
        "jfzr_pe32_static_reverse_engineering": inspect_jfzr_pe(
            args.exe if args.exe and args.exe.exists() else None
        ),
        "overdraw_and_drawcall_model": build_overdraw_model(rules),
        "hlsl_static_shader_audit": audit_all_shaders(shader_dir, args.p4_shader_audit),
    }

    payload = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if args.output:
        out_path = ensure_real_path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
    else:
        sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
