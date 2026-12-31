# 【模块职责】只读分析脸部 SDF 着色器的采样器、通道与跨卡兼容告警。
# 【输入输出】接收实际 FX 文件；语义、长度与 SHA-256 均取自同一份字节快照。
# 【不变量】保留文件的真实换行和摘要；不写原件，也不把建议级告警提升为阻断。
# 【验证】运行 shaders/p9_water/test_l165_shader_compat.py 的正常审计与修复对照。

import hashlib
import re

from p4_engine import BASE, no_links, require

ENTRY = re.compile(r"\bPixelShader\s*=\s*compile\s+(ps_[0-9_a-z]+)\s+([A-Za-z_]\w*)\s*\(")
VS_ENTRY = re.compile(r"\bVertexShader\s*=\s*compile\s+(vs_[0-9_a-z]+)\s+([A-Za-z_]\w*)\s*\(")
SAMPLER_DECL = re.compile(r"\b(sampler(?:1D|2D|3D|CUBE)?)\s+([A-Za-z_]\w*)([^=;{}]*)[=;]")
SAMPLER_REG = re.compile(r":\s*register\s*\(\s*(s\d+)\s*\)", re.I)
EDGE_GAIN_DECL = re.compile(r"\bfloat\s+EdgeGain\b")
EDGE_GAIN_GUARD = re.compile(r"\b(?:max|clamp)\s*\([^;)]*\bEdgeGain\b")


def strip_comments(text):
    return re.sub(r"/\*[\s\S]*?\*/|//[^\r\n]*", "", text)


def _find_matching_brace(text, open_pos):
    depth = 0
    for idx in range(open_pos, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
            continue
        if ch != "}":
            continue
        depth -= 1
        if depth == 0:
            return idx
    return -1


def _extract_blocks(text, keyword):
    pattern = re.compile(r"\b" + keyword + r"\s+([A-Za-z_]\w*)\s*\{")
    blocks = []
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if match is None:
            break
        open_pos = match.end() - 1
        close_pos = _find_matching_brace(text, open_pos)
        if close_pos < 0:
            break
        blocks.append((match[1], text[open_pos + 1 : close_pos]))
        pos = close_pos + 1
    return blocks


def _inspect_samplers(cleaned):
    samplers = []
    unbound = []
    seen_registers = {}
    duplicates = []
    for match in SAMPLER_DECL.finditer(cleaned):
        reg_match = SAMPLER_REG.search(match[3])
        reg = reg_match[1].lower() if reg_match else None
        samplers.append({"name": match[2], "type": match[1], "register": reg})
        if reg is None:
            unbound.append(match[2])
            continue
        if reg in seen_registers:
            duplicates.append({"register": reg, "samplers": [seen_registers[reg], match[2]]})
        else:
            seen_registers[reg] = match[2]
    return samplers, unbound, duplicates


def _inspect_passes(cleaned):
    passes = []
    missing_vs = []
    for tech_name, tech_body in _extract_blocks(cleaned, "technique"):
        for pass_name, pass_body in _extract_blocks(tech_body, "pass"):
            ps = ENTRY.search(pass_body)
            vs = VS_ENTRY.search(pass_body)
            ps_profile = ps[1].lower() if ps else None
            vs_profile = vs[1].lower() if vs else None
            passes.append(
                {
                    "technique": tech_name,
                    "pass": pass_name,
                    "pixel_profile": ps_profile,
                    "pixel_entry": ps[2] if ps else None,
                    "vertex_profile": vs_profile,
                    "vertex_entry": vs[2] if vs else None,
                }
            )
            if ps_profile and ps_profile.startswith("ps_3_") and not (vs_profile and vs_profile.startswith("vs_3_")):
                missing_vs.append(
                    {
                        "technique": tech_name,
                        "pass": pass_name,
                        "pixel_profile": ps_profile,
                        "vertex_profile": vs_profile,
                    }
                )
    return passes, missing_vs


def _build_face_sdf_findings(missing_vs, unbound, duplicates, has_edge_gain, edge_gain_guarded):
    warnings, advisories, checklist = [], [], []
    for item in missing_vs:
        warnings.append(
            {
                "code": "MISSING_VS_3_0_FOR_PS_3_0",
                "severity": "warning",
                "technique": item["technique"],
                "pass": item["pass"],
                "detail": "D3D9 ps_3_0 pass must pair with a vs_3_0 VertexShader instead of fixed-function pipeline",
            }
        )
        checklist.append(
            f"Pair technique {item['technique']} pass {item['pass']} ({item['pixel_profile']}) with a vs_3_0 VertexShader"
        )
    if unbound:
        warnings.append(
            {
                "code": "MISSING_SAMPLER_REGISTER",
                "severity": "warning",
                "samplers": unbound,
                "detail": "Samplers lack explicit : register(sN) bindings required by external host texture contract",
            }
        )
        slots = ", ".join(f"{name} : register(s{idx})" for idx, name in enumerate(unbound))
        checklist.append(f"Bind explicit sampler registers: {slots}")
    for dup in duplicates:
        warnings.append(
            {
                "code": "DUPLICATE_SAMPLER_REGISTER",
                "severity": "warning",
                "register": dup["register"],
                "samplers": dup["samplers"],
                "detail": "Multiple samplers share the same D3D9 register slot",
            }
        )
        checklist.append(f"Assign unique register slots for samplers {', '.join(dup['samplers'])}")
    if has_edge_gain and not edge_gain_guarded:
        advisories.append(
            {
                "code": "UNBOUNDED_EDGE_GAIN",
                "severity": "advisory",
                "parameter": "EdgeGain",
                "detail": "EdgeGain lacks a positive lower-bound guard (e.g. max(EdgeGain, 0.001))",
            }
        )
        checklist.append("Guard EdgeGain with a positive lower bound such as max(EdgeGain, 0.001)")
    return warnings, advisories, checklist


def inspect_face_sdf(path):
    """Read-only D3D9 cross-GPU compatibility audit for shaders/p9_face_sdf.fx."""
    target = no_links(path)
    require(target.is_file(), f"invalid shader source: {target.name}")
    limit = 128 * 1024
    with target.open("rb") as source:
        raw = source.read(limit + 1)
    require(len(raw) <= limit, f"invalid shader source: {target.name}")
    cleaned = strip_comments(raw.decode("utf-8", errors="replace"))
    samplers, unbound, duplicates = _inspect_samplers(cleaned)
    passes, missing_vs = _inspect_passes(cleaned)
    has_edge_gain = EDGE_GAIN_DECL.search(cleaned) is not None
    edge_gain_guarded = (not has_edge_gain) or (EDGE_GAIN_GUARD.search(cleaned) is not None)
    warnings, advisories, checklist = _build_face_sdf_findings(
        missing_vs, unbound, duplicates, has_edge_gain, edge_gain_guarded
    )
    rel_path = target.as_posix()
    if BASE in target.parents:
        rel_path = target.relative_to(BASE).as_posix()
    return {
        "path": rel_path,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "read_only": True,
        "source_preserved": True,
        "blocking": False,
        "status": "WARN" if warnings else "PASS",
        "checks": {
            "ps_3_0_paired_with_vs_3_0": len(missing_vs) == 0,
            "all_samplers_have_register": len(unbound) == 0 and len(duplicates) == 0,
            "edge_gain_guarded": edge_gain_guarded,
        },
        "passes": passes,
        "samplers": samplers,
        "warnings": warnings,
        "advisories": advisories,
        "post_unlock_patch_checklist": checklist,
    }
