"""Compile a reversible low-fill profile for explicitly benign ambient emitters.

This is a one-emitter exposure model, not a GPU timer. Scan all files, but do not
change boss effects, skill/target decals, signs, unknown templates or atlas layout.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from p9_bundle import stage

SAFE = re.compile(
    (
        "(?:BG_water_?splash_0[1-9](?:_\\d{2})?|"
        "Legendary_WaterRipple_FootPrint_\\d+[a-z]_(?:Light|"
        "Water)_\\d+[a-z])\\.particleinfo2"
    ),
    re.I,
)


def vector(value):
    out = tuple(map(float, value.strip("()").split(",")))
    if not out or not all(math.isfinite(x) for x in out):
        raise ValueError("invalid vector")
    return out


def params(data):
    root = ET.fromstring(data)
    nodes = root.findall("ParticleData")
    if root.tag != "allm" or len(nodes) != 1:
        raise ValueError("non-single emitter")
    node = nodes[0]

    def one(key):
        hits = node.findall(key)
        if len(hits) != 1 or "value" not in hits[0].attrib:
            raise ValueError(key)
        return hits[0].attrib["value"]

    interval = float(one("Spawn/Interval"))
    amount = float(one("Spawn/Amount"))
    life = vector(one("Spawn/LifeTime"))
    duration = float(one("EmitterLifeTime"))
    if not (
        0.00001 <= interval <= 5 and 0 <= duration < 600 and 1 <= amount <= 10000 and amount.is_integer()
    ):
        raise ValueError("unknown emission law")
    if len(life) != 2 or not 0 < min(life) <= max(life) <= 300:
        raise ValueError("unknown particle lifetime")
    scales = [vector(item.attrib["value"]) for item in node.findall("ParticleScale/item")]
    if not scales or any(len(s) != 3 for s in scales):
        raise ValueError("unknown scale")
    # Relative unoccluded quad area proxy. Scale keys, material and other fields never change.
    area = sum(abs(x * y) for x, y, _ in scales) / len(scales)
    if area <= 0:
        raise ValueError("empty scale")
    return dict(interval=interval, amount=int(amount), seconds=duration, lifetime=sum(life) / 2, area=area)


def exposure(p, pixels=128):
    # Integrated particle-pixels per second at the same reference projection.
    return p["amount"] / p["interval"] * p["lifetime"] * p["area"] * pixels**2


def budget(data, ratio=0.30):
    if not data.startswith(b"\xff\xfe") or data.count(b"\xff\xfe") != 1:
        raise ValueError("requires original UTF-16LE")
    text = data[2:].decode("utf-16le")
    if "<!" in text:
        raise ValueError("unexpected markup")
    src = params(data)
    target = src["amount"] * ratio
    amount = max(1, int(target))
    # 1-particle ambient bursts can only be sparsified by increasing cadence.
    interval = src["interval"] if target >= 1 else src["interval"] / target
    if interval > src["interval"] and src["seconds"] < interval * 3:
        raise ValueError("short burst must not be delayed")
    for field, value in [("Amount", amount), ("Interval", interval)]:
        key = re.compile(r"(<" + field + r'\s+type="float"\s+value=")[^"]+(" */>)')
        text, n = key.subn(lambda m: m[1] + format(value, ".6f") + m[2], text)
        if n != 1:
            raise ValueError("unexpected field: " + field)
    edited = b"\xff\xfe" + text.encode("utf-16le")
    dst = params(edited)
    if not exposure(dst) <= exposure(src) * 0.35:
        raise ValueError("outside low-fill budget")
    return edited, src, dst


def compile_budget(root, out, tier):
    root = Path(root).resolve()
    folder = root / "AppleMain" / "Effect" / "particle2"
    skipped, changes, rows = Counter(), {}, []
    if not folder.is_dir() or folder.resolve().is_relative_to(root) is False:
        raise ValueError("select the directory containing AppleMain/Effect/particle2")
    for f in sorted(folder.rglob("*")):
        if f.suffix.lower() != ".particleinfo2":
            continue
        if f.parent != folder or not SAFE.fullmatch(f.name) or f.is_symlink() or f.stat().st_size > 1 << 20:
            skipped["not approved ambient"] += 1
            continue
        raw = f.read_bytes()
        try:
            new, src, dst = budget(raw, 0.30 if tier == "legacy" else 0.25)
        except (KeyError, ValueError, ET.ParseError) as error:
            skipped[str(error)] += 1
            continue
        rel = f.relative_to(root).as_posix()
        changes[rel] = (raw, new)
        rows.append(
            dict(
                path=rel,
                originalSha256=sha256(raw).hexdigest(),
                before=src,
                after=dst,
                reduction=1 - exposure(dst) / exposure(src),
            )
        )
    before = sum(exposure(r["before"]) for r in rows)
    after = sum(exposure(r["after"]) for r in rows)
    if not rows:
        raise ValueError("no verified ambient emitters")
    files = stage(out, changes)
    return dict(
        tier=tier,
        filesSeen=sum(skipped.values()) + len(rows),
        eligible=len(files),
        skipped=skipped,
        source="constant projection, time-average particle pixels/sec; no GPU telemetry",
        exposureBefore=before,
        exposureAfter=after,
        reduction=1 - after / before,
        rows=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tier", choices=["legacy", "integrated"], default="legacy")
    a = parser.parse_args()
    print(json.dumps(compile_budget(a.root, a.out, a.tier), indent=2))
