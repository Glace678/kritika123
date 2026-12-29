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
from functools import partial
from hashlib import sha256
from itertools import chain
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

from sbf4_decimal import InvalidVectorSpelling
from sbf4_source_types import action_path
from sbf4_numeric_source import SourceReview, UnresolvedSourceContract
from sbf4_schema import (
    Context, NARROW_STRING_FIELDS, SBF4_MAGIC, field_for, mirror_radius,
    number_field, parse_xml, plain_document, sbf4_hash, string_encoding, version,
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


class InvalidSourceField(ValueError):
    """A rejected element, located by its one-based index among all sibling elements."""

    def __init__(self, reason, child, ordinal, scope):
        super().__init__(str(reason))
        self.declared_type = child.get("type")
        self.parent_type = scope.parent_type
        self.vector_shape = reason.shape if isinstance(reason, InvalidVectorSpelling) else None
        self.steps = []
        self.at(scope.parent_tag, child.tag, ordinal)

    def at(self, parent, tag, ordinal):
        self.root = parent
        self.steps.append({"element": tag, "child_index": ordinal})

    def location(self):
        result = {"root": self.root, "steps": self.steps[::-1], "parent_type": self.parent_type,
                  "declared_type": self.declared_type}
        if self.vector_shape is not None:
            result["vector_shape"] = self.vector_shape
        return result


def parser_location(error):
    line, column = error.position
    return {"line_1based": line, "column_0based": column, "basis": "decoded project parser input"}


def encode_leaf(kind: str, value: str, label: str) -> bytes:
    numeric = number_field(kind, value)
    if numeric is not None:
        fmt, values = numeric
        try:
            return struct.pack("<" + fmt, *values)
        except (struct.error, OverflowError) as failure:
            raise ValueError(f"{label}: source number outside {kind} range") from failure
    encoding, terminator = string_encoding(kind)
    encoded = value.encode(encoding) + bytes(terminator)
    return struct.pack("<I", len(encoded)) + encoded


def serialize(element: ET.Element, node: Node, data: bytearray, scope: Context) -> None:
    mirrored = mirror_radius(element, scope)
    try:
        for ordinal, child in enumerate(element, 1):
            field = field_for(child, scope)
            copies = 2 if mirrored and child.tag == "Radius" and field.is_leaf() else 1
            node.add(child.tag, len(data), copies)
            if field.is_leaf():
                data.extend(encode_leaf(field.kind, field.value, child.tag))
            else:
                nested = Node()
                node.children.append(nested)
                major, minor = version(child.get("version"))
                data.extend(struct.pack("<III", sbf4_hash(field.kind), major, minor))
                serialize(child, nested, data, scope.inside(child.tag, field.kind, child.get("version", "")))
    except InvalidSourceField as error:
        error.at(scope.parent_tag, child.tag, ordinal)
        raise
    except (ValueError, OverflowError, struct.error) as error:
        raise InvalidSourceField(error, child, ordinal, scope) from error


def write_index(node: Node, data: bytearray) -> None:
    data.extend(struct.pack("<I", len(node.fields)))
    for label, (offsets, children) in node.fields.items():
        count = len(offsets)
        data.extend(struct.pack(f"<III{count}I{count}I", label, count, count, *offsets, *children))
    data.extend(struct.pack("<I", len(node.children)))
    for child in node.children:
        write_index(child, data)


def compile_xml_bytes(raw: bytes, is_action: bool = False, normalized=None) -> bytes:
    element = parse_xml(raw, normalized)
    data = bytearray(8)
    root = Node()
    serialize(element, root, data, Context(element.tag, action=is_action))
    struct.pack_into("<II", data, 0, SBF4_MAGIC, len(data))
    write_index(root, data)
    return bytes(data)


def source_identity(raw):
    return {"source_bytes": len(raw), "source_sha256": sha256(raw).hexdigest()}


def persisted_bytes(temp, expected):
    actual = temp.read_bytes()
    if actual != expected:
        raise OSError("staged SBF4 readback differs byte-for-byte from compiler output")
    return actual


def write_and_verify(path, expected, validate):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sbf4-", delete=False) as out:
            temp = Path(out.name)
            out.write(expected)
            out.flush()
            os.fsync(out.fileno())
        actual = persisted_bytes(temp, expected)
        validate(actual)
        os.replace(temp, path)
        return sha256(actual).hexdigest()
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def plain_receipt(src, root):
    row = {"path": src.relative_to(root).as_posix()}
    try:
        raw = src.read_bytes()
    except OSError as error:
        return {**row, "status": "failed", "reason": str(error), "source_read_error": type(error).__name__}
    row.update(source_identity(raw))
    try:
        plain_document(raw)
        row["status"] = "keep_plain_xml"
    except ET.ParseError as issue:
        row.update(status="failed", reason=str(issue), xml_parser_location=parser_location(issue))
    except (ValueError, SyntaxError, LookupError) as issue:
        row.update(status="failed", reason=str(issue))
    return row


def consumed_source_tree(rows):
    """Identify bytes actually processed, not an instantaneous snapshot of a live directory."""
    fields = [(row["path"], row["source_bytes"], row["source_sha256"])
              for row in rows if "source_sha256" in row]
    missing = len(rows) - len(fields)
    digest = None
    if not missing:
        canonical = json.dumps(sorted(fields), ensure_ascii=False, separators=(",", ":"))
        digest = sha256(canonical.encode("utf8")).hexdigest()
    return {"format": "relative-path,source-bytes,source-sha256/v1",
            "files": len(rows), "unreadable": missing, "sha256": digest}


def save_batch_receipt(path, rows, published, final_errors=()):
    if path is None:
        return
    totals = Counter(row["status"] for row in rows)
    report = {
        "schema": "sbf4-persisted-batch-v1",
        "scope": "Reopened flushed staging file; independent typed readback; not a power-loss or cold-disk proof.",
        "published_complete_overlay": published,
        "consumed_source_tree": consumed_source_tree(rows),
        "counts": dict(totals),
        "entries": sorted(rows, key=lambda row: row["path"]),
    }
    if final_errors:
        report["final_readback_errors"] = list(final_errors)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", newline="\n",
                                         dir=path.parent, prefix=".proof-", delete=False) as out:
            temp = Path(out.name)
            json.dump(report, out, ensure_ascii=False, separators=(",", ":"))
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.link(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_input(src: Path, dst: Path, catalog=None):
    resolved = src.resolve()
    if resolved == dst.resolve() or (dst.exists() and src.samefile(dst)):
        raise ValueError("source and output must be distinct")
    return src.read_bytes(), action_path(src, catalog)


def compile_input(raw, dst, is_action, identity):
    from sbf4_roundtrip_verify import verify_bytes
    normalized = Counter()
    binary = compile_xml_bytes(raw, is_action=is_action, normalized=normalized)

    review = SourceReview()

    def verify(actual):
        verify_bytes(raw, actual, is_action=is_action, source_review=review)
        if review:
            raise UnresolvedSourceContract(review)

    checksum = write_and_verify(dst, binary, verify)
    result = {
        **identity, "status": "persisted_readback", "binary_bytes": len(binary), "binary_sha256": checksum,
        "markup_normalizations": dict(normalized),
    }
    if review.normalizations:
        result["numeric_normalizations"] = dict(review.normalizations)
    if review.type_normalizations:
        result["source_type_normalizations"] = dict(review.type_normalizations)
    return result


def compile_proof(src: Path, dst: Path) -> dict:
    raw, is_action = read_input(src, dst)
    return compile_input(raw, dst, is_action, source_identity(raw))


def compile_file(src: Path, dst: Path) -> tuple[int, int]:
    proof = compile_proof(src, dst)
    return proof["source_bytes"], proof["binary_bytes"]


def distinct_roots(source: Path, destination: Path) -> tuple[Path, Path]:
    source, destination = source.resolve(), destination.resolve()
    if not source.is_dir():
        raise ValueError(f"source database directory not found: {source}")
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("source and output directories must be disjoint")
    return source, destination


def xml_paths(source: Path) -> list[Path]:
    return sorted(path for path in source.rglob("*") if path.suffix.casefold() == ".xml" and path.is_file())


def must_keep_xml(relative: Path) -> bool:
    return relative.as_posix().casefold() in KEEP_XML


def batch_inputs(source: Path, destination: Path, complete: bool = False):
    source, destination = distinct_roots(source, destination)
    return selected_inputs(source, destination, complete, xml_paths(source))


def selected_inputs(source, destination, complete, sources):
    result = []
    for path in sources:
        relative = path.relative_to(source)
        output = destination / relative
        if must_keep_xml(relative):
            if output.exists():
                raise ValueError(f"plain XML must remain active; move the previous override: {relative}")
            continue
        if complete or relative.parts[0].casefold() == "action" or path.stat().st_size >= 32768:
            # Hot overlays may already contain Windows junctions or other aliases.
            # Validate all selected destinations once before starting workers.
            if not complete and output.resolve() != output:
                raise ValueError(f"batch output path is redirected: {relative}")
            result.append((path, output))
    return result


def compile_job(paths, *, catalog=None):
    src, dst = paths
    try:
        raw, is_action = read_input(src, dst, catalog)
    except (OSError, ValueError) as issue:
        return {"status": "failed", "reason": str(issue), "source_read_error": type(issue).__name__}
    identity = source_identity(raw)
    try:
        return compile_input(raw, dst, is_action, identity)
    except UnresolvedSourceContract as error:
        result = {**identity, "status": "failed", "reason": str(error), "source_contract": error.issues,
                  "source_field_examples": error.examples}
        if error.type_normalizations:
            result["source_type_normalizations"] = error.type_normalizations
        return result
    except InvalidSourceField as error:
        return {**identity, "status": "failed", "reason": str(error), "source_field_location": error.location()}
    except ET.ParseError as error:
        return {**identity, "status": "failed", "reason": str(error),
                "xml_parser_location": parser_location(error)}
    except (OSError, ValueError, OverflowError, struct.error, RecursionError) as error:
        return {**identity, "status": "failed", "reason": str(error)}


def full_receipt_root(source, destination, target):
    if target is None:
        return None
    target = target.resolve()
    if target.exists() or not target.parent.is_dir():
        raise ValueError("supply a new receipt file inside an existing directory")
    if any(root == target or root in target.parents for root in (source, destination)):
        raise ValueError("receipt must be separate from the source and overlay")
    return target


def generation_difference(first, checked):
    path = checked["path"]
    if first is None:
        return f"source appeared after staging: {path}"
    if first["source_sha256"] != checked["source_sha256"]:
        return f"source bytes changed after staging: {path}"
    if first.get("binary_sha256") != checked.get("output_sha256"):
        return f"staged output bytes changed before publication: {path}"
    return None


def staged_generation_errors(staged_rows, readback):
    """A representation-equivalent edit is still a different source generation."""
    staged = {row["path"]: row for row in staged_rows}
    errors = []
    checked_files = chain.from_iterable(group["files"] for group in readback["directories"].values())
    for checked in checked_files:
        mismatch = generation_difference(staged.pop(checked["path"], None), checked)
        if mismatch:
            errors.append(mismatch)
    errors.extend(f"source disappeared after staging: {path}" for path in sorted(staged))
    return errors


def run_batch(source: Path, destination: Path, workers: int, complete: bool = False, receipt=None) -> int:
    source, destination = distinct_roots(source, destination)
    sources = xml_paths(source)
    jobs = selected_inputs(source, destination, complete, sources)
    if not complete:
        return run_jobs(jobs, workers, root=source)
    from sbf4_roundtrip_verify import verify_tree
    if destination.exists():
        raise ValueError("full XML mode requires a new, separate overlay directory")
    receipt = full_receipt_root(source, destination, receipt)
    plain = [p for p in sources if must_keep_xml(p.relative_to(source))]
    rows = [plain_receipt(p, source) for p in plain]
    bad_plain = any(row["status"] == "failed" for row in rows)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".sbf4-batch-") as work:
        staged = Path(work)
        staging_jobs = [(xml, staged / out.relative_to(destination)) for xml, out in jobs]
        failed = run_jobs(staging_jobs, workers, root=source, rows=rows)
        if failed or bad_plain:
            save_batch_receipt(receipt, rows, False)
            print("No full overlay published: a file failed to compile.", file=sys.stderr)
            return 1
        report = verify_tree(source, staged)
        print(f"SBF4 independent readback: {report['verified']} verified, {report['plain_xml']} plain XML")
        if not report["errors"]:
            report["errors"].extend(staged_generation_errors(rows, report))
        if report["errors"]:
            for error in report["errors"]:
                print(error, file=sys.stderr)
            save_batch_receipt(receipt, rows, False, report["errors"])
            print("No full overlay published: readback failed.", file=sys.stderr)
            return 1
        if destination.exists():
            raise ValueError("overlay destination appeared during staging")
        os.replace(staged, destination)
    save_batch_receipt(receipt, rows, True)
    return 0


