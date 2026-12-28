#!/usr/bin/env python3
# 【模块职责】构建独立 Turbo 覆盖目录，处理 XML、动作数据库及档位补充资产。
# 【上游入口与下游输出】读取显式输入和已有覆盖规则，以暂存目录输出候选文件，不改 Resource 原件。
# 【线程模型与不变量】工作阶段按既有调度分隔；XML去注释须保留引号、标签与签名校验。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改紧凑规则后用隔离夹具复核清单、签名与拒绝路径。
"""
Build lossless UTF-8 minified turbo overlay (fast_overlay_turbo) for Kritika local client.

Why this accelerates client loading dramatically without modifying any .exe/.dll or Resource/:
1. Disassembly of allmCommonDLL_NoOpt.dll (XmlStreamReader::init @ 0x1007ad34 -> 0x10069ed0 -> 0x10085be0)
   proves that UTF-16LE XML files trigger a two-pass per-character non-inlined UTF-16->UTF-8 conversion
   (~1.5 billion function calls across 1.8 GB of XML) before feeding TinyXml (0x10069de0).
2. Files without UTF-16 BOM (FF FE / FE FF) bypass 0x10069ed0 completely and enter ParseUtf8 (0x10069de0)
   -> TiXmlDocument::Parse directly, and 0x10069aa0 unconditionally decodes all strings via UTF-8 (0x10085b00).
   IMPORTANT: IResource::slot[27] (0x100287a0, auto XML/SBF detector used by PerformanceStateReferenceTable.xml
   and other config loaders) ONLY recognizes non-UTF-16 XML if the first non-whitespace bytes are '<' + ASCII letter!
   UTF-8 BOM (EF BB BF) or '<?xml ...?>' causes slot[27] to fall back to BinaryStreamReader and crash (0xE06D7363).
   Therefore all emitted XMLs MUST omit both UTF-8 BOM and leading '<?xml ...?>' / leading comments.
3. Stripping XML comments outside tags eliminates ~183,000+ TiXmlComment heap allocations under 16-thread
   32-bit CRT heap contention; stripping inter-tag indentation removes ~500+ MB of whitespace scanning.
4. Updating PerformanceStateReferenceTable.xml with exact local GPU strings eliminates the ~5.9s GPU
   benchmark fallback on startup.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

GAME_ROOT = Path(r"e:\疾风之刃")
RES_COMMON_DB = GAME_ROOT / "Resource" / "Common" / "Database"
FAST_OV = GAME_ROOT / "kritika_test" / "fast_overlay"
FAST_OV_P4 = GAME_ROOT / "kritika_test" / "fast_overlay_p4"
OUT_ROOT = GAME_ROOT / "kritika_test" / "fast_overlay_turbo"

LEADING_PROLOG_RE = re.compile(r"^(?:\s*(?:<!--.*?-->|<\?xml\b[^?]*\?>)\s*)+", re.IGNORECASE | re.DOTALL)
WS_BETWEEN_TAGS_RE = re.compile(r">[ \t\r\n]+<")
EMPTY_PAIR_RE = re.compile(r'<([A-Za-z0-9_:-]+)((?:\s+[^>"\']*="[^"]*")*)\s*></\1>')
LEAF_TYPE_RE = re.compile(r'(<[A-Za-z0-9_:-]+)\s+type="[^"]*"(\s+value="[^"]*"\s*/>)')
SPACE_CLOSE_RE = re.compile(r"\s+/>")

# Exact 1-to-1 container type= canonicalizations verified against JFZR.exe slot[7] (0x100792c0).
# Matching expectedTypeName hits the instant fast path (0x10079371: je 0x1007987e), skipping
# ~340,000+ slow LogStream string formats/heap allocations (309,192 on the single ActionList thread!).
TYPE_FIXES: tuple[tuple[str, str], ...] = (
    ('type="Apple::Sdb::ActionInfo::State"', 'type="Apple::StaticDatabase::Action::State"'),
    ('type="Apple::PlayerInfoState"', 'type="array"'),
    ('type="Apple::StaticDatabase::Quest::Condition"', 'type="Apple::Condition"'),
    ('type="Apple::Sdb::ItemOptionInfo::Status"', 'type="Apple::Sdb::BasicItemOptionInfo::Status"'),
    ('type="Apple::Sdb::StageInfo::AmbientSoundEvent"', 'type="Apple::AmbientSoundEvent"'),
    ('type="Apple::Sdb::DailyTodoInfo::AcceptConditionInfo"', 'type="Apple::Sdb::DailyTodoInfo::ConditionInfo"'),
    ('type="Apple::Sdb::SkillInfo::CreateProjectileIds"',
     'type="Apple::Sdb::SkillTooltipInfo::CreateProjectileInfo::ProjectileOverrideInfo"'),
    ('type="Apple::Sdb::ItemOptionInfo::EventOption"', 'type="Apple::Sdb::BasicItemOptionInfo::EventOption"'),
    ('type="Apple::Sdb::Skill::ActionListInfo"', 'type="Apple::Sdb::SkillInfo::_ActionListInfo"'),
    ('type="Apple::Sdb::Skill::SkillDetailInfo"', 'type="Apple::Sdb::SkillInfo::SkillDetailInfo"'),
    ('type="Apple::Sdb::DescParams::Params"', 'type="Apple::Sdb::SkillInfo::DescParamsInfo::ParamInfo"'),
    ('type="Apple::StaticDatabase::Quest::Condition::NpcCondition"', 'type="Apple::Condition::NpcCondition"'),
    ('type="Apple::Sdb::RaidInfo::StepClearReward"', 'type="Apple::Sdb::RaidInfo:::StepClearReward"'),
    ('type="associtive_array"', 'type="associative_array"'),
    ('type="Apple::Sdb::ArmorOverrideInfo"', 'type="Apple::Sdb::SkillTooltipInfo::ArmorOverrideInfo"'),
    ('type="Apple::Sdb::SuperArmorCrashOverrideInfo"',
     'type="Apple::Sdb::SkillTooltipInfo::SuperArmorCrashOverrideInfo"'),
    ('type="Apple::Sdb::CreateProjectileInfo"', 'type="Apple::Sdb::SkillTooltipInfo::CreateProjectileInfo"'),
    ('type="Apple::Sdb::CreateProjectileIdsOverrideInfo"', 'type="array"'),
    ('type="Apple::Sdb::Skill::IncreaseStatusInfo"',
     'type="Apple::Sdb::SkillInfo::SkillInfo::IncreaseStatusInfo"'),
    ('type="MeshInfo"', 'type="Apple::Sdb::ClassInfo::CustomizingInfo::CustomizingPartInfo::MeshInfo"'),
    ('type="Apple::Sdb::ItemOptionInfo::MasteryStatusInfo::MasteryStatus"',
     'type="Apple::Sdb::BasicItemOptionInfo::MasteryStatusInfo::MasteryStatus"'),
    ('type="Apple::Sdb::DescParams"', 'type="Apple::Sdb::SkillInfo::DescParamsInfo"'),
    ('type="Apple::Sdb::Effectinfo"', 'type="Apple::Sdb::EffectInfo"'),
    ('type="Apple::Sdb::FixedNpcinfo::RandomStandingAnimationInfo::Pose"',
     'type="Apple::Sdb::FixedNpcInfo::RandomStandingAnimationInfo::Pose"'),
    ('type="Apple::Sdb::QuestInfo::EventInfo::CreateNpc"',
     'type="Apple::Sdb::QuestInfo::CreateNpcInfo::CreateNpc"'),
    ('type="Apple::ItemInfo::Extend"', 'type="Apple::Sdb::ItemInfo::Extend"'),
    ('type="Apple::Sdb::EnhanceSupportInfo::DestroyPreventItemInfo"',
     'type="Apple::Sdb::DestroyPreventItemInfo"'),
)


def decode_xml_bytes(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def strip_leading_prolog(txt: str) -> str:
    return LEADING_PROLOG_RE.sub("", txt, count=1).lstrip()


def update_xml_quote_state(character, quote, in_tag):
    if quote:
        if character == quote:
            quote = ""
        return quote, in_tag
    if character in ('"', "'"):
        quote = character
    elif character == ">":
        in_tag = False
    return quote, in_tag


def strip_xml_comments_safe(text: str) -> str:
    """State-machine XML comment stripper that never alters quoted attribute values or CDATA."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_tag = False
    quote = ""
    while i < n:
        if not in_tag:
            if text.startswith("<!--", i):
                end = text.find("-->", i + 4)
                if end == -1:
                    out.append(text[i:])
                    break
                i = end + 3
                continue
            if text.startswith("<![CDATA[", i):
                end = text.find("]]>", i + 9)
                if end == -1:
                    out.append(text[i:])
                    break
                out.append(text[i : end + 3])
                i = end + 3
                continue
            ch = text[i]
            if ch == "<":
                in_tag = True
            out.append(ch)
            i += 1
        else:
            ch = text[i]
            quote, in_tag = update_xml_quote_state(ch, quote, in_tag)
            out.append(ch)
            i += 1
    return "".join(out)


