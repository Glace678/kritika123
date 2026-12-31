# 【模块职责】离线 0xFE126 SBF4/SB4 独立前置边界校验器、12 类确定性 Fuzzer 与 Repro Corpus 落盘工具。
# 【上游入口与下游输出】CLI 与单测输入原始二进制或目录，输出故障分类码、JSON 摘要与可复现 Repro 报告。
# 【线程模型与不变量】纯内存只读校验与确定性 PRNG 变异，零外部依赖；不修改任何存量资产或源码文件。
# 【安全修改指南】保持 0xFE126 原版布局与 base-31 哈希语义不变；改后跑 pytest test_l192_sbf_container_fuzzer.py。
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import random
from struct import Struct, pack, pack_into
import time

SBF4_MAGIC, BUCKET_LIMIT, DEFAULT_MAX_DEPTH = 0xFE126, 64_000_000, 48
DEFAULT_MIN_INDEX_OFFSET, MAX_VECTOR_COUNT = 20, 1_000_000
NUMERIC_LEAF_SIZES = frozenset((1, 2, 4, 8, 12, 16))
U32, PAIR, FIELD, U16 = Struct("<I"), Struct("<II"), Struct("<III"), Struct("<H")

FAULT_TRUNCATED_HEADER, FAULT_BAD_MAGIC = "SBF_TRUNCATED_HEADER", "SBF_BAD_MAGIC"
FAULT_INDEX_OFFSET_OOB, FAULT_COUNT_OVERFLOW = "SBF_INDEX_OFFSET_OOB", "SBF_COUNT_OVERFLOW"
FAULT_PAYLOAD_STRLEN_OOB, FAULT_RECURSION_DEPTH = "SBF_PAYLOAD_STRLEN_OOB", "SBF_RECURSION_DEPTH"
FAULT_OVERLAPPING_OFFSETS, FAULT_TRUNCATED_TAIL = "SBF_OVERLAPPING_OFFSETS", "SBF_TRUNCATED_TAIL"
FAULT_CHILD_INDEX_OOB, FAULT_TRAILING_GARBAGE = "SBF_CHILD_INDEX_OOB", "SBF_TRAILING_GARBAGE"
FAULT_DUPLICATE_HASH, FAULT_HASH_OOB = "SBF_DUPLICATE_HASH", "SBF_HASH_OOB"

ALL_MUTATION_CLASSES: tuple[tuple[str, str], ...] = (
    ("M01_TRUNCATED_HEADER", FAULT_TRUNCATED_HEADER), ("M02_BAD_MAGIC", FAULT_BAD_MAGIC),
    ("M03_INDEX_OFFSET_OOB", FAULT_INDEX_OFFSET_OOB), ("M04_COUNT_OVERFLOW", FAULT_COUNT_OVERFLOW),
    ("M05_PAYLOAD_STRLEN_OOB", FAULT_PAYLOAD_STRLEN_OOB), ("M06_RECURSION_DEPTH", FAULT_RECURSION_DEPTH),
    ("M07_OVERLAPPING_OFFSETS", FAULT_OVERLAPPING_OFFSETS), ("M08_TRUNCATED_TAIL", FAULT_TRUNCATED_TAIL),
    ("M09_CHILD_INDEX_OOB", FAULT_CHILD_INDEX_OOB), ("M10_TRAILING_GARBAGE", FAULT_TRAILING_GARBAGE),
    ("M11_DUPLICATE_HASH", FAULT_DUPLICATE_HASH), ("M12_HASH_OOB", FAULT_HASH_OOB),
)


def sbf4_hash(name: str) -> int:
    total = 0
    for (unit,) in U16.iter_unpack(name.encode("utf-16-le")):
        total = (total * 31 + unit % 31) % BUCKET_LIMIT
    return total


HASH_RADIUS = sbf4_hash("Radius")


@dataclass(frozen=True, slots=True)
class ValidationResult:
    ok: bool
    fault_code: str = "OK"
    byte_offset: int = 0
    detail: str = ""
    node_count: int = 0
    slot_count: int = 0
    max_depth_seen: int = 0


@dataclass(frozen=True, slots=True)
class ReproRecord:
    seed: int
    case_id: int
    mutation_class: str
    expected_fault: str
    actual_result: str
    hex_dump: str
    byte_len: int
    sha256: str


