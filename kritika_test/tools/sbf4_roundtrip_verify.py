# 【模块职责】逐字段回读 SBF4，对照明文 XML 的实际顺序、字节范围和类型。
# 【上游入口与下游输出】单文件/目录验证输出结构证据与 SHA-256，不输出商业字段内容。
# 【线程模型与不变量】索引和载荷各有独立受限游标；所有字段、偏移、记录和字节都须消耗完。
# 【安全修改指南】不得用重新编译替代独立读取；原生游戏语义仍需 Windows W07 复验。
from __future__ import annotations

import argparse
from contextlib import contextmanager
import mmap
import os
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from struct import Struct, error as StructError
import sys
import xml.etree.ElementTree as ET

from compile_sbf4 import (
    action_path, contained_source, distinct_roots, must_keep_xml, unredirected_output, xml_paths,
)
from sbf4_manifest import publish_new_json
from sbf4_numeric_source import SourceReview, numeric_issue, opaque_class_palette_rgb
from sbf4_xml_physical import validate_plain_document
from sbf4_schema import (
    CLASS_PALETTE, Context, SBF4_MAGIC, field_for, finite_values, mirror_radius, number_field,
    parse_xml, plain_document, string_encoding, version,
)

U32 = Struct("<I")
PAIR = Struct("<II")
FIELD = Struct("<III")
MAX_INDEX_DEPTH = 64
BUCKET_LIMIT = 64_000_000


class InvalidSbf4(ValueError):
    pass


class Cursor:
    def __init__(self, data: bytes, start: int, end: int):
        self.data = data
        self.offset = start
        self.end = end

    def take(self, count: int) -> memoryview:
        end = self.offset + count
        if count < 0 or end > self.end:
            raise InvalidSbf4(f"byte range outside section at {self.offset}")
        chunk = memoryview(self.data)[self.offset:end]
        self.offset = end
        return chunk

    def read(self, shape: Struct) -> tuple:
        start = self.offset
        end = start + shape.size
        if end > self.end:
            raise InvalidSbf4(f"byte range outside section at {start}")
        fields = shape.unpack_from(self.data, start)
        self.offset = end
        return fields

    def word(self) -> int:
        return self.read(U32)[0]

    def remaining(self) -> int:
        return self.end - self.offset

    def finish(self, label: str) -> None:
        if self.remaining():
            raise InvalidSbf4(f"unconsumed {label} bytes at {self.offset}")


@lru_cache(maxsize=8192)
def hash_name(label: str) -> int:
    total = 0
    for (unit,) in U32_HALF.iter_unpack(label.encode("utf-16-le")):
        total = (31 * total + unit % 31) % BUCKET_LIMIT
    return total


U32_HALF = Struct("<H")


def read_index_node(cursor: Cursor, payload_end: int, depth: int) -> tuple[dict, int]:
    """Read only this node; its children follow in the same order as the independent XML walk."""
    if depth > MAX_INDEX_DEPTH:
        raise InvalidSbf4(f"index nesting exceeds {MAX_INDEX_DEPTH}")
    slot_count = cursor.word()
    if slot_count > cursor.remaining() // 20:
        raise InvalidSbf4("slot count exceeds available index bytes")
    slots = {}
    for _ in range(slot_count):
        key, slot = read_slot(cursor, payload_end)
        if key in slots:
            raise InvalidSbf4("index contains duplicate key slots")
        slots[key] = slot
    children = cursor.word()
    if children > cursor.remaining() // 8:
        raise InvalidSbf4("child count exceeds available index bytes")
    return slots, children


@lru_cache(maxsize=128)
def repeated_slot_shape(count: int) -> Struct:
    return Struct(f"<{count * 2}I")


