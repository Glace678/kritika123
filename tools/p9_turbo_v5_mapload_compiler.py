#!/usr/bin/env python3
# 【模块职责】按原 SB4 文件构造只读地图依赖图，可选构建按图排序且逐字节核验的本地流式热包。
# 【上游入口与下游输出】输入未改动的 Resource 树与独立输出目录；既有调用不创建缓存。
# 【线程模型与不变量】离线单进程，不跟随符号链接；重复规范名、未知图和错误块不能进入缓存。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改依赖范围后核对未解析项、键域双射、块校验及原有 P9 调用的兼容性。
"""Read-only SB4 map dependency pre-index. Only verified, local loose assets enter the warmup list."""

import argparse, collections, json, os, re, time, struct
import sys
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET
from p9_map_water_unlocker import Map
from p9_sb4 import chunk_name_hash, parse_structured, parse_sb4_node
from p6_assets import digest, js, key
from zenith_effect_map import effect_coverage
from zenith_effect_dependencies import attest_candidates

# The map and ordinary SBF4 compiler must apply the same physical XML declaration rules.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kritika_test" / "tools"))
try:
    from sbf4_xml_physical import plain_document
finally:
    sys.path.pop(0)

TYPES = {".exportedmap", ".modelinfo", ".mesh", ".dds", ".materialinfo", ".material"}


EFFECT_TYPES = {
    ".effectinfo", ".particleinfo", ".particleinfo2", ".trailinfo", ".decalinfo",
    ".dynamiclightinfo", ".screeninfo", ".lightinfo", ".camerashakeinfo", ".zoomblurinfo", ".patternblurinfo",
}
PRIVATE_TYPES = TYPES | EFFECT_TYPES | {".meshinfo", ".meshcluster", ".bone", ".anim", ".poly", ".skybox"}
DESCRIPTORS = EFFECT_TYPES | {".modelinfo", ".meshinfo", ".materialinfo", ".material", ".poly"}


def normalized(name):
    text = name.replace("\\", "/").lstrip("/")
    if text.casefold().startswith("resource/"):
        text = text[9:]
    return key(text).casefold()


def sb4_string(raw, pos, end):
    if pos + 4 > end:
        return None
    size = struct.unpack_from("<I", raw, pos)[0]
    if not 8 <= size <= 2048 or size % 2 or pos + size + 4 > end:
        return None
    try:
        return raw[pos + 4 : pos + 4 + size].decode("utf-16le").rstrip("\0")
    except UnicodeDecodeError:
        return None


def structured_offsets(root, known=None):
    pending = [root]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        for entry in node.entries:
            if known is None or entry.name_hash in known:
                yield from entry.vec_a


def structured_strings(root, raw, end, known=None):
    for pos in structured_offsets(root, known):
        value = sb4_string(raw, pos, end)
        if value is not None:
            yield value


def resource_links(source, fields):
    """The resource root is explicit; unqualified resource references are descriptor-relative."""
    directory = PurePosixPath(normalized(source)).parent
    links = set()
    suffix = PurePosixPath(source).suffix.casefold()
    effect_resource = suffix in EFFECT_TYPES or suffix == ".poly"
    for field in fields:
        name = field.replace("\\", "/")
        if not name:
            continue
        if not effect_resource and PurePosixPath(name).suffix.lower() not in PRIVATE_TYPES:
            continue
        if len(name) > 512 or any(ord(c) < 32 for c in name):
            raise ValueError("invalid resource reference")
        if name.startswith("/") or name.casefold().startswith("resource/"):
            links.add(normalized(name))
        else:
            links.add(normalized((directory / key(name)).as_posix()))
    return links


def is_resource_document(root, source):
    if PurePosixPath(source).suffix.casefold() in EFFECT_TYPES:
        if root.tag != "allm":
            raise ValueError("unknown environment descriptor")
        return True
    return any(node.get("type") == "resource" for node in root.iter())


