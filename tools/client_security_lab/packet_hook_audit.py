#!/usr/bin/env python3
# 【模块职责】纯 Python C/C++ 自然对齐与紧凑对齐双引擎结构体布局及隐式填充洞审计器。
# 【上游入口与下游输出】只读扫描 C/C++ 头文件，输出字段偏移、填充洞、DUL1 偏差与可选 g++ 核验 JSON。
# 【线程模型与不变量】仅依赖 Python 3 标准库、单线程顺序执行，严格只读绝不修改存量头文件。
# 【安全修改指南】严守 200 路零冲突写锁；改动解析规则后须同步运行 test_l190_packet_hook_audit.py 回归验证。
"""Dual-engine C/C++ struct natural/packed alignment and implicit padding auditor."""

from __future__ import annotations

import argparse
import ast
import json
import operator
from pathlib import Path
import re
import shutil
import subprocess
import sys

SCALAR_TYPES: dict[str, tuple[int, int]] = {
    **{t: (1, 1) for t in ("bool", "char", "signed char", "unsigned char", "int8_t", "uint8_t")},
    **{t: (2, 2) for t in ("short", "short int", "signed short", "unsigned short", "int16_t", "uint16_t")},
    **{t: (4, 4) for t in ("int", "signed", "signed int", "unsigned", "unsigned int", "int32_t", "uint32_t", "float")},
    **{t: (8, 8) for t in ("long", "long int", "unsigned long", "long long", "unsigned long long", "int64_t", "uint64_t", "size_t", "ptrdiff_t", "intptr_t", "uintptr_t", "double")},
}

DEFAULT_TARGETS = (
    "engine_physics_next/zenith_exports.h", "engine_physics_next/kpu_authored_scene_layout.h",
    "zenith/physics/arena_frame.hpp", "native/p18_job_arena/arena_api.h",
)

DEFAULT_BASELINE: dict[str, list[dict[str, object]]] = {
    "engine_physics_next/zenith_exports.h": [
        {"struct": "KpuDuelSpan", "kind": "tail", "field": "<tail>", "offset": 92, "bytes": 4},
        {"struct": "KpuMovingHull", "kind": "internal", "field": "center", "offset": 12, "bytes": 4},
        {"struct": "KpuCameraPose", "kind": "internal", "field": "fit", "offset": 68, "bytes": 4},
        {"struct": "KpuCameraFrame", "kind": "tail", "field": "<tail>", "offset": 268, "bytes": 4},
        {"struct": "KpuCameraSchedule", "kind": "tail", "field": "<tail>", "offset": 28, "bytes": 4},
        {"struct": "KpuHudSprite", "kind": "tail", "field": "<tail>", "offset": 84, "bytes": 4},
    ],
    "engine_physics_next/kpu_authored_scene_layout.h": [],
    "zenith/physics/arena_frame.hpp": [
        {"struct": "Frame", "kind": "internal", "field": "left", "offset": 44, "bytes": 4},
        {"struct": "Snapshot", "kind": "tail", "field": "<tail>", "offset": 12, "bytes": 4},
    ],
    "native/p18_job_arena/arena_api.h": [],
}

BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
    ast.Div: operator.floordiv, ast.LShift: operator.lshift, ast.RShift: operator.rshift, ast.BitOr: operator.or_, ast.BitAnd: operator.and_,
}
PRAGMA_PACK_RE = re.compile(r"^\s*#\s*pragma\s+pack\s*\(([^)]*)\)")
ENUM_RE = re.compile(r"\benum\s*(?:class\s+)?(?:\w+\s*)?\{([^}]*)\}")
CONSTEXPR_INT_RE = re.compile(r"\bconstexpr\s+(?:unsigned\s+|signed\s+)?(?:int|unsigned|size_t|uint\d+_t|int\d+_t)\s+(\w+)\s*=\s*([^;]+);")
USING_ARRAY_RE = re.compile(r"\busing\s+(\w+)\s*=\s*std::array\s*<\s*([^,>]+)\s*,\s*([^>]+)\s*>\s*;")
STRUCT_HEAD_RE = re.compile(r"\b(typedef\s+)?struct\s*(?:(\w+)\s*)?\{")
GPP_WARN_RE = re.compile(r"^(.+?):(\d+):\d+:\s*warning:\s*(.+?)\s*\[-Wpadded\]")


def strip_comments_keep_lines(text: str) -> str:
    no_block = re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text)
    return re.sub(r"//[^\r\n]*", "", no_block)


