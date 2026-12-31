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

import argparse
import concurrent.futures
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from turbo_xml_compaction import (
    compact_xml_spacing, decode_xml_bytes, minify_xml_lossless, strip_leading_prolog,
    process_one_xml, parse_xml_root, semantic_signature,
)

GAME_ROOT = Path(r"e:\疾风之刃")
FAST_OV_P4 = GAME_ROOT / "kritika_test" / "fast_overlay_p4"

def build_gpu_table(dst_path: Path, preset_root: Path | None = None) -> tuple[int, int]:
    raw = ((preset_root or FAST_OV_P4) / "PerformanceStateReferenceTable.xml").read_bytes()
    root = parse_xml_root(raw)
    for vendor, name in (("AMD", "amd radeon(tm) graphics"), ("Etc", "gameviewer virtual display adapter")):
        groups = root.findall(f"./PerformanceStateReferenceTable/{vendor}")
        if len(groups) != 1:
            raise ValueError(f"GPU table must contain exactly one {vendor} group")
        group = groups[0]
        if any(key.get("value", "").casefold() == name for key in group.iterfind("item/key")):
            continue
        item = ET.SubElement(group, "item", type="pair")
        ET.SubElement(item, "key", type="string", value=name)
        ET.SubElement(item, "value", type="int32", value="5501")

    text = ET.tostring(root, encoding="unicode")
    compact = minify_xml_lossless(text)
    if semantic_signature(compact, normalize_types=True) != semantic_signature(text, normalize_types=True):
        raise ValueError("GPU table changed during minification")
    output = compact.encode("utf-8")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst_path.write_bytes(output)
    return len(raw), len(output)


def _command_sections(path: Path) -> set[str]:
    try:
        root = parse_xml_root(path.read_bytes())
    except ET.ParseError as exc:
        raise ValueError(f"Invalid action XML: {path}") from exc
    return {
        node.tag for node in root.iter()
        if node.tag in {"ActionCommands", "OverrideCommands"}
        and (len(node) or (node.text and node.text.strip()))
    }


def _classify_action_items(db_root: Path, raw_items: list[str]) -> tuple[list[str], list[str], list[str]]:
    ordered: list[str] = []
    commands: list[str] = []
    overrides: list[str] = []
    seen: set[str] = set()
    classified: dict[Path, set[str]] = {}
    for value in raw_items:
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(value)
        rel = value.split("|", 1)[0].lstrip("/")
        if rel.lower().startswith("database/"):
            rel = rel[len("database/"):]
        path = db_root / rel
        if path not in classified:
            # Missing sources may be supplied by a different overlay; keep both routes.
            classified[path] = _command_sections(path) if path.is_file() else {"ActionCommands", "OverrideCommands"}
        if "ActionCommands" in classified[path]:
            commands.append(value)
        if "OverrideCommands" in classified[path]:
            overrides.append(value)
    return ordered, commands, overrides


def _action_list_xml(items: list[str]) -> bytes:
    body = "".join(f"<item value={quoteattr(value)}/>" for value in items)
    return f'<allm version="(0,0)"><ActionList type="array">{body}</ActionList></allm>'.encode("utf-8")


def _route_command_lists(text: str) -> str:
    # Work on the authored nodes, never on examples in comments, CDATA or other attributes.
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(text, parser=parser)
    for tag, filename in (
        ("ActionCommandListFilePath", "ActionCommandList_Turbo.xml"),
        ("OverrideCommandListFilePath", "OverrideCommandList_Turbo.xml"),
    ):
        nodes = list(root.iter(tag))
        if len(nodes) != 1 or "value" not in nodes[0].attrib:
            raise ValueError(f"DBList.xml must declare exactly one {tag} value")
        nodes[0].set("value", f"/Database/{filename}")
    return ET.tostring(root, encoding="unicode")


def optimize_action_command_lists(db_root: Path) -> dict[str, int]:
    """Partition real action records without counting XML comments, CDATA or file encoding bytes as commands."""
    action_file = db_root / "ActionList.xml"
    db_file = db_root / "DBList.xml"
    source = parse_xml_root(action_file.read_bytes())
    actions = source if source.tag == "ActionList" else source.find("ActionList")
    if actions is None:
        raise ValueError("ActionList.xml is missing its ActionList")
    raw_items = [item.attrib["value"] for item in actions.findall("item")]
    ordered, commands, overrides = _classify_action_items(db_root, raw_items)
    routes = _route_command_lists(decode_xml_bytes(db_file.read_bytes()))
    # Validate both authored inputs before publishing any generated list into the staging tree.
    action_file.write_bytes(_action_list_xml(ordered))
    (db_root / "ActionCommandList_Turbo.xml").write_bytes(_action_list_xml(commands))
    (db_root / "OverrideCommandList_Turbo.xml").write_bytes(_action_list_xml(overrides))
    db_file.write_bytes(routes.encode("utf-8"))
    return {
        "action_list_orig": len(raw_items),
        "action_list_dedup": len(ordered),
        "action_command_files": len(commands),
        "override_command_files": len(overrides),
    }