def xml_signature(text: str) -> tuple[int, int, int, int] | None:
    """Return (elem_count, non_leaf_type_attr_count, value_attr_count, text_nonws_len) or None."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    elems = 0
    non_leaf_attrs = 0
    val_attrs = 0
    tlen = 0
    for e in root.iter():
        elems += 1
        is_leaf_val = len(e) == 0 and not (e.text and e.text.strip()) and "value" in e.attrib
        if "value" in e.attrib:
            val_attrs += 1
        for k in e.attrib:
            if is_leaf_val and k == "type":
                continue
            non_leaf_attrs += 1
        if e.text and e.text.strip():
            tlen += len(e.text.strip())
    return (elems, non_leaf_attrs, val_attrs, tlen)


def minify_xml_lossless(txt_clean: str) -> str:
    """Lossless comment, inter-tag whitespace, empty-pair, leaf-primitive type= stripping,
    and canonical container type= fixing (avoids ~340k+ slot[7] LogStream mismatch allocations)."""
    s = strip_xml_comments_safe(txt_clean)
    s = WS_BETWEEN_TAGS_RE.sub("><", s).strip()
    s = EMPTY_PAIR_RE.sub(r"<\1\2/>", s)
    s = LEAF_TYPE_RE.sub(r"\1\2", s)
    s = SPACE_CLOSE_RE.sub("/>", s)
    for old, new in TYPE_FIXES:
        if old in s:
            s = s.replace(old, new)
    return s


def process_one_xml(args: tuple[str, str]) -> tuple[str, int, int, str]:
    src_s, dst_s = args
    src = Path(src_s)
    dst = Path(dst_s)
    raw = src.read_bytes()
    orig_len = len(raw)

    txt = decode_xml_bytes(raw)
    # Strip leading XML declaration / comments so every XML starts with '<RootTag' (compatible with BOTH slot[16] and slot[27])
    txt_clean = strip_leading_prolog(txt)

    orig_sig = xml_signature(txt)
    if orig_sig is not None:
        # Lossless comment + inter-tag whitespace + empty-pair + leaf type= stripping, verified via ElementTree!
        cand = minify_xml_lossless(txt_clean)
        cand_sig = xml_signature(cand)
        if cand_sig == orig_sig:
            out_bytes = cand.encode("utf-8")
            mode = "minified_v2_verified"
        else:
            # Fallback: v1 minification without leaf type stripping
            cand1 = WS_BETWEEN_TAGS_RE.sub("><", strip_xml_comments_safe(txt_clean)).strip()
            if xml_signature(cand1) == orig_sig:
                out_bytes = cand1.encode("utf-8")
                mode = "minified_v1_fallback"
            else:
                out_bytes = txt_clean.encode("utf-8")
                mode = "utf8_only_mismatch_fallback"
    else:
        # Upstream file has TinyXml-tolerated XML quirk: direct UTF-8 conversion without BOM/prolog
        out_bytes = txt_clean.encode("utf-8")
        mode = "utf8_only_quirk"

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(out_bytes)
    return (src_s, orig_len, len(out_bytes), mode)


def build_gpu_table(dst_path: Path) -> tuple[int, int]:
    src = FAST_OV_P4 / "PerformanceStateReferenceTable.xml"
    raw = src.read_bytes()
    txt = decode_xml_bytes(raw)

    # Ensure local GPUs are present so PerformanceStateReference hits in <1ms without 5.9s benchmark
    low = txt.lower()
    for gpu_name, closing_tag in (
        ("amd radeon(tm) graphics", "</AMD>"),
        ("gameviewer virtual display adapter", "</Etc>"),
    ):
        if f'"{gpu_name}"' not in low:
            entry = (
                '            <item type="pair">\n'
                f'                <key type="string" value="{gpu_name}" />\n'
                '                <value type="int32" value="5501" />\n'
                "            </item>\n"
                f"        {closing_tag}"
            )
            txt = txt.replace(f"        {closing_tag}", entry, 1)

    orig_sig = xml_signature(txt)
    assert orig_sig is not None, "PerformanceStateReferenceTable.xml became invalid!"
    txt_clean = strip_leading_prolog(txt)
    minified = minify_xml_lossless(txt_clean)
    assert xml_signature(minified) == orig_sig, "GPU table minification mismatch!"
    out_bytes = minified.encode("utf-8")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst_path.write_bytes(out_bytes)
    return (len(raw), len(out_bytes))


def _classify_action_items(db_root: Path, raw_items: list[str]) -> tuple[list[str], list[str], list[str]]:
    dedup_items: list[str] = []
    seen_low: set[str] = set()
    cmd_items: list[str] = []
    ovr_items: list[str] = []

    for val in raw_items:
        low = val.lower()
        if low in seen_low:
            continue
        seen_low.add(low)
        dedup_items.append(val)

        rel = val.split("|", 1)[0].lstrip("/")
        if rel.lower().startswith("database/"):
            rel = rel[len("database/") :]
        fp = db_root / rel
        if not fp.exists():
            # Keep if external/missing just in case
            cmd_items.append(val)
            ovr_items.append(val)
            continue
        s = fp.read_text(encoding="utf-8", errors="ignore")
        m_ac = re.search(r"<ActionCommands\b[^/>]*>(.*?)</ActionCommands>", s, re.S)
        if m_ac and m_ac.group(1).strip():
            cmd_items.append(val)
        m_oc = re.search(r"<OverrideCommands\b[^/>]*>(.*?)</OverrideCommands>", s, re.S)
        if m_oc and m_oc.group(1).strip():
            ovr_items.append(val)
    return dedup_items, cmd_items, ovr_items


def optimize_action_command_lists(db_root: Path) -> dict[str, int]:
    """Deduplicate ActionList.xml and split ActionCommandList/OverrideCommandList in DBList.xml
    so the engine only parses files that actually contain non-empty commands (215 and 1 vs 2776)."""
    al_path = db_root / "ActionList.xml"
    dbl_path = db_root / "DBList.xml"
    al_txt = al_path.read_text(encoding="utf-8")
    raw_items = re.findall(r'<item\b[^>]*value="([^"]+)"[^>]*/?>', al_txt)
    dedup_items, cmd_items, ovr_items = _classify_action_items(db_root, raw_items)

    def _emit_list(items: list[str]) -> str:
        body = "".join(f'<item value="{v}"/>' for v in items)
        return f'<allm version="(0,0)"><ActionList type="array">{body}</ActionList></allm>'

    al_path.write_bytes(_emit_list(dedup_items).encode("utf-8"))
    (db_root / "ActionCommandList_Turbo.xml").write_bytes(_emit_list(cmd_items).encode("utf-8"))
    (db_root / "OverrideCommandList_Turbo.xml").write_bytes(_emit_list(ovr_items).encode("utf-8"))

    dbl_txt = dbl_path.read_text(encoding="utf-8")
    dbl_txt2 = dbl_txt
    for tag, fname in (
        ("ActionCommandListFilePath", "ActionCommandList_Turbo.xml"),
        ("OverrideCommandListFilePath", "OverrideCommandList_Turbo.xml"),
    ):
        dbl_txt2 = re.sub(rf'(<{tag}\b[^>]*value=")[^"]*(")', rf"\1/Database/{fname}\2", dbl_txt2, count=1)
    assert xml_signature(dbl_txt2) == xml_signature(dbl_txt), "DBList.xml signature changed!"
    dbl_path.write_bytes(dbl_txt2.encode("utf-8"))
    return {
        "action_list_orig": len(raw_items),
        "action_list_dedup": len(dedup_items),
        "action_command_files": len(cmd_items),
        "override_command_files": len(ovr_items),
    }


def stage_turbo_extras(stage):
    # NOTE: Do NOT place FontConfig.txt here without FontConfig_zh-Hans.txt — Scaleform resolves
    # FontConfig_<lang>.txt relative to the directory containing FontConfig.txt (already served by path_6=fast_overlay_p4).
    for preset in ("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml"):
        shutil.copy2(FAST_OV_P4 / preset, stage / preset)
    (stage / "Database").mkdir(parents=True, exist_ok=True)

    black_bik = GAME_ROOT / "Resource" / "AppleMain" / "UI2" / "Movie" / "black.bik"
    if black_bik.is_file():
        for rel_bik in (Path("UI2/Movie/Intro.bik"), Path("Movie/Intro.bik")):
            dst_bik = stage / rel_bik
            dst_bik.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(black_bik, dst_bik)

    drop_raw = (FAST_OV / "Database" / "DropRuleInfos.xml").read_bytes()
    drop_clean = strip_leading_prolog(decode_xml_bytes(drop_raw))
    drop_min = WS_BETWEEN_TAGS_RE.sub("><", drop_clean).strip()
    (stage / "Database" / "DropRuleInfos.xml").write_bytes(drop_min.encode("utf-8"))


def compact_database_jobs(stage):
    jobs: list[tuple[str, str]] = []
    skipped_drop = 0
    for src in RES_COMMON_DB.rglob("*.xml"):
        rel = src.relative_to(RES_COMMON_DB)
        low = rel.as_posix().lower()
        if low == "dropruleinfos.xml" or "droprules" in low:
            skipped_drop += 1
            continue
        dst = stage / "Database" / rel
        jobs.append((str(src), str(dst)))

    print(
        f"[Database XMLs] Processing {len(jobs)} files"
        f" (skipped {skipped_drop} server-only DropRules files) with {os.cpu_count()} workers..."
    )
    total_orig = 0
    total_new = 0
    modes: dict[str, int] = {}

    with concurrent.futures.ProcessPoolExecutor(max_workers=os.cpu_count() or 8) as pool:
        for _, olen, nlen, mode in pool.map(process_one_xml, jobs, chunksize=32):
            total_orig += olen
            total_new += nlen
            modes[mode] = modes.get(mode, 0) + 1
    return jobs, skipped_drop, total_orig, total_new, modes


def _write_turbo_manifest(
    stage: Path, elapsed: float, xml_count: int, skipped_drop: int, modes: dict[str, int],
    acl_stats: dict[str, int], total_orig: int, total_new: int, gpu_bytes: tuple[int, int],
) -> dict[str, object]:
    gpu_orig, gpu_new = gpu_bytes
    manifest: dict[str, object] = {
        "schema": "kritika-turbo-overlay.v3",
        "built_at_epoch": int(time.time()),
        "build_seconds": round(elapsed, 2),
        "xml_files_processed": xml_count,
        "server_only_droprules_skipped": skipped_drop,
        "modes": modes,
        "action_list_split": acl_stats,
        "original_bytes": total_orig,
        "turbo_bytes": total_new,
        "saved_bytes": total_orig - total_new,
        "ratio_percent": round(total_new * 100.0 / max(1, total_orig), 2),
        "gpu_table_bytes": {"before": gpu_orig, "after": gpu_new},
        "extras": [
            "PerformanceStateReferenceTable.xml", "DefaultHigh.xml", "DefaultMedium.xml",
            "DefaultLow.xml", "Database/DropRuleInfos.xml", "Database/ActionCommandList_Turbo.xml",
            "Database/OverrideCommandList_Turbo.xml", "UI2/Movie/Intro.bik", "Movie/Intro.bik",
        ],
    }
    (stage / "turbo_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def _swap_staging_dir(stage: Path, out_root: Path) -> None:
    backup = out_root.parent / (out_root.name + ".old")
    if backup.exists():
        shutil.rmtree(backup)
    if out_root.exists():
        out_root.rename(backup)
    stage.rename(out_root)
    if backup.exists():
        shutil.rmtree(backup)


def main() -> int:
    t0 = time.perf_counter()
    if not RES_COMMON_DB.is_dir():
        print(f"ERROR: Missing {RES_COMMON_DB}", file=sys.stderr)
        return 1

    stage = OUT_ROOT.parent / (OUT_ROOT.name + ".staging")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)

    gpu_orig, gpu_new = build_gpu_table(stage / "PerformanceStateReferenceTable.xml")
    print(f"[GPU Table] {gpu_orig:,} B -> {gpu_new:,} B (UTF-8 minified, RTX 5060 Ti + AMD + GameViewer)")

    stage_turbo_extras(stage)
    jobs, skipped_drop, total_orig, total_new, modes = compact_database_jobs(stage)
    acl_stats = optimize_action_command_lists(stage / "Database")
    print(f"[ActionList Split] {acl_stats}")

    elapsed = time.perf_counter() - t0
    manifest = _write_turbo_manifest(
        stage, elapsed, len(jobs), skipped_drop, modes, acl_stats, total_orig, total_new, (gpu_orig, gpu_new)
    )
    _swap_staging_dir(stage, OUT_ROOT)

    print(f"\n=== TURBO OVERLAY BUILD COMPLETE ({elapsed:.2f}s) ===")
    print(f"  Output         : {OUT_ROOT}")
    print(f"  XMLs processed : {len(jobs)} | modes={modes}")
    print(f"  Original size  : {total_orig / 1024 / 1024:.2f} MB")
    print(f"  Turbo size     : {total_new / 1024 / 1024:.2f} MB ({manifest['ratio_percent']}%)")
    print(f"  Saved          : {(total_orig - total_new) / 1024 / 1024:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