def eval_int_expr(expr: str, constants: dict[str, int]) -> int | None:
    try:
        node = ast.parse(expr.strip(), mode="eval").body
    except SyntaxError:
        return None
    return _eval_ast_int(node, constants)


def _eval_ast_int(node: ast.AST, constants: dict[str, int]) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return int(node.value)
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_ast_int(node.operand, constants)
        if val is None:
            return None
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in BIN_OPS:
        left = _eval_ast_int(node.left, constants)
        right = _eval_ast_int(node.right, constants)
        if left is None or right is None:
            return None
        return BIN_OPS[type(node.op)](left, right)
    return None


def extract_constants(cleaned: str) -> dict[str, int]:
    constants: dict[str, int] = {}
    for match in CONSTEXPR_INT_RE.finditer(cleaned):
        val = eval_int_expr(match.group(2), constants)
        if val is not None:
            constants[match.group(1)] = val
    for match in ENUM_RE.finditer(cleaned):
        _collect_enum_items(match.group(1), constants)
    return constants


def _collect_enum_items(body: str, constants: dict[str, int]) -> None:
    next_val = 0
    for raw in body.split(","):
        entry = raw.strip()
        if not entry:
            continue
        if "=" in entry:
            name, rhs = entry.split("=", 1)
            parsed = eval_int_expr(rhs, constants)
            if parsed is not None:
                next_val = parsed
            constants[name.strip()] = next_val
        else:
            constants[entry] = next_val
        next_val += 1


def extract_type_aliases(
    cleaned: str, constants: dict[str, int], known: dict[str, tuple[int, int]]
) -> dict[str, tuple[int, int]]:
    aliases: dict[str, tuple[int, int]] = {}
    for match in USING_ARRAY_RE.finditer(cleaned):
        elem = resolve_type_layout(match.group(2).strip(), constants, known)
        count = eval_int_expr(match.group(3), constants)
        if elem is not None and count is not None and count > 0:
            aliases[match.group(1)] = (elem[0] * count, elem[1])
    return aliases


def resolve_type_layout(
    raw_type: str, constants: dict[str, int], known: dict[str, tuple[int, int]]
) -> tuple[int, int] | None:
    cleaned = re.sub(r"\b(?:const|volatile|struct|typename)\b", "", raw_type).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if cleaned.endswith("*"):
        return (8, 8)
    arr_match = re.match(r"^(?:std::)?array\s*<\s*([^,>]+)\s*,\s*([^>]+)\s*>$", cleaned)
    if arr_match:
        elem = resolve_type_layout(arr_match.group(1), constants, known)
        count = eval_int_expr(arr_match.group(2), constants)
        if elem is None or count is None or count <= 0:
            return None
        return (elem[0] * count, elem[1])
    norm = cleaned.removeprefix("std::").split("::")[-1]
    if norm in SCALAR_TYPES:
        return SCALAR_TYPES[norm]
    return known.get(norm)


def compute_pack_map(cleaned: str) -> dict[int, int | None]:
    pack_by_line: dict[int, int | None] = {}
    current: int | None = None
    stack: list[int | None] = []
    for line_no, line in enumerate(cleaned.splitlines(), start=1):
        match = PRAGMA_PACK_RE.match(line)
        if match:
            current = _apply_pack_directive(match.group(1), current, stack)
        pack_by_line[line_no] = current
    return pack_by_line


def _apply_pack_directive(arg_text: str, current: int | None, stack: list[int | None]) -> int | None:
    tokens = [tok.strip() for tok in arg_text.split(",") if tok.strip()]
    if not tokens:
        return None
    cmd = tokens[0].lower()
    if cmd == "push":
        stack.append(current)
        return int(tokens[-1]) if len(tokens) >= 2 and tokens[-1].isdigit() else current
    if cmd == "pop":
        return stack.pop() if stack else None
    return int(cmd) if cmd.isdigit() else current


def find_matching_brace(text: str, open_pos: int) -> int:
    depth = 0
    deltas = {"{": 1, "}": -1}
    for idx in range(open_pos, len(text)):
        depth += deltas.get(text[idx], 0)
        if depth == 0:
            return idx
    return len(text) - 1