@dataclass(frozen=True, slots=True)
class FuzzSummary:
    seed: int
    total_cases: int
    intercepted: int
    escapes: int
    uncaught_exceptions: int
    elapsed_seconds: float
    interception_rate: float
    fault_counts: dict[str, int]
    class_counts: dict[str, int]
    repro_files: list[str]


class _Fault(Exception):
    def __init__(self, code: str, offset: int, detail: str):
        super().__init__(detail)
        self.code, self.offset, self.detail = code, offset, detail


class _IndexReader:
    def __init__(self, data: memoryview, start: int):
        self.data, self.pos, self.end = data, start, len(data)

    def remaining(self) -> int:
        return self.end - self.pos

    def read_struct(self, shape: Struct, label: str) -> tuple[int, ...]:
        if self.pos + shape.size > self.end:
            raise _Fault(FAULT_TRUNCATED_TAIL, self.pos, f"truncated {label} in index")
        vals = shape.unpack_from(self.data, self.pos)
        self.pos += shape.size
        return vals

    def read_u32(self) -> int:
        return self.read_struct(U32, "u32")[0]

    def check_count(self, count: int, stride: int, label: str, at: int) -> None:
        if count > MAX_VECTOR_COUNT or count * stride > self.end:
            raise _Fault(FAULT_COUNT_OVERFLOW, at, f"{label}={count} overflows container")
        if count * stride > self.remaining():
            raise _Fault(FAULT_TRUNCATED_TAIL, at, f"{label}={count} truncated at EOF")

    def read_vector(self, count: int) -> tuple[int, ...]:
        byte_len = count * 4
        if self.pos + byte_len > self.end:
            raise _Fault(FAULT_TRUNCATED_TAIL, self.pos, "truncated vector in index")
        chunk = self.data[self.pos:self.pos + byte_len]
        self.pos += byte_len
        return tuple(item[0] for item in U32.iter_unpack(chunk))


def _decode_printable(raw: bytes, encoding: str) -> bool:
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        return False
    return bool(text) and "\x00" not in text and all(ch.isprintable() or ch in "\t\r\n" for ch in text)


def _looks_like_string_body(body: bytes, span: int) -> bool:
    if span not in NUMERIC_LEAF_SIZES and body.endswith(b"\x00"):
        return True
    if len(body) >= 4 and len(body) % 2 == 0 and body.endswith(b"\x00\x00") and _decode_printable(body[:-2], "utf-16-le"):
        return True
    return len(body) >= 2 and body.endswith(b"\x00") and b"\x00" not in body[:-1] and _decode_printable(body[:-1], "utf-8")


