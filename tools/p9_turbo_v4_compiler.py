#!/usr/bin/env python3
"""Build reversible, owner-local resource bundles; neither modify the client executable nor guess archives."""

import argparse
from decimal import Decimal
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from p9_bundle import checked, stage, digest, js, transfer
from p9_audio_mix import compile_mix
from p9_water_fx import compile_fx
from p9_combat_impact_compiler import build as impact
from p9_shader_packager import build as shaders
from p9_map_water_unlocker import build as navigation
from p9_weather_atmosphere_compiler import PRESETS, transform, build as atmosphere

REPO = Path(__file__).resolve().parents[1]
TAG = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<([a-zA-Z_:][\w:.-]*)\s+([^<>]*?)/>", re.S)
FIELDS = {
    "Direction",
    "Position",
    "Scale",
    "ExtraForce",
    "StartTime",
    "EndTime",
    "Gravity",
    "InitSpeed",
    "PlayTime",
    "Probability",
    "MinimapIconOffset",
    "ChangeTime",
    "TextureX",
    "TextureY",
    "WorldWidth",
    "WorldHeight",
    "BeginBlendingTime",
    "EndBlendingTime",
    "DamageRate",
    "HitTime",
    "Duration",
    "Interval",
    "Delay",
}
VAL = re.compile(r'(?<!\S)value="([^"]+)"')
TYPE = re.compile(r'(?<!\S)type="([^"]+)"')
FLOAT = re.compile(r"[-+]?[0-9]+\.[0-9]*0(?=[\s,)]|$)")
LINE = re.compile(rb'^\s*tr\s+"([^"\r\n]+)"\s*=')
TOKEN = re.compile(rb"[A-Za-z0-9_][A-Za-z0-9_:./-]*")


def turbo3():
    mod = REPO / "kritika_test/tools/build-turbo-overlay.py"
    spec = importlib.util.spec_from_file_location("turbo3", mod)
    v3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v3)
    return v3


def decode(raw):
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16le"), "utf-16le", raw[:2]
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16be"), "utf-16be", raw[:2]
    bom = raw[:3] if raw.startswith(b"\xef\xbb\xbf") else b""
    return raw[len(bom) :].decode("utf8"), "utf8", bom


def compact(raw, v3=None):
    text, codec, bom = decode(raw)
    count = 0

    def number(m):
        nonlocal count
        a = m.group()
        b = a.rstrip("0").rstrip(".")
        if Decimal(a).as_tuple().sign != Decimal(b).as_tuple().sign or Decimal(a) != Decimal(b):
            raise ValueError("changed decimal")
        count += 1
        return b

    def tag(m):
        name = m.group(1)
        if not name:
            return m.group()
        attrs = m.group(2)
        ty = TYPE.search(attrs)
        if ty:
            if not re.fullmatch(r"(?:float|double|vector|float[234]|Vector[234])", ty[1]):
                return m.group()
        elif name not in FIELDS:
            return m.group()
        v = VAL.search(attrs)
        if not v or not re.fullmatch(r"[0-9\(\)\s,+.\-]+", v[1]):
            return m.group()
        if not re.fullmatch(
            r"(?:[-+]?\d+(?:\.\d+)?|\(\s*[-+]?\d+(?:\.\d+)?(?:\s*,\s*[-+]?\d+(?:\.\d+)?){1,3}\s*\))",
            v[1],
        ):
            return m.group()
        a, b = v.span(1)
        offset = m.start(2) - m.start()
        return m.group()[: offset + a] + FLOAT.sub(number, v[1]) + m.group()[offset + b :]

    output = TAG.sub(tag, text)
    if v3:
        # Adopt v3's tested XML comment scanner/space compaction; do not retype containers or delete nodes.
        output = v3.WS_BETWEEN_TAGS_RE.sub("><", v3.strip_xml_comments_safe(output))
    if output == text:
        return raw, 0
    # Reject malformed original XML or output. Parse decoded text, preserving input BOM and declaration.
    for blob in [text, output]:
        if "<!DOCTYPE" in blob:
            raise ValueError("doctype")
        parser = ET.XMLParser(target=ET.TreeBuilder())
        parser.feed(blob)
        parser.close()
    return bom + output.encode(codec), count


