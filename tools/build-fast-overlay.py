#!/usr/bin/env python3
"""Generate, verify, or roll back a private client overlay without changing Resource."""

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


def write_overlay_manifest(
    resource, dest, locale, live_sources, outputs, evidence, counts, fmt, database, trim_count, peers
):
    for rel, sha in live_sources.items():
        require(digest(source_only(resource, rel)) == sha, f"source changed during build: {rel}")
    spec_bytes_saved = sum(
        live_size(resource, DB + x) - (dest / "Database" / x).stat().st_size
        for x in ("GlobalPreloading.xml", "MapRenderTimeInfo.xml", FONT, "DropRuleInfos.xml")
        if f"Database/{x}" in outputs
    )
    live_path = dest / LAUNCH_VERIFY
    live_path.write_text(
        "".join(f"{v['sha256']}  {k}\n" for k, v in sorted(outputs.items())),
        encoding="ascii",
        newline="\n",
    )
    manifest = {
        "schema": 1,
        "client_build_sha256": BUILD,
        "locale": locale,
        "files": outputs,
        "launch_manifest_sha256": digest(live_path),
        "source_hashes": live_sources,
        "spec_hashes": evidence,
        "gpu_table": counts,
        "preloading": fmt,
        "database_review": database,
        "trim_count": trim_count,
        "estimated_parse_input_bytes_avoided": spec_bytes_saved,
        "overlay_payload_bytes": sum(x["bytes"] for x in outputs.values()),
        "companion_storage": peers,
    }
    (dest / MANIFEST).write_bytes(manifest_json(manifest))
    verify(dest)
    return manifest


def prepare(resource, spec, dest, locale, hardlink, asset_index, models=None, trim_drop_rules=False):
    evidence, db_spec_path = read_overlay_evidence(resource, spec)
    live_sources = {}
    outputs = {}
    peers = {}
    fmt = {}

    def read(relative):
        path = source_only(resource, relative)
        live_sources[relative] = digest(path)
        return path

    def write(rel, payload):
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        outputs[rel] = {"sha256": digest(path), "bytes": path.stat().st_size}
        return path

    gpu, counts = modern_gpu_table(read("AppleMain/" + GPU_TABLE), models or gpu_models())
    write(GPU_TABLE, gpu)
    for name in GPU_PRESETS:
        write(name, tuned_preset(read("AppleMain/" + name)))
    database = database_evidence(read(DB + "DBList.xml"), db_spec_path)
    trim_count = 0
    if trim_drop_rules:
        read(DB + "DropRuleInfos.xml")
        write("Database/DropRuleInfos.xml", xml_bytes(EMPTY_DROP_RULE_XML, "utf-16le", b"\xff\xfe"))
        trim_count = 1
    for name, cleanup in (
        ("GlobalPreloading.xml", dedup_preload),
        ("MapRenderTimeInfo.xml", dedup_map_schedule),
    ):
        updated, rec = cleanup(read(DB + name), asset_index)
        fmt[name] = rec
        if updated is not None:
            write("Database/" + name, updated)

    prepare_overlay_locale(locale, read, write, dest, hardlink, live_sources, outputs, peers, fmt)
    return write_overlay_manifest(
        resource, dest, locale, live_sources, outputs, evidence, counts, fmt, database, trim_count, peers
    )


def live_size(resource, rel):
    return source_only(resource, rel).stat().st_size


def verify(root):
    root = no_links(root)
    manifest_path = source_only(root, MANIFEST)
    require(manifest_path.stat().st_size < MIB, "oversized overlay manifest")
    x = json.loads(manifest_path.read_bytes())
    require(
        x.get("schema") == 1 and x["client_build_sha256"] == BUILD,
        "unmanaged/wrong-version overlay folder",
    )
    require({GPU_TABLE, *GPU_PRESETS} <= x["files"].keys() <= OWNED, "unexpected file inventory")
    if x["locale"] == "zh-Hans":
        require(
            {"Database/" + FONT, "Database/" + ZH_FONT} <= x["files"].keys(),
            "missing co-located Chinese font companion",
        )
    else:
        require(
            not ({"Database/" + FONT, "Database/" + ZH_FONT} & x["files"].keys()),
            "language cover requires explicit zh-Hans choice",
        )
    actual = set()
    for p in root.rglob("*"):
        no_links(p)
        if p.is_file():
            actual.add(p.relative_to(root).as_posix())
    require(actual == set(x["files"]) | {MANIFEST, LAUNCH_VERIFY}, "untracked/missing overlay files")
    rows = []
    for rel, entry in sorted(x["files"].items()):
        p = source_only(root, rel)
        require(
            p.stat().st_size == entry["bytes"] and digest(p) == entry["sha256"],
            f"overlay bytes changed: {rel}",
        )
        rows.append(f"{entry['sha256']}  {rel}\n")
    proof = source_only(root, LAUNCH_VERIFY)
    require(
        proof.read_bytes() == "".join(rows).encode("ascii")
        and digest(proof) == x["launch_manifest_sha256"],
        "launch manifest mismatch",
    )
    return x