def read_slot(cursor: Cursor, payload_end: int) -> tuple[int, tuple[int, ...]]:
    key, offset_count, child_count = cursor.read(FIELD)
    if key >= BUCKET_LIMIT or offset_count != child_count or not offset_count:
        raise InvalidSbf4("invalid slot key or inconsistent occurrence counts")
    if offset_count > cursor.remaining() // 8:
        raise InvalidSbf4("occurrence count exceeds available vector bytes")
    # The wire already stores one row: all payload offsets, then all child indices.
    if offset_count == 1:
        words = cursor.read(PAIR)
        in_range = 8 <= words[0] < payload_end
    else:
        words = cursor.read(repeated_slot_shape(offset_count))
        in_range = all(8 <= words[i] < payload_end for i in range(offset_count))
    if not in_range:
        raise InvalidSbf4("index occurrence points outside the payload")
    return key, words


def single_occurrence_slots(element, slots, mirrored):
    """A one-to-one ordered set needs no per-key counters during the payload walk."""
    if mirrored or len(element) != len(slots):
        return None
    for field, (key, positions) in zip(element, slots.items()):
        if len(positions) != 2 or key != hash_name(field.tag):
            return None
    return iter(slots.values())


def check_tree(element: ET.Element, scope: Context, indexes: Cursor, payload: Cursor, review, depth=0) -> None:
    slots, children = read_index_node(indexes, payload.end, depth)
    next_child = 0
    mirrored = mirror_radius(element, scope)
    single = single_occurrence_slots(element, slots, mirrored)
    if single is None:
        consumed: dict[int, int] = {}
        names: dict[int, str] = {}
    source_review = review if isinstance(review, SourceReview) else None
    type_receipt = None if source_review is None else source_review.type_normalizations
    for ordinal, child in enumerate(element, 1):
        kind, value = field_for(child, scope, type_receipt)
        if single is None:
            key = hash_name(child.tag)
            if names.setdefault(key, child.tag) != child.tag:
                raise InvalidSbf4(f"name hash collision for {scope.parent_tag}/{child.tag}")
            copies = 2 if mirrored and value is not None and child.tag == "Radius" else 1
            consume_slot(slots, consumed, key, next_child, payload.offset, copies)
        else:
            position, child_index = next(single)
            if position != payload.offset or child_index != next_child:
                raise InvalidSbf4(f"wrong data cursor or child index at payload byte {payload.offset}")
        if value is not None:
            palette = (scope.palette_state == CLASS_PALETTE and child.tag == "item"
                       and child.get("type") == "float3" and kind == "float3")
            issue = check_leaf(payload, kind, value, review, opaque_palette=palette)
            if issue and source_review is not None:
                source_review.locate(issue, scope, child, kind, ordinal)
        else:
            if next_child >= children:
                raise InvalidSbf4("missing child index")
            check_child(indexes, payload, child, kind, scope, review, depth + 1)
            next_child += 1
    if next_child != children:
        raise InvalidSbf4("extra nested index records")
    if single is None:
        check_exhausted_slots(slots, consumed)


def consume_slot(slots: dict, consumed: dict, key: int, child: int, offset: int, copies: int) -> None:
    slot = slots.get(key, ())
    occurrence = consumed.get(key, 0)
    count = len(slot) // 2
    end = occurrence + copies
    if end > count:
        raise InvalidSbf4(f"missing index occurrence at payload byte {offset}")
    if copies == 1:
        matches = slot[occurrence] == offset and slot[count + occurrence] == child
    else:
        # Action collision Radius has two entries for the exact same payload and child.
        matches = all(slot[i] == offset and slot[count + i] == child for i in range(occurrence, end))
    if not matches:
        raise InvalidSbf4(f"wrong data cursor or child index at payload byte {offset}")
    consumed[key] = end


def check_exhausted_slots(slots: dict, consumed: dict) -> None:
    if len(slots) != len(consumed):
        raise InvalidSbf4("index key order or key count differs from XML")
    extra = False
    for (key, slot), (seen, count) in zip(slots.items(), consumed.items()):
        if key != seen:
            raise InvalidSbf4("index key order or key count differs from XML")
        if 2 * count != len(slot):
            extra = True
    if extra:
        raise InvalidSbf4("extra field occurrences in an index slot")