def audit_table(path, out=None):
    changes = {}
    rows = dict(xml_files=0, changed=0, float_values=0, source=0, after=0, skipped=[])
    for p in sorted(path.rglob("*.xml")):
        if p.is_symlink() or p.stat().st_size > 32 * 1024 * 1024:
            continue
        b = p.read_bytes()
        rows["source"] += len(b)
        rows["xml_files"] += 1
        try:
            new, n = compact(b)
            rows["float_values"] += n
            rows["changed"] += int(b != new)
        except (ET.ParseError, ValueError, LookupError):
            rows["skipped"].append(p.relative_to(path).as_posix())
            new = b
        rows["after"] += len(new)
        if out and b != new:
            changes[p.relative_to(path).as_posix()] = (b, new)
    if out:
        stage(out, changes)
    return rows


def decoded_locale_reference(b, p, legacy):
    try:
        text = decode(b)[0].encode()
    except UnicodeError:
        # Locale identifiers use ASCII. Never reencode the original legacy text.
        legacy.append(p.name)
        text = b
    return text


def scan_locale_references(roots, keys, legacy):
    found = set()
    files = 0
    errors = []
    tree = hashlib.sha256()
    for i, root in enumerate(roots):
        for p in sorted(root.rglob("*")):
            if (
                p.is_symlink()
                or not p.is_file()
                or p.suffix.lower() not in (".xml", ".lua", ".ini", ".json", ".csv", ".txt")
            ):
                continue
            if p.name.lower().startswith("fontconfig"):
                continue
            b = p.read_bytes()
            tree.update(js([i, p.relative_to(root).as_posix(), digest(b)]))
            try:
                text = decoded_locale_reference(b, p, legacy)
                files += 1
                found.update(match[0] for match in TOKEN.finditer(text) if match[0] in keys)
            except UnicodeError:
                errors.append(p.name)
    return found, files, errors, tree


def approved_dead_tokens(proof, errors, legacy, raw, tree, keys, found, duplicates, roots):
    black = set()
    if proof:
        if (
            errors
            or legacy
            or proof["generation"] != digest(raw)
            or proof["tree"] != tree.hexdigest()
            or proof.get("all_dynamic_references_reviewed") is not True
        ):
            raise ValueError("unproven reference universe")
        black = {name.encode() for name in proof["approved_dead"]}
        if not black <= keys or black & (found | duplicates):
            raise ValueError("referenced, duplicate or unknown key")
        # A strict additional literal scan covers concatenated path tokens in non-ASCII strings.
        for root in roots:
            for p in root.rglob("*"):
                if p.is_symlink() or not p.is_file() or p.name.lower().startswith("fontconfig"):
                    continue
                if p.suffix.lower() not in (".xml", ".lua", ".ini", ".json", ".csv", ".txt"):
                    continue
                source = decode(p.read_bytes())[0].encode()
                if any(key in source for key in black):
                    raise ValueError("literal reference")
    return black


def font_audit(font, roots, proof=None, emit=None):
    """Never infer deadness from missing XML references; dynamic IDs require independent owner proof."""
    raw = font.read_bytes()
    keys = set()
    legacy = []
    duplicates = set()
    count = 0
    for line in raw.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        count += 1
        if m[1] in keys:
            duplicates.add(m[1])
        keys.add(m[1])
    found, files, errors, tree = scan_locale_references(roots, keys, legacy)
    black = approved_dead_tokens(proof, errors, legacy, raw, tree, keys, found, duplicates, roots)
    out = (
        raw
        if not black
        else b"".join(
            line for line in raw.splitlines(True) if not (LINE.match(line) and LINE.match(line)[1] in black)
        )
    )
    if emit:
        with emit.open("xb") as output:
            output.write(out)
    return dict(
        source_bytes=len(raw),
        generation=digest(raw),
        tree=tree.hexdigest(),
        after=digest(out),
        tr_lines=count,
        unique=len(keys),
        duplicates=len(duplicates),
        exact_token_references=len(found),
        unresolved=len(keys - found),
        deleted=len(black),
        readable_files=files,
        skipped=errors,
        ascii_token_only=legacy,
        scope="static token matches are a lower bound; unresolved != dead; no dynamic proof inferred",
    )


