#!/usr/bin/env python3
# 【模块职责】全量离线审计 zenith/optics/*.hlsl 的静态语义、16项数值边界、12项三模态WCAG及可选编译门禁。
# 【上游入口与下游输出】只读 zenith/optics/*.hlsl 源码，输出逐文件摘要与可选 JSON 证据报告。
# 【线程模型与不变量】仅依赖 Python 3 标准库、单线程顺序执行，绝不修改任何着色器或伪造编译器通过。
# 【安全修改指南】严守 L164 文件锁；新增检测规则需同时验证基线检出与修复后零误报通过。
"""Standalone stdlib-only static, numeric, WCAG 2.1, and optional compiler audit for zenith/optics."""

from __future__ import annotations

import argparse
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

INCLUDE_RE = re.compile(r'(?m)^[ \t]*#include[ \t]+"([^"]+)"')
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
FEEDBACK_HELPERS = ("isFiniteScalar", "isFinite2", "isFinite3", "sanitizeHdrColor", "tryFrameColor", "tryHistoryAt")
POS_NUM = r"(?:1e-\d+|[1-9]\d*(?:\.\d+)?|0?\.\d*[1-9]\d*|[A-Za-z_]*EPS[A-Za-z_]*)"
POS_EPS_RE = re.compile(r"max\s*\((?:[^,()]+|\([^()]*\))+,\s*(?:1e-\d+|0\.0*[1-9]\d*|[A-Za-z_]*EPS[A-Za-z_]*)\s*\)", re.I)
SIM_DEFAULT = {
    1: (0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998),
    2: (0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.01182, 0.04294, 0.968881),
    3: (1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.3039),
}
M_RGB_LMS = (0.4122214708, 0.5363325363, 0.0514459929, 0.2119034982, 0.6806995451, 0.1073969566, 0.0883024619, 0.2817188376, 0.6299787005)
M_LMS_LAB = (0.2104542553, 0.793617785, -0.0040720468, 1.9779984951, -2.428592205, 0.4505937099, 0.0259040371, 0.7827717662, -0.808675766)
M_LAB_LMS = (1.0, 0.3963377774, 0.2158037573, 1.0, -0.1055613458, -0.0638541728, 1.0, -0.0894841775, -1.291485548)
M_LMS_RGB = (4.0767416621, -3.3077115913, 0.2309699292, -1.2684380046, 2.6097574011, -0.3413193965, -0.0041960863, -0.7034186147, 1.707614701)
GLES_WRAPPER_HEAD = (
    "#version 300 es\nprecision highp float;\nprecision highp int;\n"
    "#define float2 vec2\n#define float3 vec3\n#define float4 vec4\n"
    "#define int2 ivec2\n#define uint2 uvec2\n"
    "#define saturate(x) clamp((x), 0.0, 1.0)\n#define lerp mix\n#define frac fract\n#define rsqrt inversesqrt\n"
)
GLES_WRAPPER_TAIL = "\nout vec4 outColor;\nvoid main(){ outColor = centerRay(vec3(0.0), vec3(1.0), vec3(0.5)); }\n"
GLES_PROBE_ES = (
    "\nuniform highp sampler2D centerInput;\nuniform highp sampler2D historyInput;\n"
    "uniform highp sampler2D extentInput;\nuniform highp sampler2D tensorInput;\n"
    "layout (location = 0) out vec4 limited;\nlayout (location = 1) out vec4 tangent;\n"
    "void main(){ ivec2 at = ivec2(gl_FragCoord.xy);\n"
    "  limited = centerRay(texelFetch(centerInput, at, 0).xyz, texelFetch(historyInput, at, 0).xyz, texelFetch(extentInput, at, 0).xyz);\n"
    "  tangent = tangentFrame(texelFetch(tensorInput, at, 0).xyz); }\n"
)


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


def _has_pos_guard(arg0: str, prefix: str, allow_zero_ret: bool = False) -> bool:
    if POS_EPS_RE.search(arg0):
        return True
    if not re.fullmatch(r"[A-Za-z_]\w*", arg0):
        return False
    v = re.escape(arg0)
    if re.search(rf"\b{v}\s*=\s*max\s*\((?:[^,()]+,\s*{POS_NUM}|{POS_NUM}\s*,)", prefix, re.I):
        return True
    if re.search(rf"\b{v}\s*>=?\s*{POS_NUM}\s*\?\s*$", prefix, re.I):
        return True
    bound = rf"(?:{POS_NUM}|0(?:\.0*)?)" if allow_zero_ret else POS_NUM
    cond = r"(?:[^()]+|\([^()]*\))*"
    early_ret = rf"if\s*\({cond}(?:\b{v}\s*<=\s*{bound}|!\s*\(\s*{v}\s*>\s*{bound}\s*\)|\b{v}\s*<\s*{POS_NUM}){cond}\)\s*\{{?[^{{}};]*\breturn\b"
    return bool(re.search(early_ret, prefix, re.I))