def extract_struct_blocks(cleaned: str) -> list[dict[str, object]]:
    blocks: list[dict[str, object]] = []
    pos = 0
    while pos < len(cleaned):
        match = STRUCT_HEAD_RE.search(cleaned, pos)
        if not match:
            break
        open_brace = match.end() - 1
        close_brace = find_matching_brace(cleaned, open_brace)
        tail = cleaned[close_brace + 1 : close_brace + 96]
        semi = tail.find(";")
        alias = tail[:semi].strip() if semi != -1 else ""
        name = alias.split(",")[0].strip() if match.group(1) and alias else (match.group(2) or "")
        if name and re.match(r"^[A-Za-z_]\w*$", name):
            blocks.append({"name": name, "line": cleaned[: match.start()].count("\n") + 1, "body": cleaned[open_brace + 1 : close_brace], "body_line": cleaned[: open_brace + 1].count("\n") + 1})
        pos = close_brace + 1
    return blocks


def split_struct_statements(body: str, start_line: int) -> list[tuple[int, str]]:
    stmts, buf = [], []
    brace_depth, angle_depth, stmt_line, cur_line = 0, 0, start_line, start_line
    for ch in body:
        cur_line += 1 if ch == "\n" else 0
        if not buf and ch.isspace():
            continue
        if not buf:
            stmt_line = cur_line
        angle_depth = max(0, angle_depth + {"<": 1, ">": -1}.get(ch, 0))
        if ch == "{":
            brace_depth += 1
            buf.append(ch)
            continue
        if ch == "}":
            brace_depth = max(0, brace_depth - 1)
            buf.append(ch)
            if brace_depth == 0 and "(" in "".join(buf):
                buf.clear()
            continue
        if ch == ";" and brace_depth == 0 and angle_depth == 0:
            text = "".join(buf).strip()
            if text:
                stmts.append((stmt_line, text))
            buf.clear()
            continue
        buf.append(ch)
    return stmts


def split_top_level_commas(text: str) -> list[str]:
    parts, buf, depth = [], [], 0
    deltas = {"<": 1, "(": 1, "[": 1, "{": 1, ">": -1, ")": -1, "]": -1, "}": -1}
    for ch in text:
        depth = max(0, depth + deltas.get(ch, 0))
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf.clear()
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return parts


def parse_field_statement(stmt: str, line_no: int) -> list[tuple[str, str, list[str], int]]:
    cleaned = re.sub(r"^\s*(?:public|private|protected)\s*:\s*", "", stmt).strip()
    if not cleaned or cleaned.startswith(("#", "static_assert", "using ", "typedef ", "enum ")):
        return []
    if "(" in cleaned and "(*" not in cleaned:
        return []
    parts = split_top_level_commas(cleaned)
    base_type, first_name, first_dims, first_ptr = _split_type_and_declarator(_strip_initializer(parts[0]))
    if not base_type or not first_name:
        return []
    results = [(first_name, base_type + (" *" if first_ptr else ""), first_dims, line_no)]
    for extra in parts[1:]:
        decl = _strip_initializer(extra)
        is_ptr = decl.startswith("*")
        name, dims = _extract_name_and_dims(decl.lstrip("*").strip())
        if name:
            results.append((name, base_type + (" *" if is_ptr else ""), dims, line_no))
    return results


def _strip_initializer(text: str) -> str:
    return re.sub(r"\{[^{}]*\}\s*$", "", text.split("=", 1)[0].strip()).strip()


def _split_type_and_declarator(decl: str) -> tuple[str, str, list[str], bool]:
    fn_ptr = re.match(r"^(.+?)\(\s*\*\s*(\w+)\s*\)\s*\([^)]*\)$", decl)
    if fn_ptr:
        return (fn_ptr.group(1).strip(), fn_ptr.group(2), [], True)
    match = re.match(r"^(.+?)(\*?)\s*([A-Za-z_]\w*(?:\s*\[[^\]]+\])*)$", decl)
    if not match:
        return ("", "", [], False)
    base_type = match.group(1).strip()
    is_ptr = bool(match.group(2)) or base_type.endswith("*")
    name, dims = _extract_name_and_dims(match.group(3))
    return (base_type.rstrip("*").strip(), name, dims, is_ptr)


def _extract_name_and_dims(decl: str) -> tuple[str, list[str]]:
    dims = re.findall(r"\[\s*([^\]]+)\s*\]", decl)
    name = re.sub(r"\s*\[[^\]]+\]", "", decl).strip()
    return (name if re.match(r"^[A-Za-z_]\w*$", name) else "", dims)


def align_up(offset: int, alignment: int) -> int:
    if alignment <= 1:
        return offset
    rem = offset % alignment
    return offset if rem == 0 else offset + (alignment - rem)