def publish_locked(resource, spec, out, locale, hardlink, asset_index, models, trim_drop_rules=False):
    old = out.with_name(out.name + ".previous")
    no_links(old)
    if out.exists():
        before = verify(out)  # Refuse unowned or manually changed active trees.
    else:
        before = None
    with tempfile.TemporaryDirectory(prefix=".p4-overlay-", dir=out.parent) as temp:
        stage = Path(temp) / "candidate"
        stage.mkdir()
        x = prepare(
            resource, spec, stage, locale, hardlink, asset_index, models, trim_drop_rules=trim_drop_rules
        )
        if before == x:
            return x, "unchanged"
        require(not old.exists(), "previous overlay kept; use --rollback or move it yourself")
        if before is not None:
            out.rename(old)
        try:
            stage.rename(out)
        except BaseException:
            if before is not None:
                old.rename(out)
            raise
    return x, "published"


def run_locked(out, action):
    out = no_links(out)
    lock = no_links(out.with_name(out.name + ".build.lock"))
    # Close an exclusive-create lock file before altering directory names on NTFS.
    with lock.open("xb"):
        pass
    try:
        return action()
    finally:
        lock.unlink()


def build(
    resource,
    spec,
    out,
    locale=None,
    hardlink=False,
    asset_index=None,
    models=None,
    trim_drop_rules=False,
):
    resource = no_links(resource)
    spec = no_links(spec) if spec is not None else None
    out = no_links(out)
    for root in [r for r in (resource, spec) if r is not None]:
        require(
            root.is_dir() and not (root == out or root in out.parents or out in root.parents),
            "output and all source trees must be disjoint",
        )
    require(out.parent.is_dir() and not out.name.endswith(".previous"), "bad output path")
    return run_locked(
        out,
        lambda: publish_locked(
            resource, spec, out, locale, hardlink, asset_index, models, trim_drop_rules=trim_drop_rules
        ),
    )


def rollback(out):
    out = no_links(out)
    old = no_links(out.with_name(out.name + ".previous"))

    def swap():
        verify(out)
        previous = verify(old)
        saved = out.with_name("." + out.name + ".replaced-" + uuid.uuid4().hex)
        out.rename(saved)
        try:
            old.rename(out)
        except BaseException:
            saved.rename(out)
            raise
        # Preserve the replaced generation; rollback is reversible too.
        saved.rename(old)
        return previous

    return run_locked(out, swap)


def write_overlay_test_inputs(root):
    res = root / "Resource"
    app = res / "AppleMain"
    db = res / DB
    spec = root / "spec"
    for p in (app, db, spec / "engine", spec / "Resource/Common/Database"):
        p.mkdir(parents=True)
    (spec / SPECS[0]).write_text("synthetic\n")
    (spec / SPECS[1]).write_bytes(manifest_json({"build_sha256": BUILD, "identified_calls": 490}))
    (spec / SPECS[2]).write_text("{}\n")
    (db / "DBList.xml").write_text(
        '<allm><DatabaseList><D type="resource" '
        'value="/Database/DropRuleInfos.xml"/></DatabaseList></allm>'
    )
    shutil.copyfile(db / "DBList.xml", spec / SPECS[3])
    (db / "DropRuleInfos.xml").write_text("<FakeLootLogic/>")
    (app / GPU_TABLE).write_bytes(
        (
            "\ufeff<allm>\r\n"
            '<PerformanceStateReferenceTable type="PerformanceStateReferenceTable">\r\n'
            '<Nvidia type="associative_array">\r\n</Nvidia>\r\n'
            '<AMD type="associative_array">\r\n</AMD>\r\n'
            '<Etc type="associative_array" />\r\n</PerformanceStateReferenceTable>\r\n</allm>\r\n'
        ).encode("utf-16le")
    )
    for p in GPU_PRESETS:
        (app / p).write_bytes(
            b"\xef\xbb\xbf<allm>\r\n<Option>\r\n"
            b' <ForegroundMaxFrameRate type="float" value="100" />\r\n'
            b' <BackgroundMaxFrameRate type="float" value="20" />\r\n</Option>\r\n</allm>\r\n'
        )

    (db / FONT).write_bytes(
        (
            '\ufeff[FontConfig "ko-KR"]\r\nfontlib "fonts_kr.swf"\r\n'
            'tr "repeat" = "Korean"\r\ntr "unique" = "Korean-only"\r\n'
            'tr "ambiguous" = "keep next fallback"\r\n'
        ).encode()
    )
    (db / ZH_FONT).write_bytes(
        (
            '\ufeff[FontConfig "zh-Hans"]\r\nfontlib "fonts_ch.swf"\r\n'
            'tr "repeat" = "Chinese"\r\ntr "ambiguous" = "not sure "quoted""\r\n'
        ).encode()
    )

    (db / "GlobalPreloading.xml").write_bytes(
        b'<allm>\r\n<GlobalPreloadList type="array">\r\n'
        b'<!-- <item type="resource" value="/Map/Nope" /> -->\r\n'
        b' <item type="resource" value="/Map/A.xml" />\r\n'
        b' <item type="resource" value="/Map/A.xml" />\r\n</GlobalPreloadList>\r\n</allm>\r\n'
    )
    cond = (
        '<item type="Apple::Sdb::MapRenderTimeInfo::Condition"><MapPath type="resource" '
        'value="/Map/A"/><EndTime value="12"/></item>'
    )
    (db / "MapRenderTimeInfo.xml").write_bytes(
        (
            "\ufeff<allm>\r\n<MapRenderTimeInfo>\r\n"
            "<ConditionInfos>" + cond + cond + cond.replace('"12"', '"13"') + "</ConditionInfos>\r\n"
            "<ConditionInfos>" + cond + "</ConditionInfos>\r\n</MapRenderTimeInfo>\r\n</allm>\r\n"
        ).encode("utf-16le")
    )
    return res, app, db, spec


