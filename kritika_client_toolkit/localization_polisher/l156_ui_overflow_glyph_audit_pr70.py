"""【模块职责】只读解析 SWF 字库轮廓，识别缺码点、空轮廓与 .notdef 矩形豆腐块并反查词条键与 SWF 符号。
【上游入口与下游输出】独立 CLI 或库调用输入 SWF 字库与本地化词库，输出全量缺陷倒排索引与零容忍门禁结果。
【线程模型与不变量】单线程纯只读整数几何运算，不修改字库或词库；截断或损坏的字形位流显式抛出 GlyphStreamError。
【安全修改指南（供人类与轻量 AI 阅读）】保持单文件<=450行、单函数<=50行、嵌套<=3层；修改白名单须同步验证零误报夹具。
"""
import argparse, html, json, re, unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from .movie import Cursor, LIMIT, movie
from .outlines import Bits, cross, shifted
from .symbols import GEOMETRIC

STATUS_VALID_INK = "valid_ink"
STATUS_MISSING = "missing_codepoint"
STATUS_EMPTY = "empty_outline"
STATUS_TOFU = "notdef_tofu"

TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
ESCAPE_RE = re.compile(r"\\([ntr\\\"'])")
INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp", "Zs"})
ESCAPE_MAP = {"n": " ", "r": " ", "t": " ", "\\": "\\", '"': '"', "'": "'"}
GEOMETRIC_BOX_WHITELIST = frozenset(
    {ord(ch) for ch in GEOMETRIC}
    | {0x25A0, 0x25A1, 0x25A2, 0x25A3, 0x25AA, 0x25AB, 0x25AC, 0x25AD, 0x25AE, 0x25AF}
    | set(range(0x2580, 0x25A0))
    | {0x25FB, 0x25FC, 0x25FD, 0x25FE, 0x2B1B, 0x2B1C, 0x2B1D, 0x2B1E}
)

class GlyphStreamError(ValueError):
    """Structured error raised when a SWF font table or glyph bitstream is corrupted."""
    def __init__(self, reason, message, *, font_name="", glyph_index=None, codepoint=None, offset=None):
        super().__init__(message)
        self.reason, self.font_name = reason, font_name
        self.glyph_index, self.codepoint, self.offset = glyph_index, codepoint, offset

    def to_dict(self):
        return {
            "error": "GlyphStreamError", "reason": self.reason, "message": str(self),
            "font_name": self.font_name, "glyph_index": self.glyph_index,
            "codepoint": self.codepoint, "offset": self.offset,
        }

OutlineLoop = NamedTuple("OutlineLoop", [("edges", tuple), ("area6", int)])
NotdefProfile = NamedTuple("NotdefProfile", [("raw", bytes), ("signature", tuple), ("kind", str)])
FontFaceData = NamedTuple(
    "FontFaceData",
    [("font_id", int), ("font_name", str), ("tag", int), ("flags", int),
     ("codes", tuple), ("glyph_shapes", tuple), ("swf_symbols", tuple)],
)
CodepointIndex = NamedTuple(
    "CodepointIndex", [("key_count", int), ("occurrences", Counter), ("codepoint_to_keys", dict)]
)

def is_invisible_codepoint(code):
    ch = chr(code)
    return ch.isspace() or unicodedata.category(ch) in INVISIBLE_CATEGORIES

def is_regular_text_codepoint(code):
    return unicodedata.category(chr(code))[0] in ("L", "N")

def strip_rich_text(text):
    decoded = ESCAPE_RE.sub(lambda m: ESCAPE_MAP[m.group(1)], text)
    plain = html.unescape(TAG_RE.sub("", decoded))
    return "".join(ch for ch in plain if not is_invisible_codepoint(ord(ch)))

def parse_dictionary_line(raw_line):
    line = raw_line.rstrip(b"\r\n")
    if not line.startswith(b'tr "') or not line.endswith(b'"'):
        raise ValueError("Invalid translation line")
    key, sep, payload = line[4:-1].partition(b'" = "')
    if not sep or not key or b'"' in key:
        raise ValueError("Invalid translation key")
    return key.decode("utf-8"), payload.decode("utf-8")