class SbfContainerValidator:
    def __init__(self, *, max_depth: int = DEFAULT_MAX_DEPTH, min_index_offset: int = DEFAULT_MIN_INDEX_OFFSET):
        self.max_depth = max_depth
        self.min_index_offset = min_index_offset

    def validate(self, raw: bytes | bytearray | memoryview) -> ValidationResult:
        view = memoryview(raw)
        try:
            index_offset = self._check_header(view)
            stats, offsets, containers = self._walk_index(view, index_offset)
            self._scan_payload_strings(view, index_offset, offsets, containers)
            return ValidationResult(True, "OK", 0, "valid 0xFE126 SBF4/SB4 container", *stats)
        except _Fault as fault:
            return ValidationResult(False, fault.code, fault.offset, fault.detail)

    def _check_header(self, view: memoryview) -> int:
        if len(view) < 8:
            raise _Fault(FAULT_TRUNCATED_HEADER, len(view), f"header requires >=8 bytes, got {len(view)}")
        magic, index_offset = PAIR.unpack_from(view, 0)
        if magic != SBF4_MAGIC:
            raise _Fault(FAULT_BAD_MAGIC, 0, f"expected magic 0x{SBF4_MAGIC:X}, got 0x{magic:X}")
        min_total = self.min_index_offset + 8
        if len(view) < min_total:
            raise _Fault(FAULT_TRUNCATED_HEADER, len(view), f"container requires >={min_total} bytes, got {len(view)}")
        if not (self.min_index_offset <= index_offset <= len(view) - 8):
            raise _Fault(FAULT_INDEX_OFFSET_OOB, 4, f"index_offset={index_offset} outside [{self.min_index_offset}, {len(view) - 8}]")
        return index_offset

    def _walk_index(self, view: memoryview, index_offset: int) -> tuple[tuple[int, int, int], list[int], set[int]]:
        reader = _IndexReader(view, index_offset)
        stack: list[tuple[int, int]] = [(0, 8)]
        seen_offsets: set[int] = set()
        container_offsets: set[int] = set()
        nodes = total_slots = max_seen = 0
        while stack:
            depth, min_off = stack.pop()
            if depth > self.max_depth:
                raise _Fault(FAULT_RECURSION_DEPTH, reader.pos, f"depth {depth} exceeds limit {self.max_depth}")
            nodes += 1
            max_seen = max(max_seen, depth)
            total_slots += self._parse_node(reader, index_offset, min_off, depth, stack, seen_offsets, container_offsets)
        if reader.remaining() > 0:
            raise _Fault(FAULT_TRAILING_GARBAGE, reader.pos, f"{reader.remaining()} trailing bytes after index")
        return (nodes, total_slots, max_seen), sorted(seen_offsets), container_offsets

    def _parse_node(
        self, reader: _IndexReader, index_offset: int, min_off: int, depth: int,
        stack: list[tuple[int, int]], seen_offsets: set[int], container_offsets: set[int],
    ) -> int:
        at = reader.pos
        slot_count = reader.read_u32()
        reader.check_count(slot_count, 20, "slot_count", at)
        node_hashes: set[int] = set()
        slot_pairs = [self._read_slot(reader, index_offset, min_off, node_hashes, seen_offsets) for _ in range(slot_count)]
        child_at = reader.pos
        child_count = reader.read_u32()
        reader.check_count(child_count, 8, "child_count", child_at)
        child_max_off = self._validate_children(slot_pairs, child_count, child_at)
        for child_idx in range(child_count - 1, -1, -1):
            c_off = child_max_off[child_idx]
            container_offsets.add(c_off)
            stack.append((depth + 1, c_off + 12))
        return slot_count

    def _read_slot(
        self, reader: _IndexReader, index_offset: int, min_off: int, node_hashes: set[int], seen_offsets: set[int],
    ) -> tuple[tuple[int, ...], tuple[int, ...], int]:
        slot_at = reader.pos
        name_hash, off_cnt, child_cnt = reader.read_struct(FIELD, "slot header")
        if name_hash >= BUCKET_LIMIT:
            raise _Fault(FAULT_HASH_OOB, slot_at, f"name_hash={name_hash} >= {BUCKET_LIMIT}")
        if name_hash in node_hashes:
            raise _Fault(FAULT_DUPLICATE_HASH, slot_at, f"duplicate name_hash={name_hash} in node")
        node_hashes.add(name_hash)
        if off_cnt == 0 or off_cnt != child_cnt:
            raise _Fault(FAULT_COUNT_OVERFLOW, slot_at + 4, f"invalid slot counts ({off_cnt}, {child_cnt})")
        reader.check_count(off_cnt, 8, "occurrence_count", slot_at + 4)
        vec_a, vec_b = reader.read_vector(off_cnt), reader.read_vector(child_cnt)
        self._check_vec_a(name_hash, vec_a, vec_b, index_offset, min_off, seen_offsets, slot_at + 12)
        return vec_a, vec_b, slot_at + 12 + off_cnt * 4

    def _check_vec_a(
        self, name_hash: int, vec_a: tuple[int, ...], vec_b: tuple[int, ...],
        index_offset: int, min_off: int, seen_offsets: set[int], at: int,
    ) -> None:
        mirrored = name_hash == HASH_RADIUS and len(vec_a) == 2 and vec_a[0] == vec_a[1] and vec_b[0] == vec_b[1]
        prev = -1
        for idx, off in enumerate(vec_a):
            if not (8 <= off < index_offset):
                raise _Fault(FAULT_INDEX_OFFSET_OOB, at + idx * 4, f"payload offset {off} outside [8, {index_offset})")
            if off < min_off:
                raise _Fault(FAULT_OVERLAPPING_OFFSETS, at + idx * 4, f"payload offset {off} precedes parent end {min_off}")
            if idx > 0 and off <= prev and not mirrored:
                raise _Fault(FAULT_OVERLAPPING_OFFSETS, at + idx * 4, f"non-increasing offset {off} <= {prev}")
            if off in seen_offsets and not (mirrored and idx == 1):
                raise _Fault(FAULT_OVERLAPPING_OFFSETS, at + idx * 4, f"duplicate payload offset {off}")
            seen_offsets.add(off)
            prev = off

    def _validate_children(
        self, slot_pairs: list[tuple[tuple[int, ...], tuple[int, ...], int]], child_count: int, child_at: int,
    ) -> dict[int, int]:
        child_max_off: dict[int, int] = {}
        for vec_a, vec_b, vec_b_at in slot_pairs:
            for idx, (off, child_idx) in enumerate(zip(vec_a, vec_b)):
                if child_idx > child_count:
                    raise _Fault(FAULT_CHILD_INDEX_OOB, vec_b_at + idx * 4, f"child index {child_idx} > {child_count}")
                if child_idx < child_count and off > child_max_off.get(child_idx, -1):
                    child_max_off[child_idx] = off
        if child_count > 0 and len(child_max_off) != child_count:
            raise _Fault(FAULT_CHILD_INDEX_OOB, child_at, f"unreferenced child indices: {len(child_max_off)}/{child_count}")
        return child_max_off

    def _scan_payload_strings(self, view: memoryview, index_offset: int, offsets: list[int], containers: set[int]) -> None:
        for idx, off in enumerate(offsets):
            if off in containers:
                continue
            next_off = offsets[idx + 1] if idx + 1 < len(offsets) else index_offset
            span = next_off - off
            if span < 5:
                continue
            declared_len = U32.unpack_from(view, off)[0]
            body = bytes(view[off + 4:next_off])
            if _looks_like_string_body(body, span) and declared_len > len(body):
                raise _Fault(FAULT_PAYLOAD_STRLEN_OOB, off, f"string length {declared_len} exceeds span body {len(body)}")

    def audit_path(self, target: Path) -> list[dict]:
        paths = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file())
        return [{"path": str(path), **asdict(self.validate(path.read_bytes()))} for path in paths]


