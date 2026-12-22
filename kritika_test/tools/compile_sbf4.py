# 【模块职责】把本地 Database 明文 XML 编译成 SBF4，不改原文件。
# 【上游入口与下游输出】旧 CLI 保留单文件与热资源批处理；全库模式输出独立覆盖目录。
# 【线程模型与不变量】最多两个工作进程；先读后写，单文件原子替换。
# 【安全修改指南】全库必须通过独立回读与 W07，禁止为编译率放宽未知字段。
#!/usr/bin/env python3
"""Compile owner-supplied XML into the established Structured Binary v4 format."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import os
from pathlib import Path
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

from sbf4_schema import (
    Context, NARROW_STRING_FIELDS, SBF4_MAGIC, field_for, mirror_radius,
    number_field, parse_xml, sbf4_hash, string_encoding, version,
)

# These top-level XML manifests have direct XML readers; the old layout remains active.
# StageList is loaded by UniversalStageCatalog/StageReferences in the server source.
KEEP_XML = {
    "dblist.xml", "dropruleinfos.xml", "actionlist.xml", "stagelist.xml",
    "actioncommandlist.xml", "overridecommandlist.xml", "itemlist.xml", "questlist.xml",
}


class Node:
    __slots__ = ("fields", "children")

    def __init__(self):
        self.fields: dict[int, tuple[list[int], list[int]]] = {}
        self.children: list[Node] = []

    def add(self, label: str, offset: int, copies: int = 1) -> None:
        offsets, children = self.fields.setdefault(sbf4_hash(label), ([], []))
        offsets.extend([offset] * copies)
        children.extend([len(self.children)] * copies)


def encode_leaf(kind: str, value: str) -> bytes:
    numeric = number_field(kind, value)
    if numeric is not None:
        fmt, values = numeric
        return struct.pack("<" + fmt, *values)
    encoding, terminator = string_encoding(kind)
    encoded = value.encode(encoding) + bytes(terminator)
    return struct.pack("<I", len(encoded)) + encoded


def serialize(element: ET.Element, node: Node, data: bytearray, scope: Context) -> None:
    mirrored = mirror_radius(element, scope)
    for child in element:
        field = field_for(child, scope)
        copies = 2 if mirrored and child.tag == "Radius" and field.is_leaf() else 1
        node.add(child.tag, len(data), copies)
        if field.is_leaf():
            data.extend(encode_leaf(field.kind, field.value))
        else:
            nested = Node()
            node.children.append(nested)
            major, minor = version(child.get("version"))
            data.extend(struct.pack("<III", sbf4_hash(field.kind), major, minor))
            serialize(child, nested, data, scope.inside(child.tag, field.kind))


def write_index(node: Node, data: bytearray) -> None:
    data.extend(struct.pack("<I", len(node.fields)))
    for label, (offsets, children) in node.fields.items():
        count = len(offsets)
        data.extend(struct.pack(f"<III{count}I{count}I", label, count, count, *offsets, *children))
    data.extend(struct.pack("<I", len(node.children)))
    for child in node.children:
        write_index(child, data)


def compile_xml_bytes(raw: bytes, is_action: bool = False) -> bytes:
    element = parse_xml(raw)
    data = bytearray(8)
    root = Node()
    serialize(element, root, data, Context(element.tag, action=is_action))
    struct.pack_into("<II", data, 0, SBF4_MAGIC, len(data))
    write_index(root, data)
    return bytes(data)


def action_path(path: Path) -> bool:
    return any(part.casefold() == "action" for part in path.parts)


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sbf4-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def compile_file(src: Path, dst: Path, strict_source=False) -> tuple[int, int]:
    """Compile first, then atomically replace a distinct destination file."""
    if src.resolve() == dst.resolve() or (dst.exists() and src.samefile(dst)):
        raise ValueError("source and output must be distinct")
    from sbf4_roundtrip_verify import verify_bytes
    raw = src.read_bytes()
    is_action = action_path(src.resolve())
    binary = compile_xml_bytes(raw, is_action=is_action)
    review = Counter() if strict_source else None
    verify_bytes(raw, binary, is_action=is_action, source_review=review)
    if review:
        raise ValueError(f"numeric source needs native evidence: {dict(sorted(review.items()))}")
    atomic_write(dst, binary)
    return len(raw), len(binary)


def distinct_roots(source: Path, destination: Path) -> tuple[Path, Path]:
    source, destination = source.resolve(), destination.resolve()
    if not source.is_dir():
        raise ValueError(f"source database directory not found: {source}")
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("source and output directories must be disjoint")
    return source, destination


def xml_paths(source: Path) -> list[Path]:
    return sorted(path for path in source.rglob("*") if path.is_file() and path.suffix.casefold() == ".xml")


def must_keep_xml(relative: Path) -> bool:
    return relative.as_posix().casefold() in KEEP_XML


def batch_inputs(source: Path, destination: Path, complete: bool = False):
    source, destination = distinct_roots(source, destination)
    result = []
    for path in xml_paths(source):
        relative = path.relative_to(source)
        output = destination / relative
        if must_keep_xml(relative):
            if output.exists():
                raise ValueError(f"plain XML must remain active; move the previous override: {relative}")
            continue
        if complete or relative.parts[0].casefold() == "action" or path.stat().st_size >= 32768:
            result.append((path, output))
    return result


def compile_job(paths):
    src, dst, strict_source = paths
    try:
        size, compiled = compile_file(src, dst, strict_source)
        return size, compiled, None
    except (OSError, ValueError, OverflowError, struct.error, ET.ParseError) as error:
        return 0, 0, f"{src}: {error}"


def run_batch(source: Path, destination: Path, workers: int, complete: bool = False) -> int:
    jobs = batch_inputs(source, destination, complete)
    if not complete:
        return run_jobs(jobs, workers)
    from sbf4_roundtrip_verify import verify_tree
    _, destination = distinct_roots(source, destination)
    if destination.exists():
        raise ValueError("full XML mode requires a new, separate overlay directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".sbf4-batch-") as work:
        staged = Path(work)
        staging_jobs = [(xml, staged / out.relative_to(destination)) for xml, out in jobs]
        if run_jobs(staging_jobs, workers, strict_source=True):
            print("No full overlay published: a file failed to compile.", file=sys.stderr)
            return 1
        report = verify_tree(source, staged)
        print(f"SBF4 independent readback: {report['verified']} verified, {report['plain_xml']} plain XML")
        if report["errors"]:
            for error in report["errors"]:
                print(error, file=sys.stderr)
            print("No full overlay published: readback failed.", file=sys.stderr)
            return 1
        if destination.exists():
            raise ValueError("overlay destination appeared during staging")
        os.replace(staged, destination)
    return 0


def run_jobs(jobs, workers: int, strict_source=False) -> int:
    requests = ((src, dst, strict_source) for src, dst in jobs)
    ok = fail = raw_bytes = result_bytes = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for size, compiled, error in pool.map(compile_job, requests, chunksize=2):
            if error:
                print(error, file=sys.stderr)
                fail += 1
            else:
                ok += 1
                raw_bytes += size
                result_bytes += compiled
    print(f"Batch SBF4: ok={ok}, errors={fail}, {raw_bytes} -> {result_bytes} bytes")
    return int(fail != 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--all-xml", action="store_true", help="verify all eligible XML in a fresh overlay")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=2)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()
    if bool(args.source) != bool(args.destination):
        parser.error("supply both source and destination")
    if args.all_xml and (not args.batch or args.source is None):
        parser.error("--all-xml requires --batch and explicit source and destination")
    game = Path(__file__).resolve().parents[2]
    try:
        if args.batch:
            source = args.source or game / "Resource/Common/Database"
            destination = args.destination or game / "kritika_test/fast_overlay_turbo/Database"
            return run_batch(source, destination, args.jobs, complete=args.all_xml)
        if args.source is None:
            parser.error("supply source and destination XML paths")
        size, compiled = compile_file(args.source, args.destination)
    except (OSError, ValueError, OverflowError, struct.error, ET.ParseError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Compiled {args.source.name}: {size:,} -> {compiled:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