def load_dictionary_entries(path):
    entries = {}
    with Path(path).open("rb") as stream:
        for raw in stream:
            if not raw.startswith(b'tr "'):
                continue
            key, value = parse_dictionary_line(raw)
            if key in entries:
                raise ValueError(f"Duplicate translation key: {key}")
            entries[key] = value
    return entries

def build_codepoint_index(entries):
    occurrences, key_sets = Counter(), defaultdict(set)
    for key, raw_value in entries.items():
        for ch in strip_rich_text(raw_value):
            cp = ord(ch)
            occurrences[cp] += 1
            key_sets[cp].add(key)
    return CodepointIndex(len(entries), occurrences, {cp: sorted(ks) for cp, ks in key_sets.items()})

def _read_edge(reader, previous):
    straight, width = reader.take(1), reader.take(4) + 2
    if not straight:
        ctrl = shifted(previous, reader, width)
        end = shifted(ctrl, reader, width)
        area6 = 2 * (cross(previous, ctrl) + cross(ctrl, end)) + cross(previous, end)
        return ("Q", previous, ctrl, end), end, area6
    if reader.take(1):
        end = shifted(previous, reader, width)
    elif reader.take(1):
        end = previous[0], previous[1] + reader.signed(width)
    else:
        end = previous[0] + reader.signed(width), previous[1]
    return ("L", previous, end), end, 3 * cross(previous, end)

class _LoopCollector:
    def __init__(self):
        self.anchor, self.point = (0, 0), (0, 0)
        self.fill0, self.fill1, self.area6, self.uncertain = 0, 0, 0, 0
        self.edges, self.loops = [], []

    def finish(self):
        if self.point != self.anchor:
            self.uncertain += 1
        elif self.edges and self.area6:
            self.loops.append(OutlineLoop(tuple(self.edges), self.area6))
        self.edges, self.area6 = [], 0

    def apply_style(self, reader, flags, fills, lines):
        if flags & 16:
            raise ValueError("Unexpected new glyph style")
        if flags & 1:
            self.finish()
            self.point = shifted((0, 0), reader, reader.take(5))
            self.anchor = self.point
        if flags & 2:
            self.fill0 = reader.take(fills)
        if flags & 4:
            self.fill1 = reader.take(fills)
        if flags & 8 and reader.take(lines):
            raise ValueError("Unexpected glyph line style")
        if self.fill0 > 1 or self.fill1 > 1:
            raise ValueError("Unexpected glyph fill index")

    def add_edge(self, reader):
        segment, end, value = _read_edge(reader, self.point)
        self.point = end
        self.edges.append(segment)
        if self.fill0 == self.fill1:
            self.uncertain += 1
        self.area6 += (self.fill1 - self.fill0) * value

def extract_outline_loops(raw, *, font_name="", glyph_index=None, codepoint=None):
    if not raw:
        return (), 0
    reader = Bits(raw)
    try:
        fills, lines = reader.take(4), reader.take(4)
        collector = _LoopCollector()
        while True:
            if reader.take(1):
                collector.add_edge(reader)
                continue
            flags = reader.take(5)
            if not flags:
                break
            collector.apply_style(reader, flags, fills, lines)
        collector.finish()
        reader.end()
    except ValueError as exc:
        raise GlyphStreamError(
            "corrupted_glyph_bitstream", str(exc),
            font_name=font_name, glyph_index=glyph_index, codepoint=codepoint, offset=reader.offset,
        ) from exc
    return tuple(collector.loops), collector.uncertain

def _collinear(a, b, c):
    return cross((b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])) == 0

def _merge_collinear(points):
    merged = []
    for pt in points:
        if merged and merged[-1] == pt:
            continue
        while len(merged) >= 2 and _collinear(merged[-2], merged[-1], pt):
            merged.pop()
        merged.append(pt)
    if len(merged) >= 3 and _collinear(merged[-2], merged[-1], merged[0]):
        merged.pop()
    return merged