def build_valid_skeleton(depth: int = 2) -> tuple[bytearray, dict[str, int]]:
    payload = bytearray(8)
    action_off = len(payload)
    payload.extend(pack("<III", sbf4_hash("Apple::Action"), 1, 0))
    id_off, id_raw = len(payload), b"Walk_Core\x00"
    payload.extend(pack("<I", len(id_raw)) + id_raw)
    title_off, title_raw = len(payload), "Hero".encode("utf-16-le") + b"\x00\x00"
    payload.extend(pack("<I", len(title_raw)) + title_raw)
    level_off = len(payload)
    payload.extend(pack("<I", 42))
    chain_offs: list[int] = []
    for i in range(max(0, depth - 1)):
        chain_offs.append(len(payload))
        payload.extend(pack("<III", sbf4_hash(f"Layer{i}"), 0, 0))
    index_offset = len(payload)
    pack_into("<II", payload, 0, SBF4_MAGIC, index_offset)
    root_slot_at = len(payload)
    payload.extend(pack("<IIIIIII", 1, sbf4_hash("Action"), 1, 1, action_off, 0, 1))
    has_chain = int(bool(chain_offs))
    payload.extend(pack("<I", 3 + has_chain))
    slot_id_at = len(payload)
    payload.extend(pack("<IIIII", sbf4_hash("Id"), 1, 1, id_off, 0))
    payload.extend(pack("<IIIII", sbf4_hash("Title"), 1, 1, title_off, 0))
    payload.extend(pack("<IIIII", sbf4_hash("Level"), 1, 1, level_off, 0))
    if has_chain:
        payload.extend(pack("<IIIII", sbf4_hash("Layer0"), 1, 1, chain_offs[0], 0))
    payload.extend(pack("<I", has_chain))
    for i in range(len(chain_offs)):
        has_next = int(i + 1 < len(chain_offs))
        payload.extend(pack("<I", has_next))
        if has_next:
            payload.extend(pack("<IIIII", sbf4_hash(f"Layer{i + 1}"), 1, 1, chain_offs[i + 1], 0))
        payload.extend(pack("<I", has_next))
    meta = {"index_offset": index_offset, "root_slot_at": root_slot_at, "slot_id_at": slot_id_at,
            "id_off": id_off, "title_off": title_off, "action_off": action_off}
    return payload, meta