def check_child(
    indexes: Cursor, payload: Cursor, element: ET.Element, kind: str, scope: Context, review, depth: int
) -> None:
    expected = (hash_name(kind), *version(element.get("version")))
    if payload.read(FIELD) != expected:
        raise InvalidSbf4(f"wrong container header for {element.tag}")
    next_scope = scope.inside(element.tag, kind, element.get("version", ""))
    check_tree(element, next_scope, indexes, payload, review, depth)


@lru_cache(maxsize=32)
def numeric_shape(fmt: str) -> Struct:
    return Struct("<" + fmt)


def check_leaf(cursor: Cursor, kind: str, value: str, review, *, opaque_palette=False) -> str | None:
    numeric = number_field(kind, value)
    if numeric is None:
        check_string(cursor, kind, value)
        return
    fmt, values = numeric
    shape = numeric_shape(fmt)
    actual = cursor.read(shape)
    if not finite_values(values) or not finite_values(actual):
        raise InvalidSbf4(f"nonfinite number ending at byte {cursor.offset}")
    issue = None
    if review is not None:
        rgb = opaque_class_palette_rgb(value) if opaque_palette else None
        issue = numeric_issue(kind, value if rgb is None else rgb, actual)
        if issue:
            review[issue] += 1
        elif rgb is not None and isinstance(review, SourceReview):
            review.normalizations["native_opaque_class_palette_alpha"] += 1
    try:
        expect = shape.unpack(shape.pack(*values))
    except (StructError, OverflowError) as error:
        raise InvalidSbf4(f"source number outside {kind} range at byte {cursor.offset - shape.size}") from error
    has_float_zero = fmt[-1] in "fd" and 0.0 in actual
    if actual != expect or (has_float_zero and zero_signs(actual) != zero_signs(expect)):
        raise InvalidSbf4(f"numeric value differs at byte {cursor.offset - shape.size}")
    return issue


def zero_signs(values: tuple) -> tuple:
    return tuple(math.copysign(1, val) for val in values if isinstance(val, float) and val == 0.0)


def check_string(cursor: Cursor, kind: str, value: str) -> None:
    encoding, terminator = string_encoding(kind)
    byte_count = cursor.word()
    with cursor.take(byte_count) as raw:
        if byte_count < terminator or byte_count % terminator or any(raw[-terminator:]):
            raise InvalidSbf4(f"invalid {encoding} length or terminator at byte {cursor.offset - byte_count}")
        text = str(raw[:-terminator], encoding, "strict")
        if "\0" in text or text != value:
            raise InvalidSbf4(f"string payload differs at byte {cursor.offset - byte_count}")


def verify_bytes(xml: bytes, binary: bytes, *, is_action: bool, source_review=None) -> None:
    header = Cursor(binary, 0, len(binary))
    magic, start = header.read(PAIR)
    if magic != SBF4_MAGIC or not 8 <= start <= len(binary) - 8:
        raise InvalidSbf4("invalid envelope magic or index start")
    index_cursor = Cursor(binary, start, len(binary))
    payload = Cursor(binary, 8, start)
    alias_receipts = source_review.type_normalizations if isinstance(source_review, SourceReview) else None
    numeric_receipts = source_review.normalizations if isinstance(source_review, SourceReview) else None
    root = parse_xml(xml, type_normalizations=alias_receipts, numeric_normalizations=numeric_receipts)
    check_tree(root, Context(root.tag, action=is_action), index_cursor, payload, source_review)
    index_cursor.finish("index")
    payload.finish("payload")
    if isinstance(source_review, SourceReview) and source_review:
        source_review.trace_refused_leaves(root)