def rectangle_bounds(loop):
    vertices = []
    for edge in loop.edges:
        if edge[0] != "L" or (edge[1][0] != edge[2][0] and edge[1][1] != edge[2][1]):
            return None
        vertices.append(edge[1])
    corners = _merge_collinear(vertices)
    if len(corners) != 4:
        return None
    xs, ys = sorted({p[0] for p in corners}), sorted({p[1] for p in corners})
    if len(xs) != 2 or len(ys) != 2 or set(corners) != {
        (xs[0], ys[0]), (xs[0], ys[1]), (xs[1], ys[0]), (xs[1], ys[1])
    }:
        return None
    return xs[0], ys[0], xs[1], ys[1]

def _are_concentric(outer, inner):
    inside = outer[0] < inner[0] < inner[2] < outer[2] and outer[1] < inner[1] < inner[3] < outer[3]
    if not inside:
        return False
    dx = abs((inner[0] + inner[2]) - (outer[0] + outer[2]))
    dy = abs((inner[1] + inner[3]) - (outer[1] + outer[3]))
    return dx * 10 <= (outer[2] - outer[0]) * 3 and dy * 10 <= (outer[3] - outer[1]) * 3

def classify_tofu_geometry(loops):
    if len(loops) == 1:
        return "single_axis_aligned_rect" if rectangle_bounds(loops[0]) is not None else None
    if len(loops) != 2:
        return None
    r0, r1 = rectangle_bounds(loops[0]), rectangle_bounds(loops[1])
    if r0 is None or r1 is None:
        return None
    return "concentric_hollow_rect" if (_are_concentric(r0, r1) or _are_concentric(r1, r0)) else None

def normalized_outline_signature(loops):
    if not loops:
        return ()
    all_pts = [pt for loop in loops for edge in loop.edges for pt in edge[1:]]
    min_x, min_y = min(p[0] for p in all_pts), min(p[1] for p in all_pts)
    canonical = []
    for loop in loops:
        shifted_edges = tuple(
            (edge[0],) + tuple((p[0] - min_x, p[1] - min_y) for p in edge[1:]) for edge in loop.edges
        )
        pivot = min(range(len(shifted_edges)), key=lambda i: shifted_edges[i][1])
        canonical.append(shifted_edges[pivot:] + shifted_edges[:pivot])
    return tuple(sorted(canonical))

def build_notdef_profile(face):
    if not face.glyph_shapes or not face.glyph_shapes[0]:
        return None
    raw0 = face.glyph_shapes[0]
    loops, uncertain = extract_outline_loops(raw0, font_name=face.font_name, glyph_index=0)
    kind = None if (uncertain or not loops) else classify_tofu_geometry(loops)
    return None if kind is None else NotdefProfile(raw0, normalized_outline_signature(loops), kind)

def classify_glyph(codepoint, raw, notdef_profile, *, font_name="", glyph_index=None):
    loops, uncertain = extract_outline_loops(
        raw, font_name=font_name, glyph_index=glyph_index, codepoint=codepoint
    )
    if not loops or uncertain:
        return STATUS_EMPTY, "no_closed_ink_area"
    if codepoint in GEOMETRIC_BOX_WHITELIST:
        return STATUS_VALID_INK, "whitelisted_geometric_symbol"
    if notdef_profile is not None:
        if raw == notdef_profile.raw:
            return STATUS_TOFU, "matches_notdef_glyph0_bytes"
        if normalized_outline_signature(loops) == notdef_profile.signature:
            return STATUS_TOFU, "matches_notdef_glyph0_signature"
    tofu_kind = classify_tofu_geometry(loops)
    if tofu_kind is not None and is_regular_text_codepoint(codepoint):
        return STATUS_TOFU, tofu_kind
    return STATUS_VALID_INK, "valid_closed_ink"

def _parse_symbol_table(payload, symbol_map):
    for _ in range(payload.number(2)):
        char_id, name = payload.number(2), payload.string()
        if name not in symbol_map[char_id]:
            symbol_map[char_id].append(name)
    payload.finish()