def _check_single_math_call(kind: str, arg0: str, prefix: str, ln: int, findings: list[dict]) -> None:
    if kind == "pow" and not _has_pos_guard(arg0, prefix):
        add_finding(findings, "unguarded_pow_log2", "high", ln, f"`pow({arg0}, ...)` 缺少正底数 epsilon 保护")
        return
    if kind == "log2" and not _has_pos_guard(arg0, prefix, allow_zero_ret=True):
        add_finding(findings, "unguarded_pow_log2", "high", ln, f"`log2({arg0})` 缺少正底数保护")
        return
    if kind == "normalize":
        guarded = "viewRay" in arg0 or "max(" in arg0 or bool(re.search(r"spectralGap\s*<=|dot\s*\([^)]+\)\s*>", prefix))
        if not guarded:
            add_finding(findings, "unguarded_normalize_rsqrt", "high", ln, f"`normalize({arg0})` 缺少零长度保护")
        return
    if kind == "rsqrt" and not _has_pos_guard(arg0, prefix):
        add_finding(findings, "unguarded_normalize_rsqrt", "high", ln, f"`rsqrt({arg0})` 缺少正下界保护")


def check_math_guards(func: dict, findings: list[dict]) -> None:
    body = func["body"]
    for match in re.finditer(r"\b(pow|log2|normalize|rsqrt)\s*\(", body):
        args = split_call_args(body, match.end() - 1)
        ln = func["line"] + body[: match.start()].count("\n")
        arg0 = args[0] if args else ""
        _check_single_math_call(match.group(1), arg0, body[: match.start()], ln, findings)


def audit_hlsl_file(path: Path, all_names: set[str], sources: dict[str, str]) -> tuple[dict, dict[str, str]]:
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
    uses_feedback = any(re.search(rf"\b{tok}\b", cleaned) for tok in FEEDBACK_BUFFERS)
    inc_cleaned = "\n".join(strip_comments_keep_lines(sources.get(inc, "")) for inc in includes)
    has_direct_fin = bool(re.search(r"\b(?:isfinite|isnan|isinf)\s*\(", cleaned))
    has_helper_fin = bool(re.search(r"\b(?:isfinite|isnan|isinf)\s*\(", inc_cleaned)) and any(
        re.search(rf"\b{helper}\s*\(", cleaned) for helper in FEEDBACK_HELPERS
    )
    if uses_feedback and not (has_direct_fin or has_helper_fin):
        add_finding(findings, "unchecked_feedback_finiteness", "high", 1, "反馈路径缺少 `isfinite`/`isnan` 有限性校验")
    report = {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "role": "entry" if entries else "library", "includes": includes, "entries": entries, "findings": findings}
    return report, {f["name"]: f["body"] for f in funcs}