def mutate_case(rng: random.Random, mutation_class: str) -> tuple[bytes, str]:
    if mutation_class == "M06_RECURSION_DEPTH":
        data, _ = build_valid_skeleton(depth=rng.randint(50, 72))
        return bytes(data), FAULT_RECURSION_DEPTH
    data, meta = build_valid_skeleton(depth=2)
    if mutation_class == "M01_TRUNCATED_HEADER":
        return bytes(data[:rng.choice((0, 1, 3, 7, 12, 20, 27))]), FAULT_TRUNCATED_HEADER
    if mutation_class == "M02_BAD_MAGIC":
        pack_into("<I", data, 0, rng.choice((0, 0xFE125, 0xDEADBEEF, 0xFFFFFFFF)))
        return bytes(data), FAULT_BAD_MAGIC
    if mutation_class == "M03_INDEX_OFFSET_OOB":
        pack_into("<I", data, 4, rng.choice((0, 4, 19, len(data) - 4, len(data), 0xFFFFFFFF)))
        return bytes(data), FAULT_INDEX_OFFSET_OOB
    if mutation_class == "M04_COUNT_OVERFLOW":
        pack_into("<I", data, meta["root_slot_at"], rng.choice((0xFFFFFFFF, 0x80000001, 0x40000001, 2_000_000)))
        return bytes(data), FAULT_COUNT_OVERFLOW
    if mutation_class == "M05_PAYLOAD_STRLEN_OOB":
        pack_into("<I", data, rng.choice((meta["id_off"], meta["title_off"])), rng.choice((0xFFFFFFFF, 0x7FFFFFFF, len(data) + 64)))
        return bytes(data), FAULT_PAYLOAD_STRLEN_OOB
    return _mutate_structural(rng, mutation_class, data, meta)


def _mutate_structural(rng: random.Random, mutation_class: str, data: bytearray, meta: dict[str, int]) -> tuple[bytes, str]:
    if mutation_class == "M07_OVERLAPPING_OFFSETS":
        pack_into("<I", data, meta["slot_id_at"] + 32, rng.choice((meta["id_off"], meta["action_off"])))
        return bytes(data), FAULT_OVERLAPPING_OFFSETS
    if mutation_class == "M08_TRUNCATED_TAIL":
        chop = rng.randint(1, min(16, len(data) - meta["index_offset"] - 8))
        return bytes(data[:-chop]), FAULT_TRUNCATED_TAIL
    if mutation_class == "M09_CHILD_INDEX_OOB":
        pack_into("<I", data, meta["root_slot_at"] + 20, rng.choice((2, 99, 0xFFFFFFFF)))
        return bytes(data), FAULT_CHILD_INDEX_OOB
    if mutation_class == "M10_TRAILING_GARBAGE":
        data.extend(rng.randbytes(rng.randint(1, 16)))
        return bytes(data), FAULT_TRAILING_GARBAGE
    if mutation_class == "M11_DUPLICATE_HASH":
        pack_into("<I", data, meta["slot_id_at"] + 20, sbf4_hash("Id"))
        return bytes(data), FAULT_DUPLICATE_HASH
    if mutation_class == "M12_HASH_OOB":
        pack_into("<I", data, meta["slot_id_at"], rng.choice((BUCKET_LIMIT, BUCKET_LIMIT + 7, 0xFFFFFFFF)))
        return bytes(data), FAULT_HASH_OOB
    return _mutate_hybrid_or_combo(rng, mutation_class)


def _mutate_hybrid_or_combo(rng: random.Random, mutation_class: str) -> tuple[bytes, str]:
    if mutation_class == "XML_LUA_HYBRID":
        samples = (b"<allm><Action type='Bad' value='1'/></allm>" + rng.randbytes(8),
                   b"local function boom(x) return x + 1 end\n-- lua corpus\n" + rng.randbytes(8),
                   b"<?xml version='1.0'?><broken", b"--[[ lua ]] return { magic = 0xFE126 }")
        return rng.choice(samples), FAULT_BAD_MAGIC
    raw, fault = mutate_case(rng, rng.choice(ALL_MUTATION_CLASSES)[0])
    mut = bytearray(raw)
    if rng.random() < 0.5:
        mut.extend(rng.randbytes(rng.randint(1, 8)))
    elif len(mut) >= 8:
        pack_into("<I", mut, 0, rng.choice((0, 0xDEADBEEF, 0xFE125)))
    return bytes(mut), fault