def _resolve_field_size(f_type: str, dims: list[str], constants: dict[str, int], known: dict[str, tuple[int, int]]) -> tuple[int, int] | None:
    base = resolve_type_layout(f_type, constants, known)
    if base is None:
        return None
    count = 1
    for dim in dims:
        val = eval_int_expr(dim, constants)
        if val is None or val <= 0:
            return None
        count *= val
    return (base[0] * count, base[1])


def layout_struct(block: dict[str, object], pack_align: int | None, constants: dict[str, int], known: dict[str, tuple[int, int]]) -> dict[str, object]:
    name, line_no = str(block["name"]), int(block["line"])
    decls = [d for s_line, stmt in split_struct_statements(str(block["body"]), int(block["body_line"])) for d in parse_field_statement(stmt, s_line)]
    fields, holes, unparsed = [], [], []
    eff_cur, nat_cur, pack_cur, eff_max, nat_max = 0, 0, 0, 1, 1
    for f_name, f_type, dims, f_line in decls:
        resolved = _resolve_field_size(f_type, dims, constants, known)
        if resolved is None:
            unparsed.append({"struct": name, "field": f_name, "type": f_type, "dims": dims, "line": f_line, "reason": "unparsed_type"})
            continue
        f_size, nat_align = resolved
        eff_align = min(nat_align, pack_align) if pack_align else nat_align
        eff_off, nat_off = align_up(eff_cur, eff_align), align_up(nat_cur, nat_align)
        gap = eff_off - eff_cur
        if gap > 0:
            holes.append({"struct": name, "kind": "internal", "field": f_name, "offset": eff_cur, "bytes": gap, "line": f_line})
        fields.append({"name": f_name, "type": f_type, "dims": dims, "line": f_line, "size": f_size, "align": nat_align, "effective_offset": eff_off, "natural_offset": nat_off, "packed_offset": pack_cur, "padding_before": gap})
        eff_cur, nat_cur, pack_cur = eff_off + f_size, nat_off + f_size, pack_cur + f_size
        eff_max, nat_max = max(eff_max, eff_align), max(nat_max, nat_align)
    eff_size, nat_size = align_up(eff_cur, eff_max), align_up(nat_cur, nat_max)
    tail_pad = eff_size - eff_cur
    if tail_pad > 0:
        holes.append({"struct": name, "kind": "tail", "field": "<tail>", "offset": eff_cur, "bytes": tail_pad, "line": line_no})
    return {
        "name": name, "line": line_no, "pack_alignment": pack_align,
        "effective_size": eff_size, "effective_align": eff_max, "natural_size": nat_size, "natural_align": nat_max,
        "packed_size": pack_cur, "tail_padding": tail_pad, "total_padding": sum(int(h["bytes"]) for h in holes),
        "fields": fields, "padding_holes": holes, "unparsed_types": unparsed,
    }


def detect_dul1_wire_divergence(structs: list[dict[str, object]], constants: dict[str, int]) -> list[dict[str, object]]:
    wire_bytes = constants.get("frameBytes")
    if wire_bytes != 304:
        return []
    divergences: list[dict[str, object]] = []
    for item in structs:
        if item["name"] != "Frame":
            continue
        diffs = [
            {"field": f["name"], "memory_offset": f["effective_offset"], "packed_offset": f["packed_offset"], "wire_offset": int(f["packed_offset"]) + 4, "delta_from_packed": int(f["effective_offset"]) - int(f["packed_offset"])}
            for f in item["fields"] if int(f["effective_offset"]) != int(f["packed_offset"])
        ]
        if diffs:
            divergences.append({"struct": "zenith::duel::Frame", "wire_protocol": "DUL1", "wire_bytes": wire_bytes, "memory_size": item["effective_size"], "packed_payload_size": item["packed_size"], "magic_header_bytes": 4, "field_offset_diffs": diffs})
    return divergences


def audit_source(text: str, label: str = "<memory>") -> dict[str, object]:
    cleaned = strip_comments_keep_lines(text)
    constants = extract_constants(cleaned)
    pack_map = compute_pack_map(cleaned)
    known: dict[str, tuple[int, int]] = {}
    known.update(extract_type_aliases(cleaned, constants, known))
    structs, holes, unparsed = [], [], []
    for block in extract_struct_blocks(cleaned):
        info = layout_struct(block, pack_map.get(int(block["line"])), constants, known)
        known[str(info["name"])] = (int(info["effective_size"]), int(info["effective_align"]))
        structs.append(info)
        holes.extend(info["padding_holes"])
        unparsed.extend(info["unparsed_types"])
    return {
        "file": label, "structs": structs, "padding_holes": holes,
        "unparsed_types": unparsed, "wire_divergences": detect_dul1_wire_divergence(structs, constants),
    }