def self_test():
    with tempfile.TemporaryDirectory(prefix="kritika-p4-fixture-") as folder:
        root = Path(folder)
        res, app, db, spec = write_overlay_test_inputs(root)
        graph = {
            "reference_score": 5501,
            "vendors": {
                "Nvidia": ["geforce rtx 5060 ti"],
                "AMD": ["radeon rx 9060"],
                "Etc": ["intel arc b580 graphics"],
            },
        }
        output = root / "fast_overlay"
        initial = {p: digest(p) for p in res.rglob("*") if p.is_file()}
        x, tag = build(res, spec, output, models=graph)
        old_files = {p.relative_to(output): digest(p) for p in output.rglob("*") if p.is_file()}
        assert tag == "published" and x["trim_count"] == 0 and "font" in x["preloading"]
        assert not (output / "Database/DropRuleInfos.xml").exists()
        same, tag = build(res, spec, output, models=graph)
        assert tag == "unchanged" and initial == {p: digest(p) for p in initial} and same == x
        y, tag = build(res, spec, output, "zh-Hans", True, models=graph)
        assert tag == "published" and y["preloading"]["font"]["removed"] == 1
        f = (output / "Database" / FONT).read_bytes()
        assert b'"repeat"' not in f and b'"unique"' in f and b'"ambiguous"' in f
        assert (output / "Database" / ZH_FONT).read_bytes() == (db / ZH_FONT).read_bytes()
        assert y["preloading"]["GlobalPreloading.xml"]["exact_duplicates_removed"] == 1
        assert (
            y["preloading"]["MapRenderTimeInfo.xml"]["exact_duplicates_removed_same_condition_scope"] == 1
        )
        assert xml(output / "DefaultHigh.xml").find("Option/ForegroundMaxFrameRate").get("value") == "144"
        assert x == rollback(output)
        assert old_files == {p.relative_to(output): digest(p) for p in output.rglob("*") if p.is_file()}
        assert initial == {p: digest(p) for p in initial}
        try:
            build(res, spec, app / "nope", models=graph)
        except ValueError:
            pass
        else:
            raise AssertionError("source-root writes accepted")
        (output / "DefaultHigh.xml").write_text("synthetic corruption")
        try:
            verify(output)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupted overlay accepted")
        assert not output.with_name(output.name + ".build.lock").exists()
    return {
        "self_test": True,
        "checks": "GPU groups, UTF-16LE/CRLF, native frame settings, "
        "DB keep rules, locale dedup, exact schedule scope, idempotence, rollback, tamper refusal",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-root", type=Path)
    parser.add_argument("--spec-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--locale", choices=("zh-Hans",))
    parser.add_argument("--font-companion", choices=("copy", "hardlink"), default="copy")
    parser.add_argument("--asset-index", type=Path)
    parser.add_argument(
        "--trim-drop-rules",
        action="store_true",
        help="Emit verified client-only empty DropRuleInfos.xml shell (server still reads Resource)",
    )
    parser.add_argument("--self-test", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--verify", action="store_true")
    group.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
        return
    require(args.output is not None, "supply --output")
    if args.rollback or args.verify:
        x = rollback(args.output) if args.rollback else verify(args.output)
        operation = "rolled-back" if args.rollback else "verified"
    else:
        require(args.resource_root, "supply --resource-root")
        require(
            args.font_companion != "hardlink" or args.locale == "zh-Hans",
            "hardlink only applies to the confirmed zh-Hans companion",
        )
        x, operation = build(
            args.resource_root,
            args.spec_root,
            args.output,
            args.locale,
            args.font_companion == "hardlink",
            index_paths(args.asset_index),
            trim_drop_rules=args.trim_drop_rules,
        )
    print(
        json.dumps(
            {
                "operation": operation,
                "files": len(x["files"]),
                "gpu_table": x["gpu_table"],
                "preloading": x["preloading"],
                "trim_count": x["trim_count"],
                "estimated_parse_input_bytes_avoided": x["estimated_parse_input_bytes_avoided"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, ET.ParseError) as exc:
        raise SystemExit(f"overlay refused: {exc}") from None