def stage_turbo_extras(stage: Path, game_root: Path):
    overlays = game_root / "kritika_test"
    # NOTE: Do NOT place FontConfig.txt here without FontConfig_zh-Hans.txt — Scaleform resolves
    # FontConfig_<lang>.txt relative to the directory containing FontConfig.txt (already served by path_6=fast_overlay_p4).
    for preset in ("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml"):
        shutil.copy2(overlays / "fast_overlay_p4" / preset, stage / preset)
    (stage / "Database").mkdir(parents=True, exist_ok=True)

    black_bik = game_root / "Resource" / "AppleMain" / "UI2" / "Movie" / "black.bik"
    if black_bik.is_file():
        for rel_bik in (Path("UI2/Movie/Intro.bik"), Path("Movie/Intro.bik")):
            dst_bik = stage / rel_bik
            dst_bik.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(black_bik, dst_bik)

    drop_raw = (overlays / "fast_overlay" / "Database" / "DropRuleInfos.xml").read_bytes()
    drop_clean = strip_leading_prolog(decode_xml_bytes(drop_raw))
    drop_min = compact_xml_spacing(drop_clean).strip()
    (stage / "Database" / "DropRuleInfos.xml").write_bytes(drop_min.encode("utf-8"))


def compact_database_jobs(stage: Path, db_root: Path):
    jobs: list[tuple[str, str]] = []
    skipped_drop = 0
    for src in db_root.rglob("*.xml"):
        rel = src.relative_to(db_root)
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
        "extras": [name for name in (
            "PerformanceStateReferenceTable.xml", "DefaultHigh.xml", "DefaultMedium.xml",
            "DefaultLow.xml", "Database/DropRuleInfos.xml", "Database/ActionCommandList_Turbo.xml",
            "Database/OverrideCommandList_Turbo.xml", "UI2/Movie/Intro.bik", "Movie/Intro.bik",
        ) if (stage / name).is_file()],
    }
    (stage / "turbo_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def _swap_staging_dir(stage: Path, out_root: Path) -> None:
    backup = out_root.with_name(out_root.name + ".old")
    if backup.exists() and not out_root.exists():
        backup.rename(out_root)
    if out_root.exists():
        if backup.exists():
            shutil.rmtree(backup)
        out_root.rename(backup)
    try:
        stage.rename(out_root)
    except OSError:
        if backup.exists() and not out_root.exists():
            backup.rename(out_root)
        raise
    if backup.exists():
        shutil.rmtree(backup)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a lossless Turbo overlay without changing Resource.")
    parser.add_argument("--game-root", type=Path, default=GAME_ROOT, help="Parent of Resource and kritika_test")
    root = parser.parse_args(argv).game_root.resolve()
    database = root / "Resource" / "Common" / "Database"
    overlays = root / "kritika_test"
    out_root = overlays / "fast_overlay_turbo"
    if not database.is_dir():
        print(f"ERROR: Missing {database}", file=sys.stderr)
        return 1

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="fast_overlay_turbo.staging-", dir=overlays) as tmp:
        stage = Path(tmp)
        gpu_orig, gpu_new = build_gpu_table(stage / "PerformanceStateReferenceTable.xml", overlays / "fast_overlay_p4")
        print(f"[GPU Table] {gpu_orig:,} B -> {gpu_new:,} B")
        stage_turbo_extras(stage, root)
        jobs, skipped_drop, total_orig, total_new, modes = compact_database_jobs(stage, database)
        acl_stats = optimize_action_command_lists(stage / "Database")
        print(f"[ActionList Split] {acl_stats}")
        elapsed = time.perf_counter() - t0
        manifest = _write_turbo_manifest(
            stage, elapsed, len(jobs), skipped_drop, modes, acl_stats, total_orig, total_new, (gpu_orig, gpu_new)
        )
        _swap_staging_dir(stage, out_root)

    print(f"\n=== TURBO OVERLAY BUILD COMPLETE ({elapsed:.2f}s) ===")
    print(f"  Output         : {out_root}")
    print(f"  XMLs processed : {len(jobs)} | modes={modes}")
    print(f"  Original size  : {total_orig / 1024 / 1024:.2f} MB")
    print(f"  Turbo size     : {total_new / 1024 / 1024:.2f} MB ({manifest['ratio_percent']}%)")
    print(f"  Saved          : {(total_orig - total_new) / 1024 / 1024:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