def audit_file(path: Path, rel_label: str | None = None) -> dict[str, object]:
    return audit_source(path.read_text(encoding="utf-8", errors="replace"), label=rel_label or str(path))


def compare_with_baseline(report: dict[str, object], baseline: dict[str, list[dict[str, object]]]) -> list[dict[str, object]]:
    file_key = str(report["file"])
    allowed = {(str(h["struct"]), str(h["kind"]), str(h["field"]), int(h["offset"]), int(h["bytes"])) for h in baseline.get(file_key, [])}
    return [{"file": file_key, **h} for h in report["padding_holes"] if (str(h["struct"]), str(h["kind"]), str(h["field"]), int(h["offset"]), int(h["bytes"])) not in allowed]


def verify_with_gpp(path: Path, repo_root: Path, static_holes: list[dict[str, object]]) -> dict[str, object]:
    gpp = shutil.which("g++")
    if not gpp:
        return {"available": False, "matched": False, "reason": "g++ not found"}
    rel = path.relative_to(repo_root).as_posix() if path.is_relative_to(repo_root) else path.as_posix()
    wrapper = '#include <stdint.h>\n#include <stddef.h>\n#include "engine_physics_next/zenith_bridge.h"\n' if rel == "engine_physics_next/zenith_exports.h" else f'#include <stdint.h>\n#include <stddef.h>\n#include <array>\n#include "{path.as_posix()}"\n'
    cmd = [gpp, "-std=c++20", "-Wpadded", "-fsyntax-only", "-x", "c++", "-I", str(repo_root), "-I", str(repo_root / "engine_physics_next"), "-I", str(repo_root / "zenith/physics"), "-"]
    proc = subprocess.run(cmd, input=wrapper, text=True, capture_output=True, check=False)
    warnings = []
    for line in proc.stderr.splitlines():
        match = GPP_WARN_RE.match(line)
        if match and Path(match.group(1)).name == path.name:
            warnings.append({"file": match.group(1), "line": int(match.group(2)), "message": match.group(3)})
    lines_match = sorted(w["line"] for w in warnings) == sorted(int(h["line"]) for h in static_holes)
    return {"available": True, "returncode": proc.returncode, "gpp_warning_count": len(warnings), "static_hole_count": len(static_holes), "matched": proc.returncode == 0 and lines_match, "warnings": warnings}


def run_audit(repo_root: Path, files: list[str], wire_protocol: bool, baseline: dict[str, list[dict[str, object]]], use_gpp: bool) -> tuple[int, dict[str, object]]:
    file_reports, violations = [], []
    for rel in files:
        target = Path(rel) if Path(rel).is_absolute() else (repo_root / rel)
        label = target.relative_to(repo_root).as_posix() if target.is_relative_to(repo_root) else target.as_posix()
        rep = audit_file(target, rel_label=label)
        if use_gpp:
            rep["gpp_verification"] = verify_with_gpp(target, repo_root, rep["padding_holes"])
            if not rep["gpp_verification"]["matched"]:
                violations.append({"file": label, "reason": "gpp_mismatch", "detail": rep["gpp_verification"]})
        if wire_protocol:
            violations.extend({"file": label, "reason": "wire_protocol_padding", **h} for h in rep["padding_holes"])
        else:
            violations.extend({"reason": "unregistered_padding_hole", **h} for h in compare_with_baseline(rep, baseline))
        file_reports.append(rep)
    exit_code = 1 if violations else 0
    return exit_code, {"status": "FAIL" if exit_code else "PASS", "wire_protocol": wire_protocol, "files": file_reports, "violations": violations}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dual-engine C/C++ struct natural/packed alignment & padding auditor.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--files", nargs="*", default=list(DEFAULT_TARGETS))
    parser.add_argument("--wire-protocol", action="store_true", help="Enforce zero implicit padding on all scanned structs.")
    parser.add_argument("--baseline", type=Path, default=None, help="Optional JSON baseline file for read-only ABI headers.")
    parser.add_argument("--verify-with-gpp", action="store_true", help="Cross-verify static holes with read-only g++ -Wpadded.")
    parser.add_argument("--json-out", type=Path, default=None, help="Write JSON audit report to path.")
    args = parser.parse_args(argv)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else DEFAULT_BASELINE
    code, payload = run_audit(args.repo_root.resolve(), args.files, args.wire_protocol, baseline, args.verify_with_gpp)
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return code


if __name__ == "__main__":
    sys.exit(main())
