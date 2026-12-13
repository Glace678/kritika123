"""Plain split GKPA 4 index + 3 data only; no decoding, no edits to an opaque index."""

import argparse
import importlib.util
from pathlib import Path
import struct
from p9_bundle import key, stage, digest
from p6_assets import js

spec = importlib.util.spec_from_file_location("gkpa", Path(__file__).with_name("inspect-alp-archive.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
ROOT = Path(__file__).resolve().parents[1]


def check(archive, header):
    meta = g.index_info(header, archive[:10], len(archive), True, limit=g.MAX_RECORDS)
    entries = {}
    for item in meta["entries"]:
        if item["kind"] != "file":
            continue
        label = key(item["label"]).casefold()
        if label in entries:
            raise ValueError("duplicate label: " + label)
        o = item["data_offset"]
        n, size = item["length_fields"]
        if o < 10 or o + n > len(archive):
            raise ValueError("invalid stored range")
        entries[label] = item
    return entries


def replace(archive, header, sources):
    index = check(archive, header)
    data = bytearray(archive)
    hdr = bytearray(header)
    for name, (original, new) in sources.items():
        name = key(name).casefold()
        entry = index[name]
        v = entry["version"]
        loc = entry["index_offset"] + (4 if not header[19] else 6)
        off = loc + (6 if v >= 4 else 5)
        a, n, size = struct.unpack_from("<3I", header, off)
        if n != size or n != len(original) or archive[a : a + n] != original:
            raise ValueError("not an exact, plain stored match: " + name)
        # Do not guess signed/CRC/compression fields. Preserve every unknown record.
        if any(header[loc:off]) or any(header[off + 12 : off + 20 + (4 if v >= 1 else 0)]):
            raise ValueError("nonzero storage metadata, use a loose overlay")
        if len(data) + len(new) >= 2**32 or not new:
            raise ValueError("archive limit")
        struct.pack_into("<3I", hdr, off, len(data), len(new), len(new))
        data.extend(new)
    verified = check(data, hdr)
    for name, (_, new) in sources.items():
        at = verified[name.casefold()]["data_offset"]
        if data[at : at + len(new)] != new:
            raise ValueError("read-back failed")
    return bytes(data), bytes(hdr)


def water(tier):
    directory = ROOT / "shaders" / "p9_water" / tier
    return {name: (directory / name).read_bytes() for name in ("Water.fx", "Wave.fx")}


def build(root, output, tier, archive=False):
    changes = {}
    for name, new in water(tier).items():
        path = "Water/" + name
        original = (root / path).read_bytes()
        for binding in (
            (
                "WorldView",
                "Projection",
                "textureTransform1",
                "textureTransform2",
                "WaterSampler1",
                "WaterSampler2",
                "RenderingPass_Map_Water",
            )
            if name == "Water.fx"
            else ("WorldViewProjection", "diffuse_tex", "RenderingPass_Map_Water")
        ):
            if not all(binding.encode() in b for b in (original, new)):
                raise ValueError("binding mismatch: " + binding)
        changes[path] = (original, new)
    if (root / "Mesh/Code").is_dir():
        from p9_toon import compile_toon

        changes.update(compile_toon(root, tier))
    if archive:
        base = (root / "Shaders.alp").read_bytes(), (root / "Shaders.alph").read_bytes()
        updated = replace(*base, changes)
        changes = {f"Shaders.{suffix}": (a, b) for suffix, a, b in zip(("alp", "alph"), base, updated)}
    return stage(output, changes)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--tier", choices=["gpu-max", "intel-eco"], required=True)
    cli.add_argument("--archive", action="store_true")
    args = cli.parse_args()
    print(len(build(args.root, args.out, args.tier, args.archive)))
