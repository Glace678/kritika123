#!/usr/bin/env python3
# 【模块职责】全仓统一低误报 HLSL/FX 宏变体、动态分支、采样器槽位、除零守卫与未初始化输出语义静态审计引擎。
# 【上游入口与下游输出】只读扫描全仓 .hlsl/.fx/.fxh 及 docs/P4_SHADER_AUDIT.json 基线，输出确定性 JSON 报告与 CLI 汇总。
# 【线程模型与不变量】纯 Python 3 标准库、单线程无状态只读分析，不修改任何着色器或基线文件，同提交重复运行逐字节一致。
# 【安全修改指南】严守 200 路文件锁与 450 行/50 行/三层嵌套约束；修改规则后运行 test_l193_texture_shader_budget_audit.py。
"""Zero-dependency, low-false-positive HLSL/FX static audit engine for the full repository."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

SHADER_SUFFIXES = frozenset({".hlsl", ".fx", ".fxh"})
SKIP_DIRS = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv"})
TIER_BUDGETS: dict[str, dict[str, int]] = {
    "low": {"max_variants": 64, "max_branch_depth": 3, "max_sampler_slots": 16},
    "high": {"max_variants": 1024, "max_branch_depth": 4, "max_sampler_slots": 16},
}
INCLUDE_GUARD_SUFFIXES = ("_HLSL", "_FXH", "_FX", "_H", "_H_", "_INCLUDED", "_GUARD")
MACRO_IFDEF_RE = re.compile(r"(?m)^[ \t]*#(?:ifdef|ifndef)[ \t]+([A-Za-z_]\w*)\b")
MACRO_DEFINED_RE = re.compile(r"(?m)^[ \t]*#(?:if|elif)\b([^\r\n]*)")
DEFINED_CALL_RE = re.compile(r"\bdefined\s*(?:\(\s*([A-Za-z_]\w*)\s*\)|([A-Za-z_]\w*))")
ATTR_RE = re.compile(r"\[\s*(?:branch|flatten|unroll(?:\s*\([^)]*\))?|loop)\s*\]", re.I)
FUNC_RE = re.compile(r"\b([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?::\s*[A-Za-z_]\w*)?\s*\{")
STRUCT_RE = re.compile(r"\bstruct\s+([A-Za-z_]\w*)\s*\{([^{}]*)\}")
FIELD_SEM_RE = re.compile(r"\b[A-Za-z_]\w*(?:<[^>]+>)?\s+([A-Za-z_]\w*)\s*:\s*([A-Za-z_]\w*)\s*;")
OUTPUT_SEM_RE = re.compile(r"^(?:SV_\w+|POSITION\d*|COLOR\d*|TEXCOORD\d*|NORMAL\d*|TANGENT\d*|BINORMAL\d*|DEPTH\d*|FOG|PSIZE\d*)$", re.I)
SAMPLER_DECL_RE = re.compile(
    r"(?m)^[ \t]*(?:uniform[ \t]+)?(sampler(?:1D|2D|3D|CUBE)?|Sampler(?:Comparison)?State|"
    r"Texture(?:1D|2D|3D|Cube|2DMS|1DArray|2DArray|CubeArray)(?:<[^>]+>)?)\s+([A-Za-z_]\w*)([^;{}=]*)[;=]"
)
REGISTER_RE = re.compile(r":\s*register\s*\(\s*([st])(\d+)\s*\)", re.I)
POS_NUM_STR = r"(?:(?:[1-9]\d*(?:\.\d*)?|0?\.\d*[1-9]\d*)(?:[eE][+-]?\d+)?[fFhHuU]?|1[eE][+-]?\d+[fFhH]?)"
POS_ARG_RE = re.compile(
    rf"^(?:{POS_NUM_STR}|float[234]\s*\(\s*{POS_NUM_STR}(?:\s*,\s*{POS_NUM_STR})*\s*\)|[A-Za-z_]*EPS[A-Za-z_]*)$",
    re.I,
)
ZERO_LIT_RE = re.compile(
    r"^(?:float[234]?\s*\(\s*(?:0(?:\.0*)?[fFhH]?\s*,\s*)*0(?:\.0*)?[fFhH]?\s*\)|"
    r"\(\s*float[234]?\s*\)\s*0(?:\.0*)?[fFhH]?|0(?:\.0*)?[fFhHuU]?)$"
)
NONZERO_LIT_RE = re.compile(rf"^{POS_NUM_STR}$")
HELPER_POS_RE = re.compile(r"\b(?:safe[A-Z]\w*|stepAt|raysAt|shapeAt)\s*\(")
FUNC_SKIP_KW = frozenset({"struct", "cbuffer", "if", "for", "while", "switch", "else", "technique", "pass"})


def strip_comments_keep_lines(text: str) -> str:
    no_block = re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text)
    return re.sub(r"//[^\r\n]*", "", no_block)


def strip_strings_keep_lines(text: str) -> str:
    return re.sub(r'"(?:\\.|[^"\\\r\n])*"', '""', text)


def discover_shader_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SHADER_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        found.append(path)
    return sorted(found, key=lambda p: p.relative_to(root).as_posix())


def load_baseline(baseline_path: Path | None) -> dict[str, Any]:
    if not baseline_path or not baseline_path.is_file():
        return {"loaded": False, "path": str(baseline_path) if baseline_path else None, "known_missing_registers": {}, "p9_water_files": {}}
    raw = json.loads(baseline_path.read_text(encoding="utf-8"))
    known_missing: dict[str, list[str]] = {}
    face = raw.get("face_sdf_audit", {})
    face_path = face.get("path")
    if face_path:
        missing = [s["name"] for s in face.get("samplers", []) if s.get("register") is None]
        if missing:
            known_missing[face_path] = sorted(missing)
    water_files = raw.get("p9_water_audit", {}).get("files", {})
    return {"loaded": True, "path": baseline_path.as_posix(), "known_missing_registers": known_missing, "p9_water_files": water_files}


def _is_include_guard(macro: str, cleaned: str) -> bool:
    if macro.endswith(INCLUDE_GUARD_SUFFIXES):
        return True
    pat = rf"(?m)^[ \t]*#ifndef[ \t]+{re.escape(macro)}[ \t]*\r?\n[ \t]*#define[ \t]+{re.escape(macro)}[ \t]*$"
    return bool(re.search(pat, cleaned))


def extract_macros(cleaned: str, whitelist: set[str] | None = None) -> list[str]:
    wl = whitelist or set()
    macros: set[str] = set()
    for match in MACRO_IFDEF_RE.finditer(cleaned):
        macros.add(match.group(1))
    for match in MACRO_DEFINED_RE.finditer(cleaned):
        for g1, g2 in DEFINED_CALL_RE.findall(match.group(1)):
            macros.add(g1 or g2)
    return sorted(m for m in macros if m not in wl and not _is_include_guard(m, cleaned))


def _finding(code: str, severity: str, line: int, detail: str, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "severity": severity, "line": line, "detail": detail}
    item.update(extra)
    return item


def find_matching_delim(text: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == open_ch:
            depth += 1
            continue
        if ch != close_ch:
            continue
        depth -= 1
        if depth == 0:
            return idx
    return len(text) - 1


def extract_functions(cleaned: str) -> list[dict[str, Any]]:
    funcs: list[dict[str, Any]] = []
    for match in FUNC_RE.finditer(cleaned):
        ret_type = match.group(1)
        if ret_type in FUNC_SKIP_KW:
            continue
        open_pos = match.end() - 1
        end_pos = find_matching_delim(cleaned, open_pos, "{", "}")
        funcs.append({"ret": ret_type, "name": match.group(2), "params": match.group(3), "body": cleaned[open_pos + 1 : end_pos], "line": cleaned[: match.start()].count("\n") + 1})
    return funcs


def _measure_body_branch_depth(body: str) -> int:
    code = ATTR_RE.sub("", re.sub(r"(?m)^[ \t]*#[^\r\n]*", "", body))
    tokens = re.findall(r"\b(?:if|else)\b|[{}();]", code)
    max_depth, brace_depth, pending_if = 0, 0, False
    if_stack: list[int] = []
    for idx, tok in enumerate(tokens):
        if tok == "if":
            is_else_if = idx > 0 and tokens[idx - 1] == "else"
            max_depth = max(max_depth, len(if_stack) if is_else_if else len(if_stack) + 1)
            pending_if = not is_else_if
            continue
        if tok == "{":
            brace_depth += 1
            if pending_if:
                if_stack.append(brace_depth)
                pending_if = False
            continue
        if tok == "}":
            while if_stack and if_stack[-1] == brace_depth:
                if_stack.pop()
            brace_depth = max(0, brace_depth - 1)
            continue
        if tok == ";" and pending_if:
            pending_if = False
    return max_depth


def audit_branch_depth(funcs: list[dict[str, Any]], max_allowed: int) -> tuple[int, list[dict[str, Any]]]:
    file_max = 0
    violations: list[dict[str, Any]] = []
    for func in funcs:
        depth = _measure_body_branch_depth(func["body"])
        file_max = max(file_max, depth)
        if depth > max_allowed:
            violations.append(_finding("SHADER_DYNAMIC_BRANCH_DEPTH", "error", func["line"], f"函数 `{func['name']}` 动态分支嵌套深度 {depth} 超过上限 {max_allowed}", function=func["name"]))
    return file_max, violations


def audit_samplers(cleaned: str, rel_path: str, max_slots: int, baseline: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    samplers: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    known_missing = set(baseline.get("known_missing_registers", {}).get(rel_path, []))
    counts = {"s": 0, "t": 0}
    for match in SAMPLER_DECL_RE.finditer(cleaned):
        stype, name, tail = match.group(1), match.group(2), match.group(3)
        line = cleaned[: match.start()].count("\n") + 1
        reg_m = REGISTER_RE.search(tail)
        reg_space = reg_m.group(1).lower() if reg_m else ("t" if stype.startswith("Texture") else "s")
        reg_idx = int(reg_m.group(2)) if reg_m else None
        counts[reg_space] += 1
        samplers.append({"name": name, "type": stype, "register": f"{reg_space}{reg_idx}" if reg_idx is not None else None, "line": line})
        if reg_idx is None:
            violations.append(_finding("SHADER_SAMPLER_MISSING_REGISTER", "warning", line, f"采样器/纹理 `{name}` ({stype}) 未显式绑定 `: register({reg_space}N)`", baseline_known=name in known_missing))
            continue
        if reg_idx >= max_slots:
            violations.append(_finding("SHADER_SAMPLER_OUT_OF_BOUNDS", "error", line, f"采样器/纹理 `{name}` 寄存器 `{reg_space}{reg_idx}` 越界 (上限 {max_slots} 槽位, 0..{max_slots - 1})"))
    for space, cnt in sorted(counts.items()):
        if cnt > max_slots:
            violations.append(_finding("SHADER_SAMPLER_OUT_OF_BOUNDS", "error", 1, f"寄存器空间 `{space}` 总声明数 {cnt} 超过上限 {max_slots}"))
    return samplers, violations


def _split_top_args(arg_str: str) -> list[str]:
    parts, buf, depth = [], [], 0
    for ch in arg_str:
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return parts


def _has_pos_guard_call(expr: str) -> bool:
    for match in re.finditer(r"\b(max|clamp)\s*\(", expr):
        end_p = find_matching_delim(expr, match.end() - 1, "(", ")")
        args = _split_top_args(expr[match.end() : end_p])
        if match.group(1) == "max" and any(POS_ARG_RE.match(a) for a in args):
            return True
        if match.group(1) == "clamp" and len(args) >= 2 and POS_ARG_RE.match(args[1]):
            return True
    return False


def _has_positive_additive(expr: str) -> bool:
    return bool(re.search(rf"(?:^|\()\s*{POS_NUM_STR}\s*\+|\+\s*{POS_NUM_STR}\b", expr))


def _iter_if_conditions(prefix: str) -> list[str]:
    conds: list[str] = []
    for match in re.finditer(r"\bif\s*\(", prefix):
        end_p = find_matching_delim(prefix, match.end() - 1, "(", ")")
        conds.append(prefix[match.end() : end_p])
    return conds


def _var_defined_safe(var: str, prefix: str) -> bool:
    esc = re.escape(var)
    def_m = list(re.finditer(rf"\b{esc}\s*=\s*([^;]+);", prefix))
    if not def_m:
        return False
    rhs = def_m[-1].group(1)
    if _has_pos_guard_call(rhs) or HELPER_POS_RE.search(rhs) or _has_positive_additive(rhs):
        return True
    if re.search(rf"\bsanitize\w*\s*\([^,]+,\s*{POS_NUM_STR}\s*,", rhs, re.I):
        return True
    if re.search(r"1\.0\s*-\s*0\.[0-8]\d*\s*\*", rhs):
        return True
    for src_var in re.findall(r"\b([A-Za-z_]\w*)\b", rhs):
        if src_var != var and _var_guarded_in_prefix(src_var, prefix[: def_m[-1].start()]):
            return True
    return False


def _var_guarded_in_prefix(var: str, prefix: str) -> bool:
    esc = re.escape(var)
    cond_pats = (
        rf"!\s*\(\s*{esc}\s*>=?\s*(?:0(?:\.0*)?|{POS_NUM_STR})",
        rf"\b(?:abs\s*\(\s*)?{esc}\s*\)?\s*(?:<=|<|==|>=|>|!=)\s*(?:0(?:\.0*)?[uUfF]?|{POS_NUM_STR})",
    )
    for cond in _iter_if_conditions(prefix):
        if any(re.search(pat, cond) for pat in cond_pats):
            return True
    if re.search(rf"\b{esc}\s*>=?\s*(?:0(?:\.0*)?|{POS_NUM_STR})\s*\?", prefix):
        return True
    return _var_defined_safe(var, prefix)


def _is_expr_guarded(expr: str, prefix: str) -> bool:
    cleaned = expr.strip()
    while cleaned.startswith("(") and cleaned.endswith(")") and find_matching_delim(cleaned, 0, "(", ")") == len(cleaned) - 1:
        cleaned = cleaned[1:-1].strip()
    if ZERO_LIT_RE.match(cleaned):
        return False
    if NONZERO_LIT_RE.match(cleaned) or _has_pos_guard_call(cleaned) or HELPER_POS_RE.search(cleaned) or _has_positive_additive(cleaned):
        return True
    if re.search(r"\b(?:float[234]?|int[234]?|uint[234]?)\s*\(", cleaned):
        inner = cleaned[cleaned.find("(") + 1 : -1]
        parts = _split_top_args(inner)
        return bool(parts) and all(_is_expr_guarded(p, prefix) for p in parts)
    ids = [tok for tok in re.findall(r"\b([A-Za-z_]\w*)\b", cleaned) if tok not in {"float", "float2", "float3", "float4", "int", "uint", "sqrt", "abs", "dot", "length"}]
    if not ids:
        return False
    if re.search(rf"\b(?:dot|length)\s*\([^)]*\b{re.escape(ids[0])}\b", prefix) and re.search(r"(?:lenSq|length|dot)\s*[^;]*(?:>|<=|<)", prefix):
        return True
    return any(_var_guarded_in_prefix(ident, prefix) for ident in ids)


def _extract_divisor(body: str, slash_end: int) -> str:
    idx = slash_end
    while idx < len(body) and body[idx].isspace():
        idx += 1
    if idx >= len(body):
        return ""
    if body[idx] == "(":
        return body[idx : find_matching_delim(body, idx, "(", ")") + 1]
    start, depth = idx, 0
    while idx < len(body):
        ch = body[idx]
        if ch == "(":
            depth += 1
            idx += 1
            continue
        if ch == ")":
            if depth == 0:
                break
            depth -= 1
            idx += 1
            continue
        is_sci = ch in "+-" and idx > start and body[idx - 1] in "eE"
        if depth == 0 and ch in ";,+?:-*/%&|<>=!}]" and not is_sci:
            break
        idx += 1
    return body[start:idx].strip()


def audit_div_by_zero(funcs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for func in funcs:
        body = strip_strings_keep_lines(func["body"])
        for match in re.finditer(r"\b(normalize|rcp|rsqrt)\s*\(", body):
            arg = body[match.end() : find_matching_delim(body, match.end() - 1, "(", ")")].strip()
            line = func["line"] + body[: match.start()].count("\n")
            if not _is_expr_guarded(arg, body[: match.start()]):
                violations.append(_finding("SHADER_POTENTIAL_DIV_BY_ZERO", "error", line, f"`{match.group(1)}({arg})` 存在潜在除以零风险且缺少前置或行内守卫", function=func["name"]))
        for match in re.finditer(r"(?<![/=*])/(?!=|\*)|/=", body):
            denom = _extract_divisor(body, match.end())
            if denom and not _is_expr_guarded(denom, body[: match.start()]):
                line = func["line"] + body[: match.start()].count("\n")
                violations.append(_finding("SHADER_POTENTIAL_DIV_BY_ZERO", "error", line, f"除法分母 `{denom}` 存在潜在除以零风险且缺少前置或行内守卫", function=func["name"]))
    return violations


def parse_output_structs(cleaned: str) -> dict[str, list[tuple[str, str]]]:
    structs: dict[str, list[tuple[str, str]]] = {}
    for match in STRUCT_RE.finditer(cleaned):
        fields = [(f, s) for f, s in FIELD_SEM_RE.findall(match.group(2)) if OUTPUT_SEM_RE.match(s)]
        if fields:
            structs[match.group(1)] = fields
    return structs


def audit_uninitialized_outputs(cleaned: str, funcs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    structs = parse_output_structs(cleaned)
    violations: list[dict[str, Any]] = []
    for func in funcs:
        fields = structs.get(func["ret"])
        if not fields:
            continue
        decl_pat = re.compile(rf"\b{re.escape(func['ret'])}\s+([A-Za-z_]\w*)\s*([^;]*);")
        for match in decl_pat.finditer(func["body"]):
            var, init = match.group(1), match.group(2).strip()
            if init.startswith("="):
                continue
            missing = [f"{fn}:{sem}" for fn, sem in fields if not re.search(rf"\b{re.escape(var)}\.{re.escape(fn)}(?:\.[xyzwrgba]+)?\s*=", func["body"])]
            if missing:
                line = func["line"] + func["body"][: match.start()].count("\n")
                violations.append(_finding("SHADER_UNINITIALIZED_OUTPUT", "error", line, f"输出结构体 `{func['ret']} {var}` 未零初始化且缺少语义赋值: {', '.join(missing)}", function=func["name"]))
    return violations


def audit_shader_source(source: str, rel_path: str, tier: str = "low", baseline: dict[str, Any] | None = None, macro_whitelist: set[str] | None = None) -> dict[str, Any]:
    budget = TIER_BUDGETS[tier]
    cleaned = strip_comments_keep_lines(source)
    macros = extract_macros(cleaned, macro_whitelist)
    variant_count = 1 << len(macros)
    funcs = extract_functions(cleaned)
    violations: list[dict[str, Any]] = []
    if variant_count > budget["max_variants"]:
        violations.append(_finding("SHADER_VARIANT_EXPLOSION", "error", 1, f"宏开关数量 {len(macros)} 导致 {variant_count} 种变体组合，超过 {tier} 档位上限 {budget['max_variants']}"))
    max_depth, branch_v = audit_branch_depth(funcs, budget["max_branch_depth"])
    samplers, sampler_v = audit_samplers(cleaned, rel_path, budget["max_sampler_slots"], baseline or {})
    violations.extend(branch_v + sampler_v + audit_div_by_zero(funcs) + audit_uninitialized_outputs(cleaned, funcs))
    violations.sort(key=lambda v: (v["line"], v["code"], v["detail"]))
    raw_bytes = source.encode("utf-8")
    return {
        "path": rel_path, "bytes": len(raw_bytes), "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "macros": macros, "macro_count": len(macros), "variant_count": variant_count,
        "max_branch_depth": max_depth, "samplers": samplers, "violations": violations,
        "passed": all(v["severity"] != "error" for v in violations),
    }


def audit_repository(root: Path, tier: str = "low", baseline_path: Path | None = None, top_n: int = 10, macro_whitelist: set[str] | None = None) -> dict[str, Any]:
    resolved_root = root.resolve()
    baseline = load_baseline(baseline_path if baseline_path is not None else resolved_root / "docs" / "P4_SHADER_AUDIT.json")
    results = [
        audit_shader_source(p.read_text(encoding="utf-8", errors="replace"), p.relative_to(resolved_root).as_posix(), tier=tier, baseline=baseline, macro_whitelist=macro_whitelist)
        for p in discover_shader_files(resolved_root)
    ]
    top_culprits = [{"path": r["path"], "macro_count": r["macro_count"], "variant_count": r["variant_count"], "macros": r["macros"]} for r in sorted(results, key=lambda x: (-x["variant_count"], x["path"]))[:top_n]]
    errors = sum(1 for r in results for v in r["violations"] if v["severity"] == "error")
    warnings = sum(1 for r in results for v in r["violations"] if v["severity"] == "warning")
    return {
        "schema": "l193-hlsl-static-audit-v1", "tier": tier, "budgets": TIER_BUDGETS[tier],
        "baseline": {"loaded": baseline["loaded"], "known_missing_registers": baseline["known_missing_registers"]},
        "summary": {
            "total_files": len(results), "passed_files": sum(1 for r in results if r["passed"]),
            "error_count": errors, "warning_count": warnings,
            "total_variants": sum(r["variant_count"] for r in results), "gate_passed": errors == 0,
        },
        "top_variant_culprits": top_culprits, "files": results,
    }


def main(argv: list[str] | None = None) -> int:
    default_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root, help="仓库根目录")
    parser.add_argument("--baseline", type=Path, default=None, help="只读 P4_SHADER_AUDIT.json 基线路径")
    parser.add_argument("--tier", choices=("low", "high"), default="low", help="硬件预算档位")
    parser.add_argument("--top-n", type=int, default=10, help="变体组合 Top-N 排行条数")
    parser.add_argument("--json-out", type=Path, help="输出确定性 JSON 报告路径")
    parser.add_argument("--strict", action="store_true", help="存在错误违规时返回非零退出码")
    args = parser.parse_args(argv)
    report = audit_repository(args.root, tier=args.tier, baseline_path=args.baseline, top_n=args.top_n)
    summ = report["summary"]
    print(f"[L193 Shader Audit] files={summ['total_files']} passed={summ['passed_files']} errors={summ['error_count']} warnings={summ['warning_count']} tier={args.tier}")
    for item in report["files"]:
        for v in item["violations"]:
            print(f"  - {item['path']}:L{v['line']} [{v['severity']}] {v['code']}: {v['detail']}")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return 1 if (args.strict and not summ["gate_passed"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
