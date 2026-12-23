# 【模块职责】维护自有独立覆盖层的字体、GPU、预载与尺寸清单转换。
# 【上游入口与下游输出】build-fast-overlay 提供原始只读目录、策略与模型清单；返回待发布数据。
# 【线程模型与不变量】不负责发布或回滚，不修改游戏基线；目录输出顺序稳定。
# 【安全修改指南（供人类与轻量 AI 阅读）】更改清单规则后运行独立覆盖层生成、校验与回滚自测。
"""Font, GPU, preload and directory-catalog transformations for the private overlay.

Publishing and rollback belong to the command entry. These transformations do not write the stock directory.
"""

from __future__ import annotations

import argparse
import collections
import html
import json
import os
import re
import shutil
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from p4_engine import (
    BASE,
    BUILD,
    MIB,
    digest,
    manifest_json,
    no_links,
    require,
    source_only,
    xml,
    xml_text,
)

GPU_TABLE = "PerformanceStateReferenceTable.xml"
GPU_PRESETS = ("DefaultHigh.xml", "DefaultMedium.xml", "DefaultLow.xml")
FONT = "FontConfig.txt"
ZH_FONT = "FontConfig_zh-Hans.txt"
DB = "Common/Database/"
MANIFEST = "fast_overlay.manifest.json"
LAUNCH_VERIFY = "fast_overlay.files.sha256"
SPECS = (
    "README_MANIFEST.md",
    "engine/ENGINE_CONFIG_REGISTRY_490.json",
    "engine/audit-client-config-output.json",
    "Resource/Common/Database/DBList.xml",
)
TRIM_CANDIDATES = frozenset(
    {
        "DropRuleInfos.xml",
        "FishingDropRuleInfos.xml",
        "FishingDropRuleExtraInfos.xml",
        "NpcDropInfoList.xml",
    }
)
TR_KEY = re.compile(r'^\s*tr\s+"((?:[^"\\]|\\.)*)"\s*=')
TR_UNAMBIGUOUS = re.compile(r'^\s*tr\s+"((?:[^"\\]|\\.)*)"\s*=\s*"(?:[^"\\]|\\.)*"\s*$')
GPU_KEY = re.compile(r"[a-z0-9][a-z0-9 .-]{3,99}\Z")
OWNED = {
    GPU_TABLE,
    *GPU_PRESETS,
    "Database/" + FONT,
    "Database/" + ZH_FONT,
    "Database/GlobalPreloading.xml",
    "Database/MapRenderTimeInfo.xml",
    "Database/DropRuleInfos.xml",
}
EMPTY_DROP_RULE_XML = (
    '<?xml version="1.0" encoding="utf-16"?>\r\n'
    '<allm version="(0,0)">\r\n'
    '  <DropRuleInfos type="associative_array" />\r\n'
    "</allm>\r\n"
)


def xml_bytes(text, encoding, bom):
    ET.fromstring(text)
    return bom + text.encode(encoding)


def gpu_models():
    doc = json.loads((BASE / "tools/p4-gpu-models.json").read_bytes())
    require(doc["schema"] == 1 and doc["reference_score"] == 5501, "unrecognized model manifest")
    require(set(doc["vendors"]) == {"Nvidia", "AMD", "Etc"}, "unknown GPU vendor")
    for name, rows in doc["vendors"].items():
        require(
            len(set(rows)) == len(rows) and all(GPU_KEY.fullmatch(v) for v in rows),
            f"invalid or duplicate model: {name}",
        )
    return doc


def gpu_aliases(vendor, primary):
    if vendor == "Nvidia":
        return (primary, "nvidia " + primary)
    if vendor == "AMD":
        return (primary, "amd " + primary, primary + " graphics", "amd " + primary + " graphics")
    return (primary, primary.removesuffix(" graphics"), primary.removeprefix("intel "))


def modern_gpu_table(source, models):
    text, enc, bom = xml_text(source)
    root = ET.fromstring(text)
    table = root.find("PerformanceStateReferenceTable")
    require(
        root.tag == "allm" and table is not None and enc == "utf-16le" and "\r\n" in text,
        "unexpected GPU table schema or encoding",
    )
    counts = {}
    for vendor, rows in models["vendors"].items():
        group = table.find(vendor)
        require(
            group is not None and group.get("type") == "associative_array",
            f"unexpected GPU table group: {vendor}",
        )
        existing = {
            x.find("key").get("value").casefold(): x.find("value").get("value")
            for x in group.findall("item")
        }
        aliases = {a for model in rows for a in gpu_aliases(vendor, model)}
        pending = sorted(aliases - existing.keys())
        score = str(models["reference_score"])
        require(
            all(existing[a] == score for a in aliases & existing.keys()),
            f"modern GPU collides with an existing non-profile score: {vendor}",
        )
        counts[vendor] = {
            "model_names": len(rows),
            "aliases_total": len(aliases),
            "aliases_added": len(pending),
        }
        if not pending:
            continue
        block = "".join(
            '            <item type="pair">\r\n'
            f'                <key type="string" value="{html.escape(alias)}" />\r\n'
            f'                <value type="int32" value="{score}" />\r\n'
            "            </item>\r\n"
            for alias in pending
        )
        group_end = re.compile(rf"(?m)^([ \t]*)</{vendor} *>\r?$")
        found = group_end.search(text)
        if not found:
            compact_empty = re.compile(rf'(?m)^([ \t]*)<{vendor} type="associative_array" */>\r?$')
            found = compact_empty.search(text)
            require(found is not None, f"expected one well-formed vendor group: {vendor}")
            indent = found.group(1)
            replacement = f'{indent}<{vendor} type="associative_array">\r\n{block}{indent}</{vendor}>\r'
            text = text[: found.start()] + replacement + text[found.end() :]
        else:
            text = text[: found.start()] + block + text[found.start() :]
    return xml_bytes(text, enc, bom), counts