@contextmanager
def read_binary(path: Path):
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size < 1024 * 1024:
            yield stream.read()
            return
        # The independent parser reads the NTFS file directly instead of keeping a second heap copy.
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            yield mapped


def proof(source: Path, binary: Path, *, catalog=None) -> dict:
    raw = contained_source(source, catalog).read_bytes()
    is_action = action_path(source, catalog)
    with read_binary(unredirected_output(binary)) as output:
        return document_proof(raw, output, is_action)


def document_proof(raw, output, is_action) -> dict:
    issues = SourceReview()
    verify_bytes(raw, output, is_action=is_action, source_review=issues)
    if issues:
        raise InvalidSbf4(f"numeric source needs native evidence: {dict(sorted(issues.items()))}")
    result = {
        "source_bytes": len(raw),
        "output_bytes": len(output),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "output_sha256": hashlib.sha256(output).hexdigest(),
    }
    if issues.normalizations:
        result["numeric_normalizations"] = dict(issues.normalizations)
    if issues.type_normalizations:
        result["source_type_normalizations"] = dict(issues.type_normalizations)
    return result


def verify_tree(source: Path, output: Path) -> dict:
    source, output = distinct_roots(source, output)
    if not output.is_dir():
        raise ValueError(f"overlay directory not found: {output}")
    report = {"verified": 0, "plain_xml": 0, "errors": [], "directories": {}}
    expected = set()
    sources = xml_paths(source)
    if not sources:
        report["errors"].append("source database contains no XML files")
    for path in sources:
        relative = path.relative_to(source)
        directory = relative.parts[0] if len(relative.parts) > 1 else "."
        entry = report["directories"].setdefault(directory, {"verified": 0, "plain_xml": 0, "files": []})
        expected.add(relative)
        if must_keep_xml(relative):
            check_plain(path, relative, output, report, entry, source)
            continue
        check_compiled(path, relative, output, report, entry, source)
    for path in xml_paths(output):
        relative = path.relative_to(output)
        if relative not in expected:
            report["errors"].append(f"unexpected overlay XML: {relative.as_posix()}")
    return report


def check_plain(path: Path, relative: Path, output: Path, report: dict, entry: dict, catalog: Path) -> None:
    label = relative.as_posix()
    override = output / relative
    if override.exists() or override.is_symlink():
        report["errors"].append(f"plain XML must remain active: {label}")
        return
    try:
        raw = contained_source(path, catalog).read_bytes()
        validate_plain_document(raw)
    except (OSError, ET.ParseError, ValueError, LookupError) as error:
        report["errors"].append(f"{label}: invalid plain XML manifest: {error}")
        return
    digest = hashlib.sha256(raw).hexdigest()
    entry["files"].append({"path": label, "source_sha256": digest, "kind": "plain XML index"})
    entry["plain_xml"] += 1
    report["plain_xml"] += 1


def check_compiled(path: Path, relative: Path, output: Path, report: dict, entry: dict, catalog: Path) -> None:
    label = relative.as_posix()
    binary = output / relative
    if binary.is_symlink():
        report["errors"].append(f"overlay path is redirected: {label}")
        return
    try:
        details = proof(path, binary, catalog=catalog)
    except (OSError, ValueError, OverflowError, ET.ParseError) as error:
        report["errors"].append(f"{label}: {error}")
        return
    entry["files"].append({"path": label, "kind": "SBF4", **details})
    entry["verified"] += 1
    report["verified"] += 1


def main() -> int:
    p = argparse.ArgumentParser(description="Independently verify SBF4 field/index layout and SHA-256.")
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--report", type=Path)
    args = p.parse_args()
    try:
        result = verify_tree(args.source, args.output) if args.source.is_dir() else proof(args.source, args.output)
        if args.report:
            publish_new_json(args.report, result, indent=2, newline=None)
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        return int(bool(result.get("errors")))
    except (OSError, ValueError, OverflowError, ET.ParseError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