def polygon_dependencies(root, raw, end, source):
    known = {chunk_name_hash("TextureFilename"), chunk_name_hash("Material")}
    return resource_links(source, structured_strings(root, raw, end, known))


def plain_fields(root):
    for node in root.iter():
        yield from node.attrib.values()
        if node.text:
            yield node.text


def legacy_links(fields):
    links = set()
    for name in fields:
        if len(name) > 512 or any(ord(c) < 32 for c in name):
            continue
        if PurePosixPath(name).suffix.lower() not in TYPES:
            continue
        # Legacy descriptors contain arbitrary strings as well as resource names.
        try:
            link = normalized(name)
        except ValueError:
            continue
        links.add(link)
    return links


def dependencies(raw, source=None):
    """Follow text properties and length-prefixed strings only; never infer suffixes or filenames."""
    if raw.startswith(struct.pack("<I", 0xFE126)):
        end = parse_structured(raw).field2
        root, last = parse_sb4_node(raw, end)
        if last != len(raw) or raw[:end] + root.dump() != raw:
            raise ValueError("noncanonical SB4")
        if source and PurePosixPath(source).suffix.lower() == ".poly":
            return polygon_dependencies(root, raw, end, source)
        return legacy_links(structured_strings(root, raw, end))
    try:
        root = plain_document(raw)
    except LookupError as error:
        raise UnicodeError("unknown descriptor encoding") from error
    if source and is_resource_document(root, source):
        values = (n.get("value", "") for n in root.iter() if n.get("type") == "resource")
        return resource_links(source, values)
    return legacy_links(plain_fields(root))


def files(root, suffixes=TYPES):
    if root.is_symlink():
        raise ValueError("indirect root")
    for folder, _, names in os.walk(root, followlinks=False):
        for name in names:
            f = Path(folder) / name
            if f.suffix.casefold() in suffixes and not f.is_symlink() and f.is_file():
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


def append_emitters(view, metadata, direct, weights, plan):
    # 对象数仍按模型实例统计；已存在的环境特效另列，避免一个资源多次出现时丢失密度。
    report = effect_coverage(view)
    metadata["effects"] = report
    direct.update(report["paths"])
    weights.update(report["paths"])
    if plan:
        from zenith_effect_plan import inspected_plan
        metadata["environmentPlan"] = inspected_plan(view)


def read_scanned_source(path):
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        if before.st_size > 64 * 1024 * 1024:
            raise ValueError("input limit")
        raw = source.read(before.st_size + 1)
        after = os.fstat(source.fileno())
    original_stamp = (before.st_size, before.st_mtime_ns)
    if len(raw) != before.st_size or original_stamp != (after.st_size, after.st_mtime_ns):
        raise ValueError("source changed during dependency scan")
    return raw


def register_map(k, raw, scanner, maps, graph, weights, stream, plan, started):
    micros = None
    if scanner:
        count, micros = native(raw, scanner)
    else:
        view = Map(raw)
        count = collections.Counter(normalized(v[1]) for v in view.objects())
    elapsed = (time.perf_counter_ns() - started) / 1e6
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
    if stream:
        append_emitters(Map(raw) if scanner else view, maps[k], graph[k], weights, plan)


def build_dependency_graph(index, scanner, maps, graph, errors, weights, stream=None, plan=False):
    for k, f in sorted(index.items()):
        suffix = f.suffix.casefold()
        if suffix != ".exportedmap" and suffix not in DESCRIPTORS:
            continue
        started = time.perf_counter_ns()
        try:
            raw = read_scanned_source(f)
            if suffix == ".exportedmap":
                register_map(k, raw, scanner, maps, graph, weights, stream, plan, started)
            else:
                graph[k] = dependencies(raw, k if stream else None)
        except (OSError, ValueError, AttributeError, IndexError,
                struct.error, ET.ParseError, UnicodeError) as error:
            errors[k] = str(error)[:180]