def tuned_preset(source):
    text, enc, bom = xml_text(source)
    opt = ET.fromstring(text).find("Option")
    require(opt is not None, f"missing native Option: {source.name}")
    for key, val in (("ForegroundMaxFrameRate", 144), ("BackgroundMaxFrameRate", 60)):
        refs = opt.findall(key)
        require(
            len(refs) == 1 and refs[0].get("type") == "float",
            f"missing/ambiguous float {key}: {source.name}",
        )
        pattern = rf'(<{key}\s+type="float"\s+value=")[^"]+("\s*/>)'
        text, n = re.subn(pattern, lambda m: m[1] + str(val) + m[2], text)
        require(n == 1, f"unexpected layout: {key}")
    return xml_bytes(text, enc, bom)


def font_lines(path):
    path = no_links(path)
    require(path.stat().st_size <= 96 * MIB, "oversized font table")
    raw = path.read_bytes()
    require(
        raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw,
        "expected the pinned UTF-8 BOM/CRLF font table",
    )
    lines = raw[3:].decode("utf-8").split("\r\n")
    require(
        "\n" not in "".join(lines) and "\r" not in "".join(lines), "mixed line terminators in font table"
    )
    return lines, len(raw)


def dedup_fonts(ko_path, zh_path):
    ko, ko_len = font_lines(ko_path)
    zh, _ = font_lines(zh_path)
    require(
        ko[0] == '[FontConfig "ko-KR"]' and zh[0] == '[FontConfig "zh-Hans"]',
        "unexpected base/fallback font language",
    )
    zh_seen = collections.Counter(m[1] for line in zh if (m := TR_KEY.match(line)))
    cover = {m[1] for line in zh if (m := TR_UNAMBIGUOUS.fullmatch(line)) and zh_seen[m[1]] == 1}
    ko_seen = collections.Counter(m[1] for line in ko if (m := TR_KEY.match(line)))
    # Match literal keys exactly. Preserve non-tr directives, ambiguous Chinese values,
    # Korean duplicate keys, comments and each surviving original line byte-for-byte.
    remove = cover & {k for k, n in ko_seen.items() if n == 1}
    retained = [line for line in ko if not ((m := TR_KEY.match(line)) and m[1] in remove)]
    payload = b"\xef\xbb\xbf" + "\r\n".join(retained).encode("utf-8")
    return payload, {
        "base_entries": sum(ko_seen.values()),
        "zh_entries": sum(zh_seen.values()),
        "ko_only_keys": len(ko_seen.keys() - zh_seen.keys()),
        "removed": len(remove),
        "extra_keys_retained_conservatively": len((ko_seen.keys() & zh_seen.keys()) - remove),
        "source_bytes": ko_len,
        "overlay_bytes": len(payload),
    }


def resource_path(value):
    name, sep, suffix = value.partition("|")
    parts = name.replace("\\", "/").lstrip("/").split("/")
    if not name.startswith("/") or any(p in ("", ".", "..") or ":" in p for p in parts):
        return None
    return "/".join(parts), suffix if sep else ""


def index_paths(path):
    if path is None:
        return None
    value = json.loads(no_links(path).read_bytes())
    require(
        value["complete_mount_inventory"] is True and isinstance(value["paths"], list),
        "must be a complete, owner-supplied mount inventory",
    )
    locations = {resource_path("/" + str(v).lstrip("/")) for v in value["paths"]}
    require(None not in locations and all(not s for _, s in locations), "invalid asset inventory path")
    return {n.casefold() for n, _ in locations}


def ref_counts(tree, asset_index):
    refs = [resource_path(e.get("value", "")) for e in tree.iter() if e.get("type") == "resource"]
    raw = [r for r in refs if r is not None]
    return {
        "references": len(refs),
        "malformed_paths": len(refs) - len(raw),
        "duplicate_references_any_context": len(raw) - len(set(raw)),
        "known_missing_against_complete_inventory": (
            None if asset_index is None else sum(1 for n, _ in raw if n.casefold() not in asset_index)
        ),
    }