def eco(b):
    """Upper bound on emitted billboards, NOT pixel overdraw. Only for known optional water/spark layers."""
    root = ET.fromstring(b)
    duration = float(root.find(".//EmitterLifeTime").get("value"))
    amount = root.find(".//Spawn/Amount")
    interval = root.find(".//Spawn/Interval")
    a = int(float(amount.get("value")))
    dt = float(interval.get("value"))
    if not (0 < duration < 20 and a > 0 and 0.001 <= dt <= 5):
        raise ValueError("unverified emission")
    old = a * max(1, math.ceil(duration / dt - 1e-8))
    amount.set("value", str(max(1, a // 3)))
    interval.set("value", str(round(dt * 1.6, 6)))
    new = max(1, a // 3) * max(1, math.ceil(duration / (dt * 1.6) - 1e-8))
    return ET.tostring(root, encoding="utf-16", xml_declaration=False), old, new


def read_part(folder, original):
    changes = {}
    for row in json.loads((folder / "manifest.json").read_bytes())["files"]:
        key = row["path"]
        p = checked(original, key)
        old = None if row["before"] is None else p.read_bytes()
        data = checked(folder, "files/" + key).read_bytes()
        if (old is not None and digest(old) != row["before"]) or digest(data) != row["after"]:
            raise ValueError("mismatched part " + key)
        changes[key] = (old, data)
    return changes


def stage_compacted_resources(kit, tmp, pack, tier):
    original = tmp / "staging"
    shutil.copytree(kit / "database_all_32_classes", original / "Common/Database")
    shutil.copytree(kit / "fx_samples", original, dirs_exist_ok=True)
    impact(kit, tmp / "impact")
    compile_fx(original, tmp / "water")
    changes = read_part(tmp / "impact", original)
    changes.update(read_part(tmp / "water", original))
    reduced = [0, 0]
    v3 = turbo3()
    compacted = 0
    for p in (original / "Common/Database/Action/Player").glob("*.xml"):
        key = p.relative_to(original).as_posix()
        old, new = changes.get(key, (p.read_bytes(), p.read_bytes()))
        updated, n = compact(new, v3)
        compacted += n
        changes[key] = (old, updated)
    if tier == "intel-eco":
        for name, (old, new) in list(changes.items()):
            if old is None and name.lower().endswith(".particleinfo2"):
                data, a, b = eco(new)
                reduced[0] += a
                reduced[1] += b
                changes[name] = (None, data)
    rows = stage(pack / "resources", changes)
    return original, rows, compacted, reduced


def build(kit, out, tier, weather, proof=None):
    if out.exists():
        raise ValueError("choose a new output folder")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        tmp = Path(tmp)
        pack = tmp / "result"
        pack.mkdir()
        original, rows, compacted, reduced = stage_compacted_resources(kit, tmp, pack, tier)
        audio = compile_mix(original / "Common/Database/SoundInfo.xml", tier)
        (pack / "audio.json").write_bytes(js(audio))
        for src in [
            "impact/p9-actor-effects.json",
            "impact/p9-impact-audit.json",
            "water/bindings.json",
        ]:
            shutil.copy2(tmp / src, pack / Path(src).name)
        shader = shaders(kit / "shaders_extracted", pack / "shaders", tier)
        maps = kit / "maps/sample_water_maps"
        navigation(maps, tmp / "nav", proof)
        atmosphere(maps, tmp / "weather", weather)
        rewritten = read_part(tmp / "nav", maps)
        for p in maps.rglob("*.exportedmap"):
            key = p.relative_to(maps).as_posix()
            old = p.read_bytes()
            rewritten[key] = (old, transform(rewritten.get(key, (old, old))[1], weather))
        map_rows = stage(pack / "maps", rewritten)
        for name in ["nav/water_zones_nav.json", "nav/map-audit.json", "weather/atmosphere.json"]:
            shutil.copy2(tmp / name, pack / Path(name).name)
        result = dict(
            version=4,
            tier=tier,
            weather=weather,
            resources=len(rows),
            shaders=len(shader),
            map_files=len(map_rows),
            compact_action_floats=compacted,
            estimated_emitted_sprites=reduced,
            note="billboard budget model; GPU coverage, Windows startup and FMOD pending",
        )
        (pack / "receipt.json").write_bytes(js(result))
        pack.rename(out)
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("kit", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--tier", choices=["gpu-max", "intel-eco"], required=True)
    b.add_argument("--weather", choices=PRESETS, default="sunny-crisp")
    b.add_argument("--proof", type=Path)
    f = sub.add_parser("font")
    f.add_argument("font", type=Path)
    f.add_argument("roots", type=Path, nargs="+")
    f.add_argument("--proof", type=Path)
    f.add_argument("--emit", type=Path)
    x = sub.add_parser("xml")
    x.add_argument("database", type=Path)
    x.add_argument("--out", type=Path)
    a = p.parse_args()
    proof = json.loads(a.proof.read_bytes()) if getattr(a, "proof", None) else None
    if a.action == "font":
        result = font_audit(a.font, a.roots, proof, a.emit)
    elif a.action == "xml":
        result = audit_table(a.database, a.out)
    else:
        result = build(a.kit, a.out, a.tier, a.weather, proof)
    print(json.dumps(result, indent=2))