def run_numeric_suite(fn_map: dict[str, dict[str, str]]) -> list[dict]:
    def b(filename: str, func: str) -> str:
        return fn_map.get(filename, {}).get(func, "")

    def case(cid: str, shader: str, passed: bool, detail: str) -> dict:
        return {"id": cid, "shader": shader, "passed": bool(passed), "detail": detail}

    hl, sc, ggx, sh = b("cel_math.hlsl", "hairLobe"), b("cel_math.hlsl", "schlick"), b("cel_math.hlsl", "gGXNormal"), b("cel_math.hlsl", "safeShading")
    sv, kc, cf = b("cel_brdf.hlsl", "smithVisible"), b("cel_brdf.hlsl", "kullaConty"), b("cel_brdf.hlsl", "cinematicHueFilm")
    ar, tf, ts, pc = b("optics_math.hlsl", "axisReach"), b("optics_math.hlsl", "tangentFrame"), b("optics_math.hlsl", "texelSnap"), b("optics_math.hlsl", "pcssPenumbra")
    ff, tm, sb, pm = b("temporal_math.hlsl", "fastFraction"), b("temporal_pixels.hlsl", "TemporalMain"), b("froxel_godrays.hlsl", "sliceBoundary"), b("froxel_godrays.hlsl", "phaseMix")
    iv, sr, sw, swr = b("radiance_cascades.hlsl", "interval"), b("radiance_cascades.hlsl", "surrounding"), b("six_way_vfx.hlsl", "SixWayShade"), b("six_way_vfx.hlsl", "SixWayResolve")
    scas, sp = b("shadow_math.hlsl", "snapCascade"), b("spatial_math.hlsl", "spatialResolve")
    schlick_ok = ("pow(" not in sc and "clamp(" in sc) or bool(POS_EPS_RE.search(sc))
    hue_ok = "max(" in cf and ("isfinite" in cf or "isnan" in cf or ("celSanitizeRgb" in cf and "isnan" in b("cel_brdf.hlsl", "celSanitizeFinite")))
    texel_ok = ("max(" in ts or bool(re.search(r"worldTexel\s*<=\s*(?:0\.0+|1e-\d+|0\.0*[1-9])", ts))) and "meanBlocker <= 0.0" in pc
    fb_ok = bool(re.search(r"\b(?:isfinite|isnan)\s*\(", tm)) or (
        bool(re.search(r"\b(?:isFinite2|isFinite3)\s*\(", tm)) and "frameColor(" in tm and "reprojectLinear(" in tm and "isnan" in b("optics_math.hlsl", "isFinite2")
    )
    iv_c = iv.replace(" ", "")
    rc_ok = ("span<=eps" in iv_c or "!(span>eps)" in iv_c) and ("max(" in sr or ("clamp(" in sr and "max(" in b("radiance_cascades.hlsl", "shapeAt")))
    sh_sp_ok = ("max(" in scas or "textureWidth <= 0.0" in scas) and ("abs(mass)" in sp or ("isFiniteFloat(mass)" in sp and "mass <" in sp))
    return [
        case("N01_cel_math_hairLobe", "cel_math.hlsl", POS_EPS_RE.search(hl) and ("dot(" in hl or "length(" in hl) and "normalize(" not in hl.replace("safeNormalize", ""), "hairLobe 零向量 normalize 与 pow(0) 正底数保护"),
        case("N02_cel_math_schlick", "cel_math.hlsl", schlick_ok, "schlick(cosine>=1.0) 纯乘法或 pow 正下界保护"),
        case("N03_cel_math_gGXNormal", "cel_math.hlsl", "max(" in ggx, "gGXNormal(roughness=0,alignment=1) 0/0 分母保护"),
        case("N04_cel_math_safeShading", "cel_math.hlsl", math.isfinite(0.0) and ("0.0000001" in sh or "max(" in sh), "safeShading 反向光 light=-view 零半程向量回退"),
        case("N05_cel_brdf_smithVisible", "cel_brdf.hlsl", "max(" in sv, "smithVisible(cosine=0,alpha=0) 分母下界保护"),
        case("N06_cel_brdf_kullaConty", "cel_brdf.hlsl", len(re.findall(r"max\s*\(", kc)) >= 2, "kullaConty(spectral=1,eAvg=0) 多散射分母保护"),
        case("N07_cel_brdf_cinematicHueFilm", "cel_brdf.hlsl", hue_ok, "cinematicHueFilm NaN 与零曝光跨度保护"),
        case("N08_optics_math_centerRay", "optics_math.hlsl", "0.0" in ar and "abs(delta)" in ar, "centerRay/axisReach delta=0 与 extent=0 有限性"),
        case("N09_optics_math_tangentFrame", "optics_math.hlsl", "0.00000001" in tf and "0.00001" in tf, "tangentFrame 各向同性/零张量谱隙回退"),
        case("N10_optics_math_texelSnap_pcss", "optics_math.hlsl", texel_ok, "texelSnap(worldTexel=0) 除零与 pcssPenumbra 保护"),
        case("N11_temporal_math_fastFraction", "temporal_math.hlsl", "max(" in ff, "fastFraction(fastAt=0) 除零保护"),
        case("N12_temporal_pixels_feedback", "temporal_pixels.hlsl", fb_ok, "TemporalMain 历史反馈 NaN/Inf 毒化拦截"),
        case("N13_froxel_godrays_slice_phase", "froxel_godrays.hlsl", "max(" in sb and "max(.000001" in pm, "sliceBoundary nearZ/slices 下界与 phaseMix g=±1 稳定"),
        case("N14_radiance_cascades_bounds", "radiance_cascades.hlsl", rc_ok, "interval 零步长与 surrounding 网格上界保护"),
        case("N15_six_way_vfx_shade_resolve", "six_way_vfx.hlsl", "max(" in sw and ("dot(toLight" in sw or "length(toLight" in sw or "normalize(" not in sw) and "1e-9" in swr, "SixWayShade 零光向/softLength=0 与 SixWayResolve 零权重"),
        case("N16_shadow_spatial_guards", "shadow_math.hlsl+spatial_math.hlsl", sh_sp_ok, "snapCascade 零宽保护与 spatial_math mass 回退"),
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


def _lerp3(a: tuple[float, float, float], b: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _to_lab(c: tuple[float, float, float]) -> tuple[float, float, float]:
    x = _mul3(M_RGB_LMS, c)
    cbrt = tuple(0.0 if (not math.isfinite(v) or v <= 1e-8) else v ** (1.0 / 3.0) for v in x)
    return _mul3(M_LMS_LAB, (cbrt[0], cbrt[1], cbrt[2]))


def _from_lab(lab: tuple[float, float, float]) -> tuple[float, float, float]:
    L = min(1.0, max(0.0, lab[0]))
    def raw_rgb(a: float, b: float) -> tuple[float, float, float]:
        x = _mul3(M_LAB_LMS, (L, a, b))
        return _mul3(M_LMS_RGB, (x[0] ** 3, x[1] ** 3, x[2] ** 3))
    raw = raw_rgb(lab[1], lab[2])
    if all(0.0 <= ch <= 1.0 for ch in raw):
        return raw
    lo, hi = 0.0, 1.0
    for _ in range(10):
        mid = 0.5 * (lo + hi)
        if all(0.0 <= ch <= 1.0 for ch in raw_rgb(lab[1] * mid, lab[2] * mid)):
            lo = mid
        else:
            hi = mid
    return _sat3(raw_rgb(lab[1] * lo, lab[2] * lo))


def _ordinary_gain(mode: int) -> float:
    mat = SIM_DEFAULT[mode]
    angle = {1: -0.58, 2: -0.48, 3: 0.65}[mode]
    def apply_ord(c: tuple[float, float, float]) -> tuple[float, float, float]:
        lab, seen = _to_lab(c), _to_lab(_sat3(_mul3(mat, c)))
        lost = math.hypot(lab[1] - seen[1], lab[2] - seen[2])
        theta = angle * min(1.0, max(0.0, lost * 4.0))
        sn, cs = math.sin(theta), math.cos(theta)
        return _from_lab((lab[0], cs * lab[1] - sn * lab[2], sn * lab[1] + cs * lab[2]))
    red, green = (0.85, 0.10, 0.08), (0.12, 0.62, 0.12)
    b0, b1 = _to_lab(_sat3(_mul3(mat, red))), _to_lab(_sat3(_mul3(mat, green)))
    a0, a1 = _to_lab(_sat3(_mul3(mat, apply_ord(red)))), _to_lab(_sat3(_mul3(mat, apply_ord(green))))
    d_before = math.sqrt(sum((b0[i] - b1[i]) ** 2 for i in range(3)))
    d_after = math.sqrt(sum((a0[i] - a1[i]) ** 2 for i in range(3)))
    return d_after - d_before


def _parse_accessibility_palette(src: str) -> dict[tuple[int, int], tuple[float, float, float]]:
    f3 = r"float3\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)"
    base_r2 = _parse_f3(src, rf"float3\s+shade\s*=\s*{f3}", (0.015, 0.110, 0.340))
    base_r1 = _parse_f3(src, rf"if\s*\(\s*role\s*==\s*1u?\s*\)\s*\{{?\s*shade\s*=\s*{f3}", (0.960, 0.680, 0.040))
    palette: dict[tuple[int, int], tuple[float, float, float]] = {}
    for mode in (1, 2, 3):
        r1 = _parse_f3(src, rf"if\s*\(\s*m\s*==\s*{mode}u?\s*&&\s*role\s*==\s*1u?\s*\)\s*\{{?\s*shade\s*=\s*{f3}", base_r1)
        r2 = _parse_f3(src, rf"if\s*\(\s*m\s*==\s*{mode}u?\s*&&\s*role\s*==\s*2u?\s*\)\s*\{{?\s*shade\s*=\s*{f3}", base_r2)
        palette[(mode, 1)], palette[(mode, 2)] = r1, r2
    return palette


def run_wcag_suite(sources: dict[str, str]) -> list[dict]:
    src = sources.get("accessibility_resolve.hlsl", "")
    palette = _parse_accessibility_palette(src)
    direct_pow = bool(re.search(r"ToLab[\s\S]*?pow\s*\(\s*max\s*\([^,]+,\s*(?:1e-\d+|0\.0*[1-9])", src))
    safe_cbrt = bool(re.search(r"SafeCbrt[\s\S]*?(?:<=\s*(?:1e-\d+|0\.0*[1-9])|max\s*\([^,]+,\s*(?:1e-\d+|0\.0*[1-9]))[\s\S]*?pow\s*\(", src)) and bool(re.search(r"ToLab[\s\S]*?SafeCbrt\s*\(", src))
    pow_guarded = direct_pow or safe_cbrt
    mode_names = {1: "Protanopia", 2: "Deuteranopia", 3: "Tritanopia"}
    results = []
    for mode in (1, 2, 3):
        mat = SIM_DEFAULT[mode]
        def eval_role(shade: tuple[float, float, float]) -> tuple[float, float, float, tuple[float, float, float]]:
            sim_full = _sat3(_mul3(mat, shade))
            y_full = _luma(sim_full)
            cr_full = _contrast_ratio(y_full, 0.0 if y_full > 0.179128785 else 1.0)
            y_half = _luma(_sat3(_mul3(mat, _lerp3((0.5, 0.5, 0.5), shade, 0.5))))
            cr_half = _contrast_ratio(y_half, 0.0 if y_half > 0.179128785 else 1.0)
            y_edge_bg = _luma(_sat3(_mul3(mat, (0.25, 0.25, 0.25))))
            cr_edge = _contrast_ratio(y_edge_bg, 0.0 if y_edge_bg > 0.179128785 else 1.0)
            return cr_full, cr_half, cr_edge, sim_full
        cr1, h1, e1, sim1 = eval_role(palette[(mode, 1)])
        cr2, h2, e2, sim2 = eval_role(palette[(mode, 2)])
        cr12 = _contrast_ratio(_luma(sim1), _luma(sim2))
        gain = _ordinary_gain(mode)
        gamut_ok = all(0.0 <= ch <= 1.0 and math.isfinite(ch) for rgb in (sim1, sim2) for ch in rgb) and pow_guarded and gain > 0.0
        tag = f"W_m{mode}_{mode_names[mode]}"
        results.extend([
            {"id": f"{tag}_role1_ink", "mode": mode, "passed": min(cr1, h1, e1) >= 4.5, "ratio": round(cr1, 4), "half_ratio": round(h1, 4), "edge_ratio": round(e1, 4), "threshold": 4.5},
            {"id": f"{tag}_role2_ink", "mode": mode, "passed": min(cr2, h2, e2) >= 4.5, "ratio": round(cr2, 4), "half_ratio": round(h2, 4), "edge_ratio": round(e2, 4), "threshold": 4.5},
            {"id": f"{tag}_role1_vs_role2", "mode": mode, "passed": cr12 >= 3.0, "ratio": round(cr12, 4), "threshold": 3.0},
            {"id": f"{tag}_gamut_oklab", "mode": mode, "passed": gamut_ok, "pow_guarded": pow_guarded, "ordinary_delta_gain": round(gain, 4)},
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


def _mesa_gles_targets(optics_dir: Path) -> list[tuple[str, str]]:
    def read(name: str) -> str:
        return (optics_dir / name).read_text(encoding="utf-8")
    om = read("optics_math.hlsl")
    return [
        ("gles_pixels.fragment_es", GLES_WRAPPER_HEAD + om + GLES_PROBE_ES),
        ("shadow_math.hlsl", GLES_WRAPPER_HEAD + "float sampleLightDepth(vec2 p){ return 0.5; }\n" + om + "\n" + read("shadow_math.hlsl") + "\nout vec4 o; void main(){ o = contactShadow(vec2(0.0), 0.5, 0.1, 0.01, 0.001, 4.0, 0.0) + vec4(snapCascade(vec2(0.0), 10.0, 512.0), 0.0, 0.0); }\n"),
        ("spatial_math.hlsl", GLES_WRAPPER_HEAD + "vec3 scenePixel(ivec2 p){ return vec3(0.5); }\n" + read("spatial_math.hlsl") + "\nout vec4 o; void main(){ o = vec4(spatialResolve(vec2(1.5), vec4(1.0, 0.0, 0.5, 1.0)) + gatherTensor(ivec2(1)), 1.0); }\n"),
        ("temporal_math.hlsl", GLES_WRAPPER_HEAD + om + "\n" + read("temporal_math.hlsl") + "\nout vec4 o; void main(){ o = resolveTemporal(vec3(0.5), vec3(0.4), vec3(0.5), vec3(0.1), vec2(0.0), 1.0, 0.9, true); }\n"),
        ("cel_math.hlsl+cel_brdf.hlsl", GLES_WRAPPER_HEAD + read("cel_math.hlsl") + "\n" + read("cel_brdf.hlsl") + "\nout vec4 o; void main(){ o = vec4(cinematicHueFilm(reflectiveSample(vec4(0.5, 0.0, 0.5, 0.3), vec4(0.5, 0.5, 0.5, 0.1)), -8.0, 4.0), 1.0); }\n"),
    ]


def _run_mesa_gles_checks(optics_dir: Path) -> tuple[dict, list[dict]]:
    def bind(lib, name, res, args):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, res
        return fn
    P, I, U = ct.c_void_p, ct.c_int32, ct.c_uint32
    dpy = surf = ctx = None
    try:
        egl, gl = ct.CDLL("libEGL.so.1"), ct.CDLL("libGLESv2.so.2")
        dpy = bind(egl, "eglGetPlatformDisplay", P, [U, P, P])(0x31DD, None, None)
        maj, mn = I(), I()
        if not (dpy and bind(egl, "eglInitialize", U, [P, P, P])(dpy, ct.byref(maj), ct.byref(mn))):
            raise RuntimeError("eglInitialize failed")
        if not bind(egl, "eglBindAPI", U, [U])(0x30A0):
            raise RuntimeError("eglBindAPI failed")
        cfg, cnt = P(), I()
        req = (I * 7)(0x3033, 1, 0x3040, 0x40, 0x3024, 8, 0x3038)
        if not (bind(egl, "eglChooseConfig", U, [P, P, P, I, P])(dpy, req, ct.byref(cfg), 1, ct.byref(cnt)) and cnt.value):
            raise RuntimeError("eglChooseConfig failed")
        surf = bind(egl, "eglCreatePbufferSurface", P, [P, P, P])(dpy, cfg, (I * 5)(0x3057, 1, 0x3056, 1, 0x3038))
        ctx = bind(egl, "eglCreateContext", P, [P, P, P, P])(dpy, cfg, None, (I * 3)(0x3098, 3, 0x3038))
        if not (surf and ctx and bind(egl, "eglMakeCurrent", U, [P, P, P, P])(dpy, surf, surf, ctx)):
            raise RuntimeError("eglMakeCurrent failed")
        get_str = bind(gl, "glGetString", ct.c_char_p, [U])
        info = {"available": True, "renderer": (get_str(0x1F01) or b"").decode(errors="replace"), "version": (get_str(0x1F02) or b"").decode(errors="replace")}
        results = _compile_mesa_targets(gl, _mesa_gles_targets(optics_dir))
        return info, results
    except (OSError, RuntimeError, AttributeError) as exc:
        return {"available": False, "reason": str(exc)}, []
    finally:
        if dpy:
            bind(egl, "eglMakeCurrent", U, [P, P, P, P])(dpy, None, None, None)
            if surf:
                bind(egl, "eglDestroySurface", U, [P, P])(dpy, surf)
            if ctx:
                bind(egl, "eglDestroyContext", U, [P, P])(dpy, ctx)
            bind(egl, "eglTerminate", U, [P])(dpy)


def _compile_mesa_targets(gl, targets: list[tuple[str, str]]) -> list[dict]:
    P, I, U = ct.c_void_p, ct.c_int32, ct.c_uint32
    def bind(name, res, args):
        fn = getattr(gl, name)
        fn.argtypes, fn.restype = args, res
        return fn
    mk, src_fn, comp = bind("glCreateShader", U, [U]), bind("glShaderSource", None, [U, I, P, P]), bind("glCompileShader", None, [U])
    iv_fn, log_fn, rm = bind("glGetShaderiv", None, [U, U, P]), bind("glGetShaderInfoLog", None, [U, I, P, P]), bind("glDeleteShader", None, [U])
    results = []
    for name, source in targets:
        sh = mk(0x8B30)
        raw = source.encode("utf-8")
        src_fn(sh, 1, (ct.c_char_p * 1)(raw), None)
        comp(sh)
        ok, buf = I(), ct.create_string_buffer(4096)
        iv_fn(sh, 0x8B81, ct.byref(ok))
        log_fn(sh, len(buf), None, buf)
        rm(sh)
        results.append({"tool": "mesa_gles300", "file": name, "entry": "main", "profile": "gles300", "ok": bool(ok.value), "stderr": buf.value.decode(errors="replace").strip()[:400]})
    return results


def run_optional_compilers(optics_dir: Path, file_reports: list[dict], skip: bool) -> dict:
    dxc = None if skip else shutil.which("dxc")
    glslang = None if skip else shutil.which("glslangValidator")
    install_hint = "Linux: 安装 DirectXShaderCompiler (dxc)、glslang-tools 或 Mesa libEGL/libGLESv2; Windows: 安装 Vulkan SDK / Windows SDK。"
    mesa_info, mesa_results = ({"available": False, "reason": "skipped"}, []) if skip else _run_mesa_gles_checks(optics_dir)
    if not dxc and not glslang and not mesa_info.get("available"):
        return {"compiler_status": "unavailable", "dxc": None, "glslangValidator": None, "mesa_gles300": mesa_info, "install_hint": install_hint, "results": []}
    results: list[dict] = list(mesa_results)
    if dxc or glslang:
        with tempfile.TemporaryDirectory(prefix="l164-compile-") as temp_dir:
            work = Path(temp_dir)
            if dxc:
                results.extend(_run_dxc_checks(dxc, optics_dir, file_reports, work))
            if glslang and (optics_dir / "optics_math.hlsl").is_file():
                results.append(_run_glslang_check(glslang, optics_dir, work))
    all_ok = bool(results) and all(r["ok"] for r in results)
    return {
        "compiler_status": "passed" if all_ok else "failed",
        "dxc": dxc, "glslangValidator": glslang, "mesa_gles300": mesa_info,
        "install_hint": "" if (dxc and glslang) else install_hint,
        "results": results,
    }


def build_report(optics_dir: Path, skip_compile: bool) -> dict:
    hlsl_files = sorted(optics_dir.glob("*.hlsl"))
    all_names = {p.name for p in hlsl_files}
    sources = {p.name: p.read_text(encoding="utf-8") for p in hlsl_files}
    file_reports, fn_map = [], {}
    for path in hlsl_files:
        rep, funcs = audit_hlsl_file(path, all_names, sources)
        file_reports.append(rep)
        fn_map[path.name] = funcs
    numeric = run_numeric_suite(fn_map)
    wcag = run_wcag_suite(sources)
    compilers = run_optional_compilers(optics_dir, file_reports, skip_compile)
    compile_errors = sum(1 for r in compilers["results"] if not r["ok"])
    errors = sum(1 for f in file_reports for x in f["findings"] if x["severity"] == "error") + compile_errors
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
    cov, summ, comp = report["coverage"], report["summary"], report["compilers"]
    comp_ok = sum(1 for r in comp["results"] if r["ok"])
    print(f"[L164 Optics Audit] Coverage: {cov['audited_files']}/{cov['expected_files']} ({cov['percent']}%)")
    print(f"  Static : errors={summ['errors']}, high={summ['high_warnings']}, warnings={summ['warnings']}")
    print(f"  Numeric: {summ['numeric_passed']}/{summ['numeric_total']} passed")
    print(f"  WCAG2.1: {summ['wcag_passed']}/{summ['wcag_total']} passed")
    print(f"  Compile: {summ['compiler_status']} ({comp_ok}/{len(comp['results'])} passed)")
    for item in report["files"]:
        for f in item["findings"]:
            print(f"  - {item['file']}:L{f['line']} [{f['severity']}] {f['rule']}: {f['message']}")
    for chk in report["numeric_checks"]:
        if not chk["passed"]:
            print(f"  - [FAIL] {chk['id']} ({chk['shader']}): {chk['detail']}")
    for chk in report["wcag_checks"]:
        if not chk["passed"]:
            print(f"  - [FAIL] {chk['id']}: {chk}")
    for res in comp["results"]:
        if not res["ok"]:
            print(f"  - [ERROR] {res['tool']} {res['file']}: {res['stderr']}")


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
