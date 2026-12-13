#!/usr/bin/env python3
"""Read-only SB4 map dependency pre-index. Only verified, local loose assets enter the warmup list."""

import argparse, collections, json, os, re, time, struct
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET
from p9_map_water_unlocker import Map
from p9_sb4 import parse_structured, parse_sb4_node
from p6_assets import digest, js, key

TYPES = {".exportedmap", ".modelinfo", ".mesh", ".dds", ".materialinfo", ".material"}


def normalized(name):
    text = name.replace("\\", "/").lstrip("/")
    if text.casefold().startswith("resource/"):
        text = text[9:]
    return key(text).casefold()


def append_sb4_string(raw, pos, end, fields):
    import struct

    if pos + 4 > end:
        return
    size = struct.unpack_from("<I", raw, pos)[0]
    if not 8 <= size <= 2048 or size % 2 or pos + size + 4 > end:
        return
    try:
        fields.append(raw[pos + 4 : pos + 4 + size].decode("utf-16le").rstrip("\0"))
    except UnicodeDecodeError:
        pass


def dependencies(raw):
    """Follow text properties and length-prefixed strings only; never infer suffixes or filenames."""
    fields = []
    if raw.lstrip().startswith(b"<") or raw.startswith((b"\xff\xfe", b"\xef\xbb\xbf")):
        root = ET.fromstring(raw)
        for node in root.iter():
            fields.extend(node.attrib.values())
            if node.text:
                fields.append(node.text)
    else:
        end = parse_structured(raw).field2
        root, last = parse_sb4_node(raw, end)
        if last != len(raw) or raw[:end] + root.dump() != raw:
            raise ValueError("noncanonical SB4")
        todo = [root]
        while todo:
            current = todo.pop()
            todo.extend(current.children)
            for field in current.entries:
                for pos in field.vec_a:
                    append_sb4_string(raw, pos, end, fields)
    links = set()
    for name in fields:
        if len(name) > 512 or any(ord(c) < 32 for c in name):
            continue
        if PurePosixPath(name).suffix.lower() in TYPES:
            try:
                links.add(normalized(name))
            except ValueError:
                pass
    return links


def files(root):
    if root.is_symlink():
        raise ValueError("indirect root")
    for folder, _, names in os.walk(root, followlinks=False):
        for name in names:
            f = Path(folder) / name
            if f.suffix.casefold() in TYPES and not f.is_symlink() and f.is_file():
                yield f


def native(raw, tool):
    import subprocess

    process = subprocess.run(
        [str(tool.resolve(strict=True))],
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
    )
    if process.returncode:
        raise ValueError("native SB4 rejection")
    lines = process.stdout.splitlines()
    micros = int(lines[0])
    count = collections.Counter()
    for line in lines[1:]:
        offset, size = map(int, line.split())
        if offset < 8 or size < 0 or offset + size > len(raw) or size > 8192 or size % 2:
            raise ValueError("native offsets")
        name = raw[offset : offset + size].decode("utf-16le").rstrip("\0")
        count[normalized(name)] += 1
    return count, micros


def build_dependency_graph(index, scanner, maps, graph, errors, weights):
    for k, f in sorted(index.items()):
        suffix = f.suffix.casefold()
        if suffix not in {".exportedmap", ".modelinfo", ".materialinfo", ".material"}:
            continue
        t = time.perf_counter_ns()
        try:
            if f.stat().st_size > 64 * 1024 * 1024:
                raise ValueError("input limit")
            raw = f.read_bytes()
            if suffix == ".exportedmap":
                micros = None
                if scanner:
                    count, micros = native(raw, scanner)
                else:
                    view = Map(raw)
                    count = collections.Counter(normalized(v[1]) for v in view.objects())
                elapsed = (time.perf_counter_ns() - t) / 1e6
                graph[k] = set(count)
                maps[k] = dict(
                    sha256=digest(raw),
                    bytes=len(raw),
                    objects=sum(count.values()),
                    direct=dict(count),
                    roundTrip=True,
                    nativeScanUs=micros,
                    processAndReadMs=round(elapsed, 3),
                )
                weights.update(count)
            else:
                graph[k] = dependencies(raw)
        except (ValueError, AttributeError, IndexError, struct.error, ET.ParseError, UnicodeError) as e:
            errors[k] = str(e)[:180]


def resolve_transitive_assets(maps, graph, index, seen):
    for k, item in maps.items():
        all_deps = set()
        todo = [k]
        while todo:
            current = todo.pop()
            for link in graph.get(current, ()):
                if link in all_deps or link == k:
                    continue
                all_deps.add(link)
                todo.append(link)
        item["resolved"] = sorted(x for x in all_deps if x in index)
        item["missing"] = sorted(all_deps - index.keys())
        seen.update(all_deps)


def build(root, out, scanner=None):
    if out.resolve().is_relative_to(root.resolve()) or out.is_symlink():
        raise ValueError("separate output required")
    index = {}
    names = {}
    by_suffix = collections.Counter()
    for p in files(root):
        label = p.relative_to(root).as_posix()
        k = normalized(label)
        if k in index:
            raise ValueError("ambiguous case: " + k)
        index[k] = p
        names[k] = label
        by_suffix[p.suffix.lower()] += 1
    maps = {}
    graph = {}
    errors = {}
    weights = collections.Counter()
    seen = collections.Counter()
    build_dependency_graph(index, scanner, maps, graph, errors, weights)
    resolve_transitive_assets(maps, graph, index, seen)
    ranked = sorted(seen, key=lambda a: (-seen[a], -weights[a], a))
    hot = [
        dict(asset=k, maps=seen[k], occurrences=weights[k], present=k in index)
        for k in ranked
        if seen[k] >= 2
    ]
    paths = [
        names[k]
        for k in list(maps) + ranked
        if k in index
        and index[k].suffix.lower() in {".dds", ".mesh", ".exportedmap", ".modelinfo"}
        and len(names[k]) <= 224
        and re.fullmatch(r"[\w /.-]+", names[k])
    ]
    paths = list(dict.fromkeys(paths))[:20000]
    report = dict(
        version=5,
        format="FE126/SB4",
        sources=dict(by_suffix),
        mapCount=len(maps),
        maps=maps,
        objectCount=sum(m["objects"] for m in maps.values()),
        hot=hot,
        unknown=errors,
        allReferences=len(seen),
        unresolved=len(set(seen) - index.keys()),
        warmupFiles=len(paths),
    )
    out.mkdir(exist_ok=True, parents=True)
    for name, data in [
        ("p9_map_load_index.json", js(report)),
        ("p9_shared_assets.json", js(hot)),
        ("p9_warmup_paths.txt", ("".join(p + "\n" for p in paths)).encode("utf-8")),
    ]:
        path = out / name
        if path.is_symlink():
            raise ValueError("indirect output")
        path.write_bytes(data)
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("resource", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--scanner", type=Path, help="explicit path to locally built p9_sb4_hotindex")
    args = ap.parse_args()
    r = build(args.resource, args.output, args.scanner)
    print(json.dumps({k: v for k, v in r.items() if k not in ("hot", "maps")}))
    if not r["mapCount"] or any(k.endswith(".exportedmap") for k in r["unknown"]):
        raise SystemExit(2)