def write_repro_corpus(repro_dir: Path, record: ReproRecord) -> Path:
    repro_dir.mkdir(parents=True, exist_ok=True)
    out = repro_dir / f"repro_seed{record.seed}_case{record.case_id}_{record.mutation_class}.json"
    out.write_text(json.dumps(asdict(record), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def replay_repro_corpus(repro_file: Path, *, max_depth: int = DEFAULT_MAX_DEPTH) -> dict:
    payload = json.loads(repro_file.read_text(encoding="utf-8"))
    result = SbfContainerValidator(max_depth=max_depth).validate(bytes.fromhex(payload["hex_dump"]))
    return {"repro_file": str(repro_file), "recorded": payload, "replay": asdict(result)}


class SbfContainerFuzzer:
    def __init__(self, *, seed: int = 192, max_depth: int = DEFAULT_MAX_DEPTH, repro_dir: Path | None = None):
        self.seed = seed
        self.validator = SbfContainerValidator(max_depth=max_depth)
        self.repro_dir = repro_dir

    def run(self, count: int = 600) -> FuzzSummary:
        t0, rng = time.perf_counter(), random.Random(self.seed)
        fault_counts, class_counts, repro_files = {}, {}, []
        intercepted = escapes = uncaught = 0
        schedule = [cls for cls, _ in ALL_MUTATION_CLASSES] + ["XML_LUA_HYBRID", "COMBO_MUTATION"]
        for case_id in range(count):
            mut_cls = schedule[case_id % len(schedule)]
            class_counts[mut_cls] = class_counts.get(mut_cls, 0) + 1
            raw, expected = mutate_case(rng, mut_cls)
            try:
                res = self.validator.validate(raw)
            except Exception as exc:
                uncaught += 1
                self._record_failure(case_id, mut_cls, expected, f"EXCEPTION:{type(exc).__name__}:{exc}", raw, repro_files)
                continue
            if res.ok:
                escapes += 1
                self._record_failure(case_id, mut_cls, expected, "OK", raw, repro_files)
                continue
            intercepted += 1
            fault_counts[res.fault_code] = fault_counts.get(res.fault_code, 0) + 1
        elapsed = time.perf_counter() - t0
        return FuzzSummary(
            self.seed, count, intercepted, escapes, uncaught, round(elapsed, 4),
            round((intercepted / count) if count else 1.0, 6),
            dict(sorted(fault_counts.items())), dict(sorted(class_counts.items())), repro_files,
        )

    def _record_failure(self, case_id: int, mut_cls: str, expected: str, actual: str, raw: bytes, repro_files: list[str]) -> None:
        if self.repro_dir is None:
            return
        rec = ReproRecord(self.seed, case_id, mut_cls, expected, actual, raw.hex(), len(raw), hashlib.sha256(raw).hexdigest())
        repro_files.append(str(write_repro_corpus(self.repro_dir, rec)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline 0xFE126 SBF4/SB4 container pre-validator and deterministic fuzzer.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fuzz", action="store_true")
    group.add_argument("--audit", type=Path)
    group.add_argument("--repro", type=Path)
    for flag, kw in (("--count", {"type": int, "default": 600}), ("--seed", {"type": int, "default": 192}),
                     ("--max-depth", {"type": int, "default": DEFAULT_MAX_DEPTH}),
                     ("--min-index-offset", {"type": int, "default": DEFAULT_MIN_INDEX_OFFSET}),
                     ("--repro-dir", {"type": Path, "default": None})):
        parser.add_argument(flag, **kw)
    args = parser.parse_args(argv)
    if args.fuzz:
        summary = SbfContainerFuzzer(seed=args.seed, max_depth=args.max_depth, repro_dir=args.repro_dir).run(args.count)
        print(json.dumps(asdict(summary), indent=2, ensure_ascii=False))
        return 0 if summary.escapes == 0 and summary.uncaught_exceptions == 0 else 1
    if args.audit is not None:
        results = SbfContainerValidator(max_depth=args.max_depth, min_index_offset=args.min_index_offset).audit_path(args.audit)
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0 if all(item["ok"] for item in results) else 1
    print(json.dumps(replay_repro_corpus(args.repro, max_depth=args.max_depth), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