def _skip_font_layout(payload, flags, count, codesize):
    if not (flags & 128):
        return
    payload.take(6 + 2 * count)
    for _ in range(count):
        if not payload.remaining():
            raise ValueError("Missing glyph bounds")
        payload.take((5 + 4 * (payload.data[payload.pos] >> 3) + 7) // 8)
    payload.take(payload.number(2) * (2 * codesize + 2))

def _parse_define_font(payload, tag):
    font_id, flags = payload.number(2), payload.number(1)
    payload.take(1)
    font_name = payload.take(payload.number(1)).rstrip(b"\0").decode("utf-8")
    count, width = payload.number(2), (4 if flags & 8 else 2)
    codesize = 2 if flags & 4 else 1
    if not count:
        return font_id, font_name, tag, flags, (), ()
    start = payload.pos
    offsets = [payload.number(width) for _ in range(count + 1)]
    if offsets[0] != payload.pos - start or offsets != sorted(offsets):
        raise GlyphStreamError("invalid_offset_table", "Invalid glyph shape directory", font_name=font_name)
    payload.take(offsets[-1] - offsets[0])
    codes = tuple(payload.number(codesize) for _ in range(count))
    shapes = tuple(payload.data[start + offsets[i]:start + offsets[i + 1]] for i in range(count))
    _skip_font_layout(payload, flags, count, codesize)
    payload.finish()
    return font_id, font_name, tag, flags, codes, shapes

def _dispatch_swf_tag(tag, payload, depth, raw_fonts, symbol_map):
    if tag == 39:
        payload.take(4)
        _walk_swf_tags(payload, depth + 1, raw_fonts, symbol_map)
        return
    if tag in (56, 76):
        _parse_symbol_table(payload, symbol_map)
        return
    if tag not in (48, 75):
        return
    parsed = _parse_define_font(payload, tag)
    if parsed[0] in raw_fonts:
        raise GlyphStreamError("duplicate_font_id", f"Duplicate font ID {parsed[0]}", font_name=parsed[1])
    raw_fonts[parsed[0]] = parsed

def _walk_swf_tags(cursor, depth, raw_fonts, symbol_map):
    if depth > 32:
        raise GlyphStreamError("sprite_nesting", "SWF sprite nesting exceeded limit")
    while cursor.remaining():
        head = cursor.number(2)
        tag, size = head >> 6, head & 63
        if size == 63:
            size = cursor.number(4)
        payload = Cursor(cursor.take(size))
        if tag == 0:
            payload.finish()
            cursor.finish()
            return
        _dispatch_swf_tag(tag, payload, depth, raw_fonts, symbol_map)
    raise GlyphStreamError("missing_swf_end", "Missing SWF End tag")

def read_swf_fonts(raw_swf):
    raw_fonts, symbol_map = {}, defaultdict(list)
    try:
        _walk_swf_tags(movie(raw_swf), 0, raw_fonts, symbol_map)
    except GlyphStreamError:
        raise
    except ValueError as exc:
        raise GlyphStreamError("corrupted_swf_stream", str(exc)) from exc
    return [
        FontFaceData(fid, name, tag, flags, codes, shapes, tuple(symbol_map.get(fid) or [name]))
        for fid, name, tag, flags, codes, shapes in raw_fonts.values()
    ]

def _build_code_to_index(face):
    mapping = {}
    for idx, code in enumerate(face.codes):
        if code in mapping:
            raise GlyphStreamError(
                "duplicate_codepoint", f"Duplicate codepoint U+{code:04X}",
                font_name=face.font_name, glyph_index=idx, codepoint=code,
            )
        mapping[code] = idx
    return mapping

def _paginate_defects(defects, page, page_size):
    total = len(defects)
    if page_size <= 0:
        return defects, {"page": 1, "page_size": total, "total_defects": total, "total_pages": 1 if total else 0}
    start = max(0, (page - 1) * page_size)
    return defects[start:start + page_size], {
        "page": page, "page_size": page_size, "total_defects": total,
        "total_pages": (total + page_size - 1) // page_size,
    }

def _make_defect_row(face, index, cp, status, detail):
    keys = index.codepoint_to_keys[cp]
    return {
        "codepoint": cp, "unicode": f"U+{cp:04X}", "char": chr(cp), "status": status,
        "detail": detail, "font_id": face.font_id, "font_name": face.font_name,
        "swf_symbols": list(face.swf_symbols), "occurrences": index.occurrences[cp],
        "affected_key_count": len(keys), "affected_keys": keys,
    }

def audit_face(face, index, *, page=1, page_size=0):
    code_to_idx, notdef_profile = _build_code_to_index(face), build_notdef_profile(face)
    counts = {STATUS_VALID_INK: 0, STATUS_MISSING: 0, STATUS_EMPTY: 0, STATUS_TOFU: 0}
    defects = []
    for cp in sorted(index.occurrences):
        idx = code_to_idx.get(cp)
        if idx is None:
            status, detail = STATUS_MISSING, "absent_in_code_table"
        else:
            status, detail = classify_glyph(cp, face.glyph_shapes[idx], notdef_profile, font_name=face.font_name, glyph_index=idx)
        counts[status] += 1
        if status != STATUS_VALID_INK:
            defects.append(_make_defect_row(face, index, cp, status, detail))
    paged, pagination = _paginate_defects(defects, page, page_size)
    return {
        "font_id": face.font_id, "font_name": face.font_name, "swf_symbols": list(face.swf_symbols),
        "has_notdef_glyph0_box": notdef_profile is not None, "counts": counts,
        "total_visible_codepoints": len(index.occurrences),
        "passed": counts[STATUS_MISSING] == 0 and counts[STATUS_EMPTY] == 0 and counts[STATUS_TOFU] == 0,
        "pagination": pagination, "defects": paged,
    }

def audit_swf_bytes(raw_swf, entries, *, font_name=None, page=1, page_size=0):
    index = build_codepoint_index(entries) if isinstance(entries, Mapping) else entries
    faces = read_swf_fonts(raw_swf)
    if font_name is not None:
        faces = [face for face in faces if face.font_name == font_name]
    if not faces:
        raise ValueError("No matching DefineFont2/DefineFont3 faces found")
    face_reports = [audit_face(face, index, page=page, page_size=page_size) for face in faces]
    totals = Counter()
    for item in face_reports:
        totals.update(item["counts"])
    return {
        "passed": all(item["passed"] for item in face_reports),
        "dictionary_keys": index.key_count, "visible_codepoints": len(index.occurrences),
        "totals": {k: totals[k] for k in (STATUS_VALID_INK, STATUS_MISSING, STATUS_EMPTY, STATUS_TOFU)},
        "faces": face_reports,
    }

def audit_files(font_paths, dictionary_path, *, font_name=None, page=1, page_size=0):
    index = build_codepoint_index(load_dictionary_entries(dictionary_path))
    reports = []
    for path in font_paths:
        target = Path(path)
        if not target.is_file() or target.is_symlink() or target.stat().st_size > LIMIT:
            raise ValueError(f"Invalid font library path: {target}")
        result = audit_swf_bytes(target.read_bytes(), index, font_name=font_name, page=page, page_size=page_size)
        result["font_library"] = str(target)
        reports.append(result)
    if not reports:
        raise ValueError("At least one --font-library is required")
    return {"passed": all(r["passed"] for r in reports), "libraries": reports}

def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only SWF glyph .notdef tofu and coverage audit gate")
    parser.add_argument("--font-library", action="append", required=True, type=Path)
    parser.add_argument("--dictionary", required=True, type=Path)
    parser.add_argument("--font-name", default=None)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--page-size", type=int, default=0)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = audit_files(args.font_library, args.dictionary, font_name=args.font_name, page=args.page, page_size=args.page_size)
    rendered = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if args.json_out is not None:
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
