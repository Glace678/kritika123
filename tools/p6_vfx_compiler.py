#!/usr/bin/env python3
# 【模块职责】审查并生成自有视觉资源配置覆盖，不更改源目录。
# 【上游入口与下游输出】明确的本地输入、散装候选清单、现有配置与可恢复覆盖包。
# 【线程模型与不变量】单文件出版；候选列举不等于批准，原字段保护仍在 inventory/scan。
# 【安全修改指南（供人类与轻量 AI 阅读）】原CLI核对构建、还原、缺上下文、失败出版和已有候选不覆盖。
"""Audit and stage approved cosmetic changes without rewriting the source Resource tree."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from xml.parsers.expat import ExpatError

from combat_feel_overlay import XmlSource
from p6_assets import Source, digest, emit, js, key, legal, switch

FORMATS = {".particleinfo2", ".effectinfo", ".trailinfo", ".decalinfo", ".zoomblurinfo", ".fx", ".ascp"}
EFFECT_REFS = FORMATS - {".fx", ".ascp"}
CONTROL = {"aoevisualinfo.xml", "damagefontinfo.xml", "outlineinfo.xml"}
MARKER = re.compile(r"boss|warning|telegraph|aoe", re.I)
TRACK = {
    "EmitterLifeTime",
    "Spawn",
    "Interval",
    "Amount",
    "LifeTime",
    "DiffuseFactor",
    "Alpha",
    "RenderOrder",
    "ParticleEvents",
    "PolygonEvents",
    "DynamicLightEvents",
    "LevelInterpolants",
    "SamplingInterval",
}
SIX = D(".000001")
FLOAT = r"[+]?(?:\d+(?:\.\d*)?|\.\d+)"
PAIR = re.compile(r"(\(\s*)(" + FLOAT + r")(\s*,\s*)(" + FLOAT + r")(\s*\))")


def select(n):
    p = PurePosixPath(n.casefold())
    return p.suffix in FORMATS or p.name in CONTROL


def alias_keys(name):
    s = name.casefold().lstrip("/")
    return {s, s.removeprefix("resource/"), s.removeprefix("applemain/")}


def scalar(node):
    if node is None or node.get("type", "") not in ("", "float", "int32", "uint32"):
        return None
    s = node.get("value", "")
    if not re.fullmatch(FLOAT, s):
        return None
    v = D(s)
    return v if 0 <= v <= 1000000 else None


def six(x, positive=True):
    low = SIX if positive else D(0)
    return max(low, x.quantize(SIX, rounding=ROUND_HALF_UP))


def pair(node):
    if node is None or node.get("type") != "float2":
        return None
    m = PAIR.fullmatch(node.get("value", ""))
    if not m:
        return None
    lo, hi = D(m[2]), D(m[4])
    return (m, lo, hi) if 0 <= lo <= hi <= 1000000 else None


def write_value(doc, node, old, new, legacy=False):
    if new == old:
        return
    s = f"{new:.6f}"
    if legacy:
        s = s.rstrip("0").rstrip(".")
    doc.change(node, s)


def write_pair(doc, node, shape, factor):
    m, oldlo, oldhi = shape
    lo, hi = six(oldlo * factor, oldlo > 0), six(oldhi * factor, oldhi > 0)
    if (lo, hi) != (oldlo, oldhi):
        doc.change(node, f"{m[1]}{lo:.6f}{m[3]}{hi:.6f}{m[5]}")
    return (lo + hi) / 2


def particle(doc, cfg):
    native = list(doc.root.iter("ParticleData"))
    candidates = native or ([doc.root] if doc.root.find("Spawn") is not None else [])
    before = after = D(0)
    for e in candidates:
        amount, interval = e.find("Spawn/Amount"), e.find("Spawn/Interval")
        lifetime = e.find("Spawn/LifeTime") if native else e.find("LifeTime")
        a, i = scalar(amount), scalar(interval)
        span = pair(lifetime) if native else None
        legacy_life = scalar(lifetime) if not native else None
        if not (a and i and (span or legacy_life)):
            continue
        factor = D(str(cfg["amount"]))
        is_int = not native or amount.get("type") in ("int32", "uint32")
        if is_int and a != a.to_integral_value():
            continue
        newa = (
            min(a, max(D(1), (a * factor).quantize(D(1), rounding=ROUND_HALF_UP)))
            if is_int
            else min(a, max(D(".25"), six(a * factor)))
        )
        newi = six(i * D(str(cfg["interval"])))
        f = D(str(cfg["lifetime"]))
        if span:
            oldl = (span[1] + span[2]) / 2
            newl = write_pair(doc, lifetime, span, f)
        else:
            oldl = legacy_life
            newl = six(oldl * f)
            write_value(doc, lifetime, oldl, newl, legacy=True)
        write_value(doc, amount, a, newa, legacy=is_int)
        write_value(doc, interval, i, newi, legacy=not native)
        diffuse = e.find("Material/DiffuseFactor")
        d = scalar(diffuse)
        if d is not None and d > 4:
            above = d - 4
            compressed = 4 + above / (1 + D(str(cfg["highlightKnee"])) * above)
            write_value(doc, diffuse, d, six(compressed))
        before += a * oldl / i
        after += newa * newl / newi
    return [float(before), float(after)]


def tune_trail(doc, cfg):
    for n in doc.root.iter("LevelInterpolants"):
        v = scalar(n)
        if v and v == v.to_integral_value():
            new = min(D(32), max(D(1), v * D(str(cfg["trail"]))))
            write_value(doc, n, v, new.quantize(D(1), rounding=ROUND_HALF_UP), legacy=True)


def tune_zoom_blur(doc, cfg):
    for e in doc.root.iter("ZoomBlurData"):
        n = e.find("Amount")
        shape = pair(n)
        if shape and shape[1] > 0:
            write_pair(doc, n, shape, D(str(cfg["blur"])))


def tune(raw, name, cfg):
    doc = XmlSource(raw, True)
    suffix = PurePosixPath(name.casefold()).suffix
    budget = [0.0, 0.0]
    if suffix == ".particleinfo2":
        budget = particle(doc, cfg)
    elif suffix == ".trailinfo":
        tune_trail(doc, cfg)
    elif suffix == ".zoomblurinfo":
        tune_zoom_blur(doc, cfg)
    return doc.finish(), budget


# Mask comments and string contents without changing offsets. Only patch the named diffuse sampler.
MASK = re.compile(r'//[^\r\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
SAMPLER = re.compile(
    r"\bsampler\s+SamplerDiffuse\s*:\s*register\s*\(\s*(?:s\s*\[\s*0\s*\]|s0)\s*\)"
    r"\s*=\s*sampler_state\s*\{([^{}]*)\}\s*;",
    re.S,
)


def shader_text(raw):
    encoding = "utf-16-le" if raw.startswith(b"\xff\xfe") else "latin-1"
    s = raw.decode(encoding)
    masked = MASK.sub(lambda m: re.sub(r"[^\r\n]", " ", m[0]), s)
    return s, masked, encoding


def shader(raw, name, cfg):
    expected = name.casefold().removeprefix("applemain/") == "shaders/code/particlepixelvariable.ascp"
    if not cfg["linearMip"] or not expected:
        return raw
    text, scan, encoding = shader_text(raw)
    blocks = list(SAMPLER.finditer(scan))
    if len(blocks) != 1:
        return raw
    block = blocks[0]
    if any(
        len(re.findall(r"\b" + f + r"\s*=\s*Linear\s*;", block[1])) != 1 for f in ("MinFilter", "MagFilter")
    ):
        return raw
    if not re.search(r"\bSRGBTexture\s*=\s*1\s*;", block[1]):
        return raw
    matches = list(re.finditer(r"\bMipFilter\s*=\s*(\w+)\s*;", block[1]))
    if len(matches) != 1 or matches[0][1] != "Point":
        return raw
    lo, hi = matches[0].span(1)
    lo += block.start(1)
    hi += block.start(1)
    return (text[:lo] + "Linear" + text[hi:]).encode(encoding)


def shader_audit(raw):
    _, s, _ = shader_text(raw)
    return {
        "sha256": digest(raw),
        "mip_point": len(re.findall(r"\bMipFilter\s*=\s*Point\b", s)),
        "mip_linear": len(re.findall(r"\bMipFilter\s*=\s*Linear\b", s)),
        "texture_call_tokens": len(re.findall(r"\btex(?:2D|CUBE|3D)(?:proj|lod|bias)?\s*\(", s, re.I)),
        "matrix_palettes": [int(m) for m in re.findall(r"\bfloat4x3\s+\w+\s*\[\s*(\d+)\s*\]", s)],
        "compile_profiles": sorted({v.lower() for v in re.findall(r"\b(?:ps|vs)_[123]_[0-9]\b", s, re.I)}),
        "gpu_or_fxc_measured": False,
    }


def collect_asset_references(doc, name, p, index, refs, fields, roots, unresolved_by_origin):
    for n in doc.root.iter():
        if n.tag in TRACK:
            fields[n.tag] += 1
        if MARKER.search(n.tag):
            roots.add(name)
        for attr, v in n.attrib.items():
            r = v.replace("\\", "/").strip().casefold()
            # Labels/flags describe mechanical semantics; references to warning assets
            # also protect their owner, even when the owner has an innocuous basename.
            if (
                attr.casefold() in ("value", "id", "name", "type")
                and MARKER.search(r)
                and PurePosixPath(r).suffix not in {".dds", ".cur"}
            ):
                roots.add(name)
            if PurePosixPath(r).suffix not in FORMATS:
                continue
            hit = set().union(*(index[k] for k in alias_keys(r)))
            if not r.startswith("/"):
                hit.update(index[(p.parent / r).as_posix()])
            if hit:
                refs[name].update(hit)
            else:
                unresolved_by_origin[name].add(r)


def protect_reachable_assets(roots, unresolved_by_origin, refs, seen, unreadable, opaque):
    protected, queue = set(roots), sorted(roots)
    missing = set()
    while queue:
        n = queue.pop()
        missing.update((n, r) for r in unresolved_by_origin[n])
        for ref in refs[n] - protected:
            protected.add(ref)
            queue.append(ref)
    can_change = seen == CONTROL and not missing and not (protected & unreadable.keys()) and not opaque
    return can_change, protected, missing


def inventory(src):
    index, refs, fields = defaultdict(set), defaultdict(set), Counter()
    roots, seen, unreadable = set(), set(), {}
    shaders, unresolved_by_origin = {}, defaultdict(set)
    for name, _ in src.items.values():
        for a in alias_keys(name):
            index[a].add(name)
    for name, _ in src.items.values():
        p = PurePosixPath(name.casefold())
        if p.name in CONTROL or MARKER.search(name):
            roots.add(name)
        try:
            raw = src.read(name)
            if p.suffix in (".fx", ".ascp"):
                shaders[name] = shader_audit(raw)
                continue
            doc = XmlSource(raw)
        except (OSError, ValueError, UnicodeError, ExpatError) as e:
            unreadable[name] = str(e)
            continue
        if p.name in CONTROL:
            seen.add(p.name)
        collect_asset_references(doc, name, p, index, refs, fields, roots, unresolved_by_origin)
    can_change, protected, missing = protect_reachable_assets(
        roots, unresolved_by_origin, refs, seen, unreadable, src.meta["opaque"]
    )
    audit = {
        "inventory": src.meta,
        "files_seen": len(src.items),
        "parsed_fields": dict(fields),
        "read_errors": dict(sorted(unreadable.items())),
        "protected_nodes": len(protected),
        "unresolved_refs": len(missing),
        "unresolved_protected_effect_refs": sorted(missing),
        "unresolved_nonprotected_effect_refs": sum(
            len(r) for n, r in unresolved_by_origin.items() if n not in protected
        ),
        "missing_control_tables": sorted(CONTROL - seen),
        "shaders": shaders,
    }
    return can_change, protected, unreadable, audit


def candidate(name):
    try:
        legal(name)
    except ValueError:
        return False
    p = PurePosixPath(name.casefold())
    return (
        p.suffix in {".particleinfo2", ".trailinfo", ".zoomblurinfo"}
        or name.casefold().removeprefix("applemain/") == "shaders/code/particlepixelvariable.ascp"
    )


def scan(src):
    can_change, protected, unreadable, report = inventory(src)
    if not can_change:
        raise ValueError("incomplete warning context: inspect build audit before approving candidates")
    result = {}
    for n, _ in sorted(src.items.values()):
        if n not in protected and n not in unreadable and candidate(n):
            raw = src.read(n)
            if PurePosixPath(n.casefold()).suffix in EFFECT_REFS and not raw.startswith(b"\xff\xfe"):
                continue
            result[n] = digest(raw)
    return result


def compile_at(src, approvals, preset, cfg):
    if not isinstance(approvals, dict):
        raise ValueError("approval JSON must be a mapping of path to SHA-256")
    can_change, protected, unreadable, report = inventory(src)
    edits, reasons, shader_changes = {}, Counter(), {}
    old = new = 0.0
    for n, h in sorted(approvals.items()):
        k = key(n).casefold()
        if not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h):
            raise ValueError("not a lowercase SHA-256: " + n)
        if k not in src.items:
            reasons["missing"] += 1
            continue
        if n != src.items[k][0]:
            raise ValueError("use the canonical path spelling: " + n)
        if n in protected:
            reasons["protected"] += 1
            continue
        if not candidate(n) or n in unreadable:
            reasons["not_editable"] += 1
            continue
        raw = src.read(n)
        if digest(raw) != h:
            raise ValueError("mismatching cosmetic source digest: " + n)
        if not can_change:
            reasons["incomplete_safety_context"] += 1
            continue
        if PurePosixPath(n.casefold()).suffix in EFFECT_REFS:
            if not raw.startswith(b"\xff\xfe"):
                reasons["unknown_asset_encoding"] += 1
                continue
            out, estimate = tune(raw, n, cfg)
            old += estimate[0]
            new += estimate[1]
        else:
            out = shader(raw, n, cfg)
            shader_changes[n] = {
                "match": out != raw,
                "before": shader_audit(raw),
                "after": shader_audit(out),
            }
        if out != raw:
            edits[n] = (raw, out)
    report.update(
        preset=preset,
        authorization_skips=dict(reasons),
        edited=len(edits),
        shader_changes=shader_changes,
        occupancy_proxy={"before": old, "after": new, "not_gpu_measurement": True},
    )
    return edits, report


def write_candidate_scan(parser, source, out):
    if source.meta["format"] != "loose":
        parser.error("candidate scan requires a loose Resource directory")
    raw = js(scan(source))
    if out is None:
        sys.stdout.buffer.write(raw)
        return
    # Publish an intact new file, never a partially written approval candidate.
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".p6-scan-") as temporary:
        staged = Path(temporary) / out.name
        with staged.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staged, out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--scan-candidates"]:
        argv[0] = "scan-candidates"
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="operation", required=True)
    scanner = cmd.add_parser(
        "scan-candidates", help="write reviewable, source-hash-bound candidates, not approvals"
    )
    scanner.add_argument("source", type=Path)
    scanner.add_argument("--out", type=Path)
    b = cmd.add_parser("build")
    for n in ("source", "out"):
        b.add_argument(n, type=Path)
    b.add_argument(
        "--preset", choices=["ultra-clarity", "esports-144hz", "cinematic-impact"], required=True
    )
    b.add_argument("--approved-visuals", type=Path)
    for n in ("apply", "rollback"):
        a = cmd.add_parser(n)
        for k in ("resource", "bundle", "backup"):
            a.add_argument(k, type=Path)
    a = p.parse_args(argv)
    if a.operation in ("apply", "rollback"):
        print(switch(a.resource, a.bundle, a.backup, a.operation == "rollback"))
        return
    if a.out and (a.source.resolve() == a.out.resolve() or a.source.resolve() in a.out.resolve().parents):
        p.error("write outputs outside the input Resource tree")
    src = Source(a.source, select)
    try:
        if a.operation == "scan-candidates":
            write_candidate_scan(p, src, a.out)
            return
        config = Path(__file__).resolve().parents[1] / "config/p6-vfx-presets.json"
        cfg = json.loads(config.read_bytes())["presets"][a.preset]
        auth = json.loads(a.approved_visuals.read_bytes()) if a.approved_visuals else {}
        edits, result = compile_at(src, auth, a.preset, cfg)
        emit(a.out, edits, result)
        print(js({k: v for k, v in result.items() if k not in {"shaders", "shader_changes"}}).decode())
    finally:
        src.close()


if __name__ == "__main__":
    main()