def dedup_preload(path, asset_index):
    text, enc, bom = xml_text(path)
    root = ET.fromstring(text)
    data = ref_counts(root, asset_index)
    arr = root.find("GlobalPreloadList")
    require(
        root.tag == "allm" and len(root) == 1 and arr is not None and arr.get("type") == "array",
        "unexpected preload root",
    )
    # Recognize complete simple resource lines only. Protect commented examples.
    token = re.compile(
        r'<!--[\s\S]*?-->|(?m:^[ \t]*<item\s+type="resource"\s+value="([^"]+)"\s*/>[ \t]*\r?\n)'
    )
    seen = set()
    removed = 0

    def unique(m):
        nonlocal removed
        if m[1] is None:
            return m[0]
        key = resource_path(html.unescape(m[1]))
        if key is None:
            return m[0]
        if key in seen:
            removed += 1
            return ""
        seen.add(key)
        return m[0]

    changed = token.sub(unique, text) if all(e.tag == "item" and len(e) == 0 for e in arr) else text
    data["exact_duplicates_removed"] = removed
    return (xml_bytes(changed, enc, bom) if removed else None), data


def fingerprint(node):
    return (
        node.tag,
        tuple(sorted(node.attrib.items())),
        (node.text or "").strip(),
        tuple(fingerprint(c) for c in node),
    )


def dedup_map_schedule(path, asset_index):
    text, enc, bom = xml_text(path)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(text, parser=parser)
    data = ref_counts(root, asset_index)
    removed = 0
    for conditions in root.iter("ConditionInfos"):
        seen = set()
        for entry in list(conditions):
            if entry.tag != "item" or entry.get("type") != "Apple::Sdb::MapRenderTimeInfo::Condition":
                continue
            key = fingerprint(entry)
            if key in seen:
                conditions.remove(entry)
                removed += 1
            else:
                seen.add(key)
    data["exact_duplicates_removed_same_condition_scope"] = removed
    if not removed:
        return None, data
    # Do not normalize existing formats: preserve XML declaration, CRLF and BOM;
    # avoid reserializing real schedules unless an exact duplicate was found.
    declaration = re.match(r"<\?xml[^?]*\?>", text)
    out = ((declaration[0] + "\n") if declaration else "") + ET.tostring(root, encoding="unicode")
    return xml_bytes(out.replace("\n", "\r\n") + "\r\n", enc, bom), data


def database_evidence(path, spec_path):
    root = xml(path).find("DatabaseList")
    spec = xml(spec_path).find("DatabaseList")
    require(root is not None and spec is not None, "no native DatabaseList")
    require(fingerprint(root) == fingerprint(spec), "local DBList differs from the supplied evidence")
    rows = []
    for child in root:
        raw = child.get("value") if child.get("type") == "resource" else None
        if raw is None:
            continue
        parts = resource_path(raw)
        require(parts is not None, f"invalid reference in DBList: {child.tag}")
        name, subkey = parts
        is_candidate = "/" in name and name.rsplit("/", 1)[1] in TRIM_CANDIDATES
        rows.append(
            {
                "field": child.tag,
                "mounted_path": name,
                "qualifier": subkey or None,
                "action": "retained",
                "reason": (
                    "client reads shared DBList; absence of dynamic "
                    "business use is not independently proved"
                    if is_candidate
                    else "not a verified server-only table"
                ),
            }
        )
    return {
        "children": len(root),
        "references": len(rows),
        "distinct_paths": len({r["mounted_path"] for r in rows}),
        "entries": rows,
    }


def read_overlay_evidence(resource, spec):
    if spec is not None:
        evidence = {name: digest(source_only(spec, name)) for name in SPECS}
        registry = json.loads((spec / SPECS[1]).read_bytes())
        db_spec_path = source_only(spec, SPECS[3])
    else:
        reg_path = BASE / "docs/ENGINE_CONFIG_REGISTRY_490.json"
        require(reg_path.is_file(), "missing local docs/ENGINE_CONFIG_REGISTRY_490.json; pass --spec-root")
        evidence = {"local_registry": digest(reg_path)}
        registry = json.loads(reg_path.read_bytes())
        db_spec_path = source_only(resource, DB + "DBList.xml")
    require(
        registry["build_sha256"] == BUILD and registry["identified_calls"] == 490,
        "spec is not the pinned client build",
    )
    return evidence, db_spec_path


def prepare_overlay_locale(locale, read, write, dest, hardlink, live_sources, outputs, peers, fmt):
    if locale == "zh-Hans":
        ko, zh = read(DB + FONT), read(DB + ZH_FONT)
        data, stats = dedup_fonts(ko, zh)
        write("Database/" + FONT, data)
        peer = dest / "Database" / ZH_FONT
        if hardlink:
            try:
                os.link(zh, peer, follow_symlinks=False)
            except OSError:
                shutil.copyfile(zh, peer)
        else:
            shutil.copyfile(zh, peer)
        require(digest(peer) == live_sources[DB + ZH_FONT], "companion changed")
        outputs["Database/" + ZH_FONT] = {"sha256": digest(peer), "bytes": peer.stat().st_size}
        peers["Database/" + ZH_FONT] = "hardlink" if peer.samefile(zh) else "copy"
        fmt["font"] = stats
    else:
        fmt["font"] = {"enabled": False, "reason": "locale not explicitly confirmed zh-Hans"}