def transitive_dependencies(root, graph):
    dependencies = set()
    pending = [root]
    while pending:
        for link in graph.get(pending.pop(), ()):
            if link in dependencies or link == root:
                continue
            dependencies.add(link)
            pending.append(link)
    return dependencies


def resolve_transitive_assets(maps, graph, index, seen):
    for k, item in maps.items():
        all_deps = transitive_dependencies(k, graph)
        item["resolved"] = sorted(x for x in all_deps if x in index)
        item["missing"] = sorted(all_deps - index.keys())
        seen.update(all_deps)


def cache_maps(out, index, paths, graph, mode):
    if not mode:
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from kritika_client_toolkit.fast_streaming.chd_pack import stage_pack
    finally:
        sys.path.pop(0)
    subset = {normalized(p): index[normalized(p)] for p in paths}
    return stage_pack(subset, graph, out / "fast_streaming", mode)


def asset_index(root, suffixes=TYPES):
    index = {}
    names = {}
    by_suffix = collections.Counter()
    for p in files(root, suffixes):
        label = p.relative_to(root).as_posix()
        k = normalized(label)
        if k in index:
            raise ValueError("ambiguous case: " + k)
        index[k] = p
        names[k] = label
        by_suffix[p.suffix.lower()] += 1
    return index, names, by_suffix


def select_hot(index, names, maps, seen, weights, stream=None):
    eligible = PRIVATE_TYPES if stream else {".dds", ".mesh", ".exportedmap", ".modelinfo"}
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
        and index[k].suffix.lower() in eligible
        and len(names[k]) <= 224
        and re.fullmatch(r"[\w /.-]+", names[k])
    ]
    paths = list(dict.fromkeys(paths))[:20000]
    return hot, paths


def build(root, out, scanner=None, stream=None, plan=False):
    if plan and not stream:
        raise ValueError("environment planning requires a verified source index")
    if out.resolve().is_relative_to(root.resolve()) or out.is_symlink():
        raise ValueError("separate output required")
    index, names, by_suffix = asset_index(root, PRIVATE_TYPES if stream else TYPES)
    maps = {}
    graph = {}
    errors = {}
    weights = collections.Counter()
    seen = collections.Counter()
    build_dependency_graph(index, scanner, maps, graph, errors, weights, stream, plan)
    resolve_transitive_assets(maps, graph, index, seen)
    if plan:
        for item in maps.values():
            if "environmentPlan" in item:
                attest_candidates(item["environmentPlan"], graph, index, errors)

    hot, paths = select_hot(index, names, maps, seen, weights, stream)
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
    # Reject every occupied output path before writing the first report or starting the cache.
    names_to_publish = ("p9_map_load_index.json", "p9_shared_assets.json", "p9_warmup_paths.txt")
    for name in names_to_publish:
        path = out / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("invalid map report output: " + name)
    if stream:
        if errors:
            raise ValueError("refusing to cache invalid map dependencies")
        report["stream"] = cache_maps(out, index, paths, graph, stream)
    for name, data in [
        ("p9_map_load_index.json", js(report)),
        ("p9_shared_assets.json", js(hot)),
        ("p9_warmup_paths.txt", ("".join(p + "\n" for p in paths)).encode("utf-8")),
    ]:
        (out / name).write_bytes(data)
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("resource", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--scanner", type=Path, help="explicit path to locally built p9_sb4_hotindex")
    ap.add_argument("--zenith-stream", choices=("stored", "lz4"), help="create verified local warmup cache")
    ap.add_argument(
        "--zenith-effects-plan", action="store_true", help="audit local effect placement; no installation"
    )
    args = ap.parse_args()
    r = build(args.resource, args.output, args.scanner, args.zenith_stream, args.zenith_effects_plan)
    print(json.dumps({k: v for k, v in r.items() if k not in ("hot", "maps")}))
    if not r["mapCount"] or any(k.endswith(".exportedmap") for k in r["unknown"]):
        raise SystemExit(2)