def run_jobs(jobs, workers: int, root=None, rows=None) -> int:
    ok = fail = raw_bytes = result_bytes = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        worker = partial(compile_job, catalog=root)
        for (src, _), record in zip(jobs, pool.map(worker, jobs, chunksize=2)):
            if record["status"] == "failed":
                print(f"{src}: {record['reason']}", file=sys.stderr)
                fail += 1
            else:
                ok += 1
                raw_bytes += record["source_bytes"]
                result_bytes += record["binary_bytes"]
            if rows is not None:
                record["path"] = src.relative_to(root).as_posix()
                rows.append(record)
    print(f"Batch SBF4: ok={ok}, errors={fail}, {raw_bytes} -> {result_bytes} bytes")
    return int(fail != 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--all-xml", action="store_true", help="verify all eligible XML in a fresh overlay")
    parser.add_argument("--receipt", type=Path,
                        help="new private per-file persisted readback manifest (full batch)")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=2)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()
    if bool(args.source) != bool(args.destination):
        parser.error("supply both source and destination")
    if args.all_xml and (not args.batch or args.source is None):
        parser.error("--all-xml requires --batch and explicit source and destination")
    if args.receipt and not args.all_xml:
        parser.error("--receipt requires an explicit --batch --all-xml run")
    game = Path(__file__).resolve().parents[2]
    try:
        if args.batch:
            source = args.source or game / "Resource/Common/Database"
            destination = args.destination or game / "kritika_test/fast_overlay_turbo/Database"
            return run_batch(source, destination, args.jobs, complete=args.all_xml, receipt=args.receipt)
        if args.source is None:
            parser.error("supply source and destination XML paths")
        size, compiled = compile_file(args.source, args.destination)
    except (OSError, ValueError, OverflowError, struct.error, ET.ParseError, RecursionError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Compiled {args.source.name}: {size:,} -> {compiled:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
