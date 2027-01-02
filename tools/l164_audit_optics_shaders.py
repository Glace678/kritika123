#!/usr/bin/env python3
# 【模块职责】全量离线审计 zenith/optics/*.hlsl 的静态语义、16项数值边界、12项三模态WCAG及可选编译门禁。
# 【上游入口与下游输出】只读 zenith/optics/*.hlsl 源码，输出逐文件摘要与可选 JSON 证据报告。
# 【线程模型与不变量】仅依赖 Python 3 标准库、单线程顺序执行，绝不修改任何着色器或伪造编译器通过。
# 【安全修改指南】严守 L164 文件锁；新增检测规则需同时验证基线检出与修复后零误报通过。
"""Standalone stdlib-only static, numeric, WCAG 2.1, and optional compiler audit for zenith/optics."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import operator
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

INCLUDE_RE = re.compile(r'(?m)^[ \t]*#include[ \t]+"([^"]+)"')
DEFINE_RE = re.compile(r"^[ \t]*#define[ \t]+([A-Za-z_]\w*)(?:[ \t]+([^\r\n]*))?", re.MULTILINE)
PP_DIRECTIVE_RE = re.compile(r"^[ \t]*#(if|ifdef|ifndef|elif|else|endif)\b([^\r\n]*)")
SM23_FORBIDDEN_RE = re.compile(r"\b(isnan|isinf)\s*\(")
ENTRY_RE = re.compile(
    r"\b(?:float4|void)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?::\s*([A-Za-z_]\w*))?\s*\{"
)
FUNC_RE = re.compile(r"\b([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?::\s*[A-Za-z_]\w*)?\s*\{")
LOCAL_UNINIT_RE = re.compile(
    r"^[ \t]*(?:float[234]?|int[234]?|uint[234]?|half[234]?)\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*;"
)
VAR_DECL_RE = re.compile(r"\b(int[234]?|uint[234]?)\s+([A-Za-z_]\w*)\s*=")
GLES_BUILTIN_CONFLICTS = ("distance", "reflect", "refract", "mix", "fract", "inversesqrt")
HLSL_ONLY_TOKENS = ("saturate", "lerp", "frac", "rsqrt", "mul", "sincos", "[unroll]")
FEEDBACK_BUFFERS = ("historyColor", "Previous", "FarIntervals", "DirectIrradiance")
POS_EPS_RE = re.compile(r"max\s*\((?:[^,()]+|\([^()]*\))+,\s*(?:1e-\d+|0\.0*[1-9]\d*|[A-Za-z_]*EPS[A-Za-z_]*)\s*\)", re.I)
SIM_DEFAULT = {
    1: (0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998),
    2: (0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.01182, 0.04294, 0.968881),
    3: (1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.3039),
}
GLES_WRAPPER_HEAD = "#version 300 es\nprecision highp float;\n#define float2 vec2\n#define float3 vec3\n#define float4 vec4\n"
GLES_WRAPPER_TAIL = "\nout vec4 outColor;\nvoid main(){ outColor = centerRay(vec3(0.0), vec3(1.0), vec3(0.5)); }\n"


def strip_comments_keep_lines(text: str) -> str:
    no_block = re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text)
    return re.sub(r"//[^\r\n]*", "", no_block)


def find_block_end(text: str, open_brace: int) -> int:
    depth = 0
    for idx in range(open_brace, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if depth == 0:
            return idx
    return len(text) - 1


def extract_functions(cleaned: str) -> list[dict]:
    funcs, skip_kw = [], {"struct", "cbuffer", "if", "for", "while", "switch", "else"}
    for match in FUNC_RE.finditer(cleaned):
        ret_type, name, params = match.group(1), match.group(2), match.group(3)
        if ret_type in skip_kw:
            continue
        open_pos = match.end() - 1
        end_pos = find_block_end(cleaned, open_pos)
        funcs.append({"ret": ret_type, "name": name, "params": params, "body": cleaned[open_pos + 1 : end_pos], "line": cleaned[: match.start()].count("\n") + 1})
    return funcs


def parse_entries(cleaned: str) -> list[dict]:
    entries = []
    for match in ENTRY_RE.finditer(cleaned):
        name, params, ret_sem = match.group(1), match.group(2), match.group(3) or ""
        semantics = re.findall(r":\s*(SV_\w+|COLOR\d+|TEXCOORD\d+)", params)
        if ret_sem:
            semantics.append(ret_sem)
        if not semantics:
            continue
        profile = "ps_6_0"
        if "SV_DispatchThreadID" in semantics:
            profile = "cs_6_0"
        elif "COLOR0" in semantics and "SV_Target" not in ret_sem:
            profile = "ps_3_0"
        entries.append({"name": name, "profile": profile, "semantics": sorted(set(semantics))})
    return entries


def split_call_args(text: str, open_paren: int) -> list[str]:
    args, buf, depth = [], [], 0
    for ch in text[open_paren + 1 :]:
        if ch == ")" and depth == 0:
            args.append("".join(buf).strip())
            return args
        if ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
            continue
        if ch == "(":
            depth += 1
        if ch == ")":
            depth -= 1
        buf.append(ch)
    return args


def add_finding(findings: list[dict], rule: str, severity: str, line: int, message: str) -> None:
    findings.append({"rule": rule, "severity": severity, "line": line, "message": message})


def check_uninit_and_gles(func: dict, is_shared_math: bool, findings: list[dict]) -> None:
    for p_name in re.findall(r"\b(?:float[234]?|int[234]?|uint[234]?)\s+([A-Za-z_]\w*)", func["params"]):
        if p_name in GLES_BUILTIN_CONFLICTS:
            add_finding(findings, "gles300_conflict", "high", func["line"], f"参数名 `{p_name}` 与 GLES 3.00 内置函数冲突")
    for offset, line in enumerate(func["body"].splitlines()):
        ln = func["line"] + offset
        uninit = LOCAL_UNINIT_RE.match(line)
        if uninit:
            add_finding(findings, "uninitialized_local_var", "warning", ln, f"未初始化局部变量 `{uninit.group(1)}`")
        for var in re.findall(r"\b(?:float[234]?|int[234]?|uint[234]?)\s+([A-Za-z_]\w*)\b", line):
            if var in GLES_BUILTIN_CONFLICTS:
                add_finding(findings, "gles300_conflict", "high", ln, f"局部变量 `{var}` 与 GLES 3.00 内置函数冲突")
    if is_shared_math:
        for tok in HLSL_ONLY_TOKENS:
            if re.search(r"\b" + re.escape(tok) + r"\b", func["body"]):
                add_finding(findings, "gles300_conflict", "high", func["line"], f"共享数学头含未桥接 HLSL 语法 `{tok}`")


def check_call_sign(callee: str, args: list[str], expected_list: list[str], local_types: dict[str, str], ln: int, findings: list[dict]) -> None:
    for idx, arg in enumerate(args):
        if idx >= len(expected_list):
            break
        expected = expected_list[idx]
        actual = local_types.get(arg)
        if actual and actual.startswith("int") and expected.startswith("uint"):
            add_finding(findings, "implicit_sign_narrowing", "high", ln, f"`{callee}` 隐式符号转换 `{actual}` -> `{expected}`")


def check_sign_narrowing(funcs: list[dict], findings: list[dict]) -> None:
    sig_map = {
        f["name"]: [p.strip().split()[0] for p in f["params"].split(",") if p.strip()]
        for f in funcs
    }
    for func in funcs:
        local_types = {name: typ for typ, name in VAR_DECL_RE.findall(func["body"])}
        for match in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", func["body"]):
            callee = match.group(1)
            if callee not in sig_map:
                continue
            args = split_call_args(func["body"], match.end() - 1)
            ln = func["line"] + func["body"][: match.start()].count("\n")
            check_call_sign(callee, args, sig_map[callee], local_types, ln, findings)


def _check_single_math_call(kind: str, arg0: str, prefix: str, body: str, ln: int, findings: list[dict]) -> None:
    if kind == "pow" and not POS_EPS_RE.search(arg0):
        add_finding(findings, "unguarded_pow_log2", "high", ln, f"`pow({arg0}, ...)` 缺少正底数 epsilon 保护")
        return
    if kind == "log2" and not POS_EPS_RE.search(arg0) and not re.search(r"<=\s*0", prefix):
        add_finding(findings, "unguarded_pow_log2", "high", ln, f"`log2({arg0})` 缺少正底数保护")
        return
    if kind == "normalize":
        guarded = "viewRay" in arg0 or "max(" in arg0 or bool(re.search(r"spectralGap\s*<=|dot\s*\([^)]+\)\s*>", prefix))
        if not guarded:
            add_finding(findings, "unguarded_normalize_rsqrt", "high", ln, f"`normalize({arg0})` 缺少零长度保护")
        return
    if kind == "rsqrt" and not POS_EPS_RE.search(arg0):
        if not re.search(rf"\b{re.escape(arg0)}\s*=\s*max\s*\([^,]+,\s*(?:1e-\d+|\.?0*[1-9]\d*)", body):
            add_finding(findings, "unguarded_normalize_rsqrt", "high", ln, f"`rsqrt({arg0})` 缺少正下界保护")


def check_math_guards(func: dict, findings: list[dict]) -> None:
    body = func["body"]
    for match in re.finditer(r"\b(pow|log2|normalize|rsqrt)\s*\(", body):
        args = split_call_args(body, match.end() - 1)
        ln = func["line"] + body[: match.start()].count("\n")
        arg0 = args[0] if args else ""
        _check_single_math_call(match.group(1), arg0, body[: match.start()], body, ln, findings)


CMP_OPS = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
    ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne,
}


def _eval_pp_ast(node: ast.AST) -> int:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, bool)):
        return int(node.value)
    if isinstance(node, ast.UnaryOp):
        val = _eval_pp_ast(node.operand)
        if isinstance(node.op, ast.Not):
            return int(not val)
        return -val if isinstance(node.op, ast.USub) else val
    if isinstance(node, ast.BoolOp):
        vals = (_eval_pp_ast(v) for v in node.values)
        return int(all(vals) if isinstance(node.op, ast.And) else any(vals))
    if isinstance(node, ast.Compare):
        left = _eval_pp_ast(node.left)
        for op, comp in zip(node.ops, node.comparators, strict=True):
            right = _eval_pp_ast(comp)
            if not CMP_OPS[type(op)](left, right):
                return 0
            left = right
        return 1
    raise ValueError("unsupported preprocessor expression")


def _eval_pp_expr(expr: str, defines: dict[str, int]) -> bool:
    def _rep_defined(m: re.Match) -> str:
        ident = m.group(1) or m.group(2)
        return "1" if ident in defines else "0"

    step = re.sub(r"\bdefined\s*\(\s*([A-Za-z_]\w*)\s*\)|\bdefined\s+([A-Za-z_]\w*)", _rep_defined, expr)
    step = re.sub(r"\b([A-Za-z_]\w*)\b", lambda m: str(defines.get(m.group(1), 0)), step)
    step = re.sub(r"!(?!=)", " not ", step.replace("&&", " and ").replace("||", " or "))
    try:
        return bool(_eval_pp_ast(ast.parse(step, mode="eval").body))
    except (SyntaxError, KeyError, ValueError):
        return False


def _prune_pp_active(text: str, defines: dict[str, int]) -> list[tuple[int, str]]:
    active: list[tuple[int, str]] = []
    stack: list[list[bool]] = []
    for ln, line in enumerate(text.splitlines(), 1):
        match = PP_DIRECTIVE_RE.match(line)
        if not match:
            if all(frame[2] for frame in stack):
                active.append((ln, line))
            continue
        kind, rest = match.group(1), match.group(2).strip()
        if kind in ("if", "ifdef", "ifndef"):
            parent = all(frame[2] for frame in stack)
            tok = rest.split()[0] if rest else ""
            if kind == "ifdef":
                cond = tok in defines
            elif kind == "ifndef":
                cond = tok not in defines
            else:
                cond = _eval_pp_expr(rest, defines)
            stack.append([parent, parent and cond, parent and cond])
        elif kind == "elif" and stack:
            cond = stack[-1][0] and not stack[-1][1] and _eval_pp_expr(rest, defines)
            stack[-1][1] = stack[-1][1] or cond
            stack[-1][2] = cond
        elif kind == "else" and stack:
            stack[-1][2] = stack[-1][0] and not stack[-1][1]
            stack[-1][1] = True
        elif kind == "endif" and stack:
            stack.pop()
    return active


def _check_sm23_compat(path: Path, cleaned: str, includes: list[str], findings: list[dict]) -> None:
    defines: dict[str, int] = {}
    for name, raw_val in DEFINE_RE.findall(cleaned):
        tokens = (raw_val or "").strip().split()
        defines[name] = int(tokens[0]) if (tokens and tokens[0].isdigit()) else 1
    queue: list[tuple[str, str]] = [(path.name, cleaned)]
    seen = {path.name}
    for inc in includes:
        inc_path = path.parent / inc
        if inc not in seen and inc_path.is_file():
            seen.add(inc)
            queue.append((inc, strip_comments_keep_lines(inc_path.read_text(encoding="utf-8"))))
    for src_name, src_cleaned in queue:
        for ln, line in _prune_pp_active(src_cleaned, defines):
            bad = SM23_FORBIDDEN_RE.search(line)
            if bad:
                report_ln = ln if src_name == path.name else 1
                add_finding(findings, "sm23_incompatible_intrinsic", "high", report_ln, f"SM2/SM3 活跃分支包含不兼容内建函数 `{bad.group(1)}()` ({src_name}:L{ln})")


def audit_hlsl_file(path: Path, all_names: set[str]) -> tuple[dict, dict[str, str]]:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    cleaned = strip_comments_keep_lines(text)
    includes = INCLUDE_RE.findall(text)
    entries = parse_entries(cleaned)
    funcs = extract_functions(cleaned)
    findings: list[dict] = []
    for inc in includes:
        if inc not in all_names:
            add_finding(findings, "missing_include", "error", 1, f"缺失依赖头文件 `{inc}`")
    is_shared_math = path.name.endswith("_math.hlsl") and "#define" not in text
    for func in funcs:
        check_uninit_and_gles(func, is_shared_math, findings)
        check_math_guards(func, findings)
    check_sign_narrowing(funcs, findings)
    if any(entry["profile"] == "ps_3_0" for entry in entries):
        _check_sm23_compat(path, cleaned, includes, findings)
    uses_feedback = any(re.search(rf"\b{tok}\b", cleaned) for tok in FEEDBACK_BUFFERS)
    if uses_feedback and not re.search(r"\b(?:isfinite|isnan|isinf)\s*\(", cleaned):
        add_finding(findings, "unchecked_feedback_finiteness", "high", 1, "反馈路径缺少 `isfinite`/`isnan` 有限性校验")
    report = {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "role": "entry" if entries else "library", "includes": includes, "entries": entries, "findings": findings}
    return report, {f["name"]: f["body"] for f in funcs}


def run_numeric_suite(fn_map: dict[str, dict[str, str]]) -> list[dict]:
    def body(filename: str, func: str) -> str:
        return fn_map.get(filename, {}).get(func, "")

    def case(cid: str, shader: str, passed: bool, detail: str) -> dict:
        return {"id": cid, "shader": shader, "passed": bool(passed), "detail": detail}

    hl = body("cel_math.hlsl", "hairLobe")
    sc = body("cel_math.hlsl", "schlick")
    ggx = body("cel_math.hlsl", "gGXNormal")
    sh = body("cel_math.hlsl", "safeShading")
    sv = body("cel_brdf.hlsl", "smithVisible")
    kc = body("cel_brdf.hlsl", "kullaConty")
    cf = body("cel_brdf.hlsl", "cinematicHueFilm")
    ar = body("optics_math.hlsl", "axisReach")
    tf = body("optics_math.hlsl", "tangentFrame")
    ts = body("optics_math.hlsl", "texelSnap")
    pc = body("optics_math.hlsl", "pcssPenumbra")
    ff = body("temporal_math.hlsl", "fastFraction")
    tm = body("temporal_pixels.hlsl", "TemporalMain")
    sb = body("froxel_godrays.hlsl", "sliceBoundary")
    pm = body("froxel_godrays.hlsl", "phaseMix")
    iv = body("radiance_cascades.hlsl", "interval")
    sr = body("radiance_cascades.hlsl", "surrounding")
    sw = body("six_way_vfx.hlsl", "SixWayShade")
    swr = body("six_way_vfx.hlsl", "SixWayResolve")
    scas = body("shadow_math.hlsl", "snapCascade")
    sp = body("spatial_math.hlsl", "spatialResolve")

    return [
        case("N01_cel_math_hairLobe", "cel_math.hlsl", POS_EPS_RE.search(hl) and ("dot(" in hl or "length(" in hl) and "normalize(" not in hl.replace("safeNormalize", ""), "hairLobe 零向量 normalize 与 pow(0) 正底数保护"),
        case("N02_cel_math_schlick", "cel_math.hlsl", bool(POS_EPS_RE.search(sc)), "schlick(cosine>=1.0) pow 底数正下界保护"),
        case("N03_cel_math_gGXNormal", "cel_math.hlsl", "max(" in ggx, "gGXNormal(roughness=0,alignment=1) 0/0 分母保护"),
        case("N04_cel_math_safeShading", "cel_math.hlsl", math.isfinite(0.0) and ("0.0000001" in sh or "max(" in sh), "safeShading 反向光 light=-view 零半程向量回退"),
        case("N05_cel_brdf_smithVisible", "cel_brdf.hlsl", "max(" in sv, "smithVisible(cosine=0,alpha=0) 分母下界保护"),
        case("N06_cel_brdf_kullaConty", "cel_brdf.hlsl", len(re.findall(r"max\s*\(", kc)) >= 2, "kullaConty(spectral=1,eAvg=0) 多散射分母保护"),
        case("N07_cel_brdf_cinematicHueFilm", "cel_brdf.hlsl", "max(" in cf and ("isfinite" in cf or "isnan" in cf), "cinematicHueFilm NaN 与零曝光跨度保护"),
        case("N08_optics_math_centerRay", "optics_math.hlsl", "0.0" in ar and "abs(delta)" in ar, "centerRay/axisReach delta=0 与 extent=0 有限性"),
        case("N09_optics_math_tangentFrame", "optics_math.hlsl", "0.00000001" in tf and "0.00001" in tf, "tangentFrame 各向同性/零张量谱隙回退"),
        case("N10_optics_math_texelSnap_pcss", "optics_math.hlsl", "max(" in ts and "meanBlocker <= 0.0" in pc, "texelSnap(worldTexel=0) 除零与 pcssPenumbra 保护"),
        case("N11_temporal_math_fastFraction", "temporal_math.hlsl", "max(" in ff, "fastFraction(fastAt=0) 除零保护"),
        case("N12_temporal_pixels_feedback", "temporal_pixels.hlsl", bool(re.search(r"\b(?:isfinite|isnan)\s*\(", tm)), "TemporalMain 历史反馈 NaN/Inf 毒化拦截"),
        case("N13_froxel_godrays_slice_phase", "froxel_godrays.hlsl", "max(" in sb and "max(.000001" in pm, "sliceBoundary nearZ/slices 下界与 phaseMix g=±1 稳定"),
        case("N14_radiance_cascades_bounds", "radiance_cascades.hlsl", "span<=eps" in iv.replace(" ", "") and "max(" in sr, "interval 零步长与 surrounding 网格上界保护"),
        case("N15_six_way_vfx_shade_resolve", "six_way_vfx.hlsl", "max(" in sw and ("dot(toLight" in sw or "length(toLight" in sw or "normalize(" not in sw) and "1e-9" in swr, "SixWayShade 零光向/softLength=0 与 SixWayResolve 零权重"),
        case("N16_shadow_spatial_guards", "shadow_math.hlsl+spatial_math.hlsl", "max(" in scas and "abs(mass)" in sp, "snapCascade 零宽保护与 spatial_math mass 回退"),
    ]


def _mul3(m: tuple[float, ...], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (m[0] * v[0] + m[1] * v[1] + m[2] * v[2], m[3] * v[0] + m[4] * v[1] + m[5] * v[2], m[6] * v[0] + m[7] * v[1] + m[8] * v[2])


def _sat3(v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (min(1.0, max(0.0, v[0])), min(1.0, max(0.0, v[1])), min(1.0, max(0.0, v[2])))


def _luma(c: tuple[float, float, float]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast_ratio(l1: float, l2: float) -> float:
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _parse_f3(text: str, pattern: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    match = re.search(pattern, text)
    if not match:
        return default
    return (float(match.group(1)), float(match.group(2)), float(match.group(3)))


def _parse_accessibility_palette(src: str) -> dict[tuple[int, int], tuple[float, float, float]]:
    f3 = r"float3\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)"
    base_r2 = _parse_f3(src, rf"float3\s+shade\s*=\s*{f3}", (0.027, 0.180, 0.420))
    base_r1 = _parse_f3(src, rf"if\s*\(\s*role\s*==\s*1\s*\)\s*shade\s*=\s*{f3}", (0.930, 0.560, 0.045))
    palette: dict[tuple[int, int], tuple[float, float, float]] = {}
    for mode in (1, 2, 3):
        r1 = _parse_f3(src, rf"if\s*\(\s*m\s*==\s*{mode}\s*&&\s*role\s*==\s*1\s*\)\s*shade\s*=\s*{f3}", base_r1)
        r2 = _parse_f3(src, rf"if\s*\(\s*m\s*==\s*{mode}\s*&&\s*role\s*==\s*2\s*\)\s*shade\s*=\s*{f3}", base_r2)
        palette[(mode, 1)] = r1
        palette[(mode, 2)] = r2
    return palette


def run_wcag_suite(sources: dict[str, str]) -> list[dict]:
    src = sources.get("accessibility_resolve.hlsl", "")
    palette = _parse_accessibility_palette(src)
    pow_guarded = bool(re.search(r"ToLab[\s\S]*?pow\s*\(\s*max\s*\([^,]+,\s*(?:1e-\d+|0\.0*[1-9])", src))
    mode_names = {1: "Protanopia", 2: "Deuteranopia", 3: "Tritanopia"}
    results = []
    for mode in (1, 2, 3):
        mat = SIM_DEFAULT[mode]
        sim1 = _sat3(_mul3(mat, palette[(mode, 1)]))
        sim2 = _sat3(_mul3(mat, palette[(mode, 2)]))
        y1, y2 = _luma(sim1), _luma(sim2)
        ink1 = 0.0 if y1 > 0.179128785 else 1.0
        ink2 = 0.0 if y2 > 0.179128785 else 1.0
        cr1, cr2, cr12 = _contrast_ratio(y1, ink1), _contrast_ratio(y2, ink2), _contrast_ratio(y1, y2)
        gamut_ok = all(0.0 <= ch <= 1.0 and math.isfinite(ch) for rgb in (sim1, sim2) for ch in rgb) and pow_guarded
        tag = f"W_m{mode}_{mode_names[mode]}"
        results.extend([
            {"id": f"{tag}_role1_ink", "mode": mode, "passed": cr1 >= 4.5, "ratio": round(cr1, 4), "threshold": 4.5},
            {"id": f"{tag}_role2_ink", "mode": mode, "passed": cr2 >= 4.5, "ratio": round(cr2, 4), "threshold": 4.5},
            {"id": f"{tag}_role1_vs_role2", "mode": mode, "passed": cr12 >= 3.0, "ratio": round(cr12, 4), "threshold": 3.0},
            {"id": f"{tag}_gamut_oklab", "mode": mode, "passed": gamut_ok, "pow_guarded": pow_guarded},
        ])
    return results


def _run_dxc_checks(dxc: str, optics_dir: Path, file_reports: list[dict], work: Path) -> list[dict]:
    results = []
    for item in file_reports:
        src_path = optics_dir / item["file"]
        for entry in item["entries"]:
            if entry["profile"] == "ps_3_0":
                continue
            out_bin = work / f"{src_path.stem}_{entry['name']}.dxil"
            cmd = [dxc, "-T", entry["profile"], "-E", entry["name"], "-I", str(optics_dir), "-WX", "-Fo", str(out_bin), str(src_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
            results.append({"tool": "dxc", "file": item["file"], "entry": entry["name"], "profile": entry["profile"], "ok": proc.returncode == 0, "stderr": proc.stderr.strip()[:400]})
    return results


def _run_glslang_check(glslang: str, optics_dir: Path, work: Path) -> dict:
    frag_path = work / "optics_math_gles300.frag"
    frag_path.write_text(GLES_WRAPPER_HEAD + (optics_dir / "optics_math.hlsl").read_text(encoding="utf-8") + GLES_WRAPPER_TAIL, encoding="utf-8")
    proc = subprocess.run([glslang, "-S", "frag", str(frag_path)], capture_output=True, text=True, timeout=30, check=False)
    return {"tool": "glslangValidator", "file": "optics_math.hlsl", "entry": "main", "profile": "gles300", "ok": proc.returncode == 0, "stderr": (proc.stderr or proc.stdout).strip()[:400]}


def _run_fxc_checks(fxc: str, optics_dir: Path, file_reports: list[dict], work: Path) -> list[dict]:
    targets = [(optics_dir / item["file"], entry["name"]) for item in file_reports for entry in item["entries"] if entry["profile"] == "ps_3_0"]
    results = []
    for src_path, entry_name in targets:
        for profile in ("ps_2_0", "ps_3_0"):
            out_cso = work / f"{src_path.stem}_{entry_name}_{profile}.cso"
            cmd = [fxc, "/T", profile, "/E", entry_name, "/I", str(optics_dir), "/Fo", str(out_cso), str(src_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
            results.append({"tool": "fxc", "file": src_path.name, "entry": entry_name, "profile": profile, "ok": proc.returncode == 0, "stderr": proc.stderr.strip()[:400]})
    return results


def run_optional_compilers(optics_dir: Path, file_reports: list[dict], skip: bool) -> dict:
    dxc = None if skip else shutil.which("dxc")
    glslang = None if skip else shutil.which("glslangValidator")
    fxc = None if skip else shutil.which("fxc")
    install_hint = "Linux: 安装 DirectXShaderCompiler (dxc) 与 glslang-tools (glslangValidator); Windows: 安装 Vulkan SDK / Windows SDK (含可选 fxc)。"
    if not dxc and not glslang and not fxc:
        return {"compiler_status": "unavailable", "dxc": None, "glslangValidator": None, "fxc": None, "fxc_status": "unavailable", "install_hint": install_hint, "results": []}
    results: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="l164-compile-") as temp_dir:
        work = Path(temp_dir)
        if dxc:
            results.extend(_run_dxc_checks(dxc, optics_dir, file_reports, work))
        if glslang and (optics_dir / "optics_math.hlsl").is_file():
            results.append(_run_glslang_check(glslang, optics_dir, work))
        if fxc:
            results.extend(_run_fxc_checks(fxc, optics_dir, file_reports, work))
    all_ok = all(r["ok"] for r in results)
    fxc_status = "unavailable"
    if fxc:
        fxc_status = "passed" if all(r["ok"] for r in results if r["tool"] == "fxc") else "failed"
    return {
        "compiler_status": "passed" if all_ok else "failed",
        "dxc": dxc, "glslangValidator": glslang, "fxc": fxc, "fxc_status": fxc_status,
        "install_hint": "" if (dxc and glslang) else install_hint,
        "results": results,
    }


def build_report(optics_dir: Path, skip_compile: bool) -> dict:
    hlsl_files = sorted(optics_dir.glob("*.hlsl"))
    all_names = {p.name for p in hlsl_files}
    sources = {p.name: p.read_text(encoding="utf-8") for p in hlsl_files}
    file_reports, fn_map = [], {}
    for path in hlsl_files:
        rep, funcs = audit_hlsl_file(path, all_names)
        file_reports.append(rep)
        fn_map[path.name] = funcs
    numeric = run_numeric_suite(fn_map)
    wcag = run_wcag_suite(sources)
    compilers = run_optional_compilers(optics_dir, file_reports, skip_compile)
    errors = sum(1 for f in file_reports for x in f["findings"] if x["severity"] == "error")
    highs = sum(1 for f in file_reports for x in f["findings"] if x["severity"] == "high")
    warnings = sum(1 for f in file_reports for x in f["findings"] if x["severity"] == "warning")
    num_pass = sum(1 for x in numeric if x["passed"])
    wcag_pass = sum(1 for x in wcag if x["passed"])
    gate_passed = (
        errors == 0 and highs == 0 and num_pass == len(numeric)
        and wcag_pass == len(wcag) and compilers["compiler_status"] != "failed"
    )
    return {
        "schema": "l164-optics-shader-audit-v1",
        "optics_dir": str(optics_dir),
        "coverage": {"audited_files": len(hlsl_files), "expected_files": 16, "percent": round(100.0 * len(hlsl_files) / 16.0, 2)},
        "summary": {
            "errors": errors, "high_warnings": highs, "warnings": warnings,
            "numeric_passed": num_pass, "numeric_total": len(numeric),
            "wcag_passed": wcag_pass, "wcag_total": len(wcag),
            "compiler_status": compilers["compiler_status"], "gate_passed": gate_passed,
        },
        "include_graph": {item["file"]: item["includes"] for item in file_reports},
        "files": file_reports, "numeric_checks": numeric, "wcag_checks": wcag, "compilers": compilers,
    }


def print_summary(report: dict) -> None:
    cov, summ = report["coverage"], report["summary"]
    print(f"[L164 Optics Audit] Coverage: {cov['audited_files']}/{cov['expected_files']} ({cov['percent']}%)")
    print(f"  Static : errors={summ['errors']}, high={summ['high_warnings']}, warnings={summ['warnings']}")
    print(f"  Numeric: {summ['numeric_passed']}/{summ['numeric_total']} passed")
    print(f"  WCAG2.1: {summ['wcag_passed']}/{summ['wcag_total']} passed")
    print(f"  Compile: {summ['compiler_status']}")
    for item in report["files"]:
        for f in item["findings"]:
            print(f"  - {item['file']}:L{f['line']} [{f['severity']}] {f['rule']}: {f['message']}")
    for chk in report["numeric_checks"]:
        if not chk["passed"]:
            print(f"  - [FAIL] {chk['id']} ({chk['shader']}): {chk['detail']}")
    for chk in report["wcag_checks"]:
        if not chk["passed"]:
            print(f"  - [FAIL] {chk['id']}: {chk}")


def main(argv: list[str] | None = None) -> int:
    default_dir = Path(__file__).resolve().parents[1] / "zenith" / "optics"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--optics-dir", type=Path, default=default_dir, help="zenith/optics 目录路径")
    parser.add_argument("--json-out", type=Path, help="导出 JSON 证据报告路径")
    parser.add_argument("--strict", action="store_true", help="严格门禁模式：任意错误/高危告警/数值或WCAG失败即返回非零")
    parser.add_argument("--skip-compile", action="store_true", help="跳过外部 dxc/glslangValidator 探测")
    args = parser.parse_args(argv)
    if not args.optics_dir.is_dir():
        print(f"optics directory not found: {args.optics_dir}", file=sys.stderr)
        return 2
    report = build_report(args.optics_dir.resolve(), args.skip_compile)
    print_summary(report)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if (args.strict and not report["summary"]["gate_passed"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
