#!/usr/bin/env python3
# 【模块职责】只读审计原版三份客户端 FX 源码与 shaders/p9_face_sdf.fx 的 D3D9 跨卡合规性。
# 【上游入口与下游输出】供 CLI、p6_master_verify.ps1 与 L165 兼容测试调用，输出只读审计 JSON（如 docs/P4_SHADER_AUDIT.json）。
# 【线程模型与不变量】无状态只读检查；绝不写入 Resource 或 shaders/p9_face_sdf.fx，face_sdf_audit 告警不阻断构建。
# 【安全修改指南】保持原版三份 FX 的契约与 CLI 参数兼容，修改后运行 shaders/p9_water/test_l165_shader_compat.py。
"""Inspect the three legacy FX files and p9_face_sdf.fx offline; optionally run official FXC on Windows."""
# Also enforces p9_water intel-eco redlines offline.

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from p4_engine import BASE, digest, manifest_json, no_links, require, source_only

NAMES = ("DamageFont.fx", "Silhouette.fx", "Texture.fx")
DEFAULT_FACE_SDF = BASE / "shaders" / "p9_face_sdf.fx"
ENTRY = re.compile(r"\bPixelShader\s*=\s*compile\s+(ps_[0-9_a-z]+)\s+([A-Za-z_]\w*)\s*\(")
VS_ENTRY = re.compile(r"\bVertexShader\s*=\s*compile\s+(vs_[0-9_a-z]+)\s+([A-Za-z_]\w*)\s*\(")
SAMPLER_DECL = re.compile(r"\b(sampler(?:1D|2D|3D|CUBE)?)\s+([A-Za-z_]\w*)([^=;{}]*)[=;]")
SAMPLER_REG = re.compile(r":\s*register\s*\(\s*(s\d+)\s*\)", re.I)
EDGE_GAIN_DECL = re.compile(r"\bfloat\s+EdgeGain\b")
EDGE_GAIN_GUARD = re.compile(r"\b(?:max|clamp)\s*\([^;)]*\bEdgeGain\b")
SLOT = re.compile(r"approximately\s+(\d+)\s+instruction slots?\s+used", re.I)


P9_TIERS = ("gpu-max", "intel-eco")
P9_FILES = ("Water.fx", "Wave.fx")
TEX2D_RE = re.compile(r"\btex2D(?:lod|bias|grad|proj)?\s*\(")
LOOP_RE = re.compile(r"\b(?:for|while)\s*\(|\bdo\s*\{")
TRIG_RE = re.compile(r"\b(?:sin|cos|tan|sincos|asin|acos|atan|atan2)\s*\(")
SAMPLER_RE = re.compile(r"\bsampler2D\s+([A-Za-z_]\w*)([^;=]*)")
REG_RE = re.compile(r":\s*register\s*\(\s*(s\d+)\s*\)", re.IGNORECASE)
STRUCT_RE = re.compile(r"\bstruct\s+([A-Za-z_]\w*)\s*\{([^{}]*)\}")
FIELD_SEM_RE = re.compile(r"\b([A-Za-z_]\w*)\s*:\s*([A-Za-z_]\w*)\s*;")
PARAM_POS_RE = re.compile(r":\s*POSITION\d*\b", re.IGNORECASE)

ECO_BUDGETS = {
    "vs_profile": "vs_2_0",
    "ps_profile": "ps_2_0",
    "max_tex2d_water": 2,
    "max_tex2d_wave": 1,
    "max_loops": 0,
    "max_pow": 0,
    "max_trig": 0,
    "max_estimated_alu_slots": 48,
}

ALU_INTRINSIC_WEIGHTS = {
    "pow": 3,
    "sin": 8,
    "cos": 8,
    "tan": 8,
    "sincos": 8,
    "sqrt": 2,
    "rsqrt": 2,
    "rcp": 2,
    "normalize": 3,
    "length": 3,
    "smoothstep": 4,
    "lerp": 2,
    "dot": 1,
    "mul": 3,
    "max": 1,
    "min": 1,
    "abs": 1,
    "frac": 1,
    "saturate": 1,
    "GetFogColorOnly": 4,
}


def strip_comments(text):
    return re.sub(r"/\*[\s\S]*?\*/|//[^\r\n]*", "", text)


def extract_block(text, open_brace):
    depth = 0
    for idx in range(open_brace, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace + 1 : idx]
    return None


def find_ps_function(cleaned, ps_entry):
    pattern = re.compile(r"\b" + re.escape(ps_entry) + r"\s*\(([^)]*)\)\s*(?::\s*\w+\s*)?\{", re.DOTALL)
    match = pattern.search(cleaned)
    require(match is not None, f"unable to isolate source-level pixel entry: {ps_entry}")
    body = extract_block(cleaned, match.end() - 1)
    require(body is not None, f"unterminated pixel shader body: {ps_entry}")
    return match.group(1), body


def estimate_alu_slots(ps_body):
    """Static SM2.0-weighted ALU estimate; not a native FXC hardware slot count."""
    slots = 0
    for fn_name, weight in ALU_INTRINSIC_WEIGHTS.items():
        slots += len(re.findall(rf"\b{re.escape(fn_name)}\s*\(", ps_body)) * weight
    slots += len(re.findall(r"[*+\-]", ps_body))
    slots += len(re.findall(r"/", ps_body)) * 2
    return slots


def check_samplers(cleaned):
    registers = {}
    violations = []
    seen_slots = {}
    for match in SAMPLER_RE.finditer(cleaned):
        name, tail = match.group(1), match.group(2)
        reg = REG_RE.search(tail)
        if reg is None:
            violations.append(f"sampler2D '{name}' missing explicit register(sN) binding")
            continue
        slot = reg.group(1).lower()
        if slot in seen_slots:
            violations.append(f"duplicate sampler register {slot} on '{name}' and '{seen_slots[slot]}'")
        seen_slots[slot] = name
        registers[name] = slot
    if not registers and not violations:
        violations.append("no sampler2D declarations found")
    return registers, violations


def check_ps_position_semantic(cleaned, vs_entry, ps_params, ps_body):
    structs = {}
    for sm in STRUCT_RE.finditer(cleaned):
        structs[sm.group(1)] = [
            (fm.group(1), fm.group(2).upper()) for fm in FIELD_SEM_RE.finditer(sm.group(2))
        ]
    vs_ret_match = re.search(rf"\b([A-Za-z_]\w*)\s+{re.escape(vs_entry)}\s*\(", cleaned)
    vs_ret_type = vs_ret_match.group(1) if vs_ret_match else None
    violations = []
    shared_unused = False
    for raw_param in ps_params.split(","):
        param = raw_param.strip()
        if not param:
            continue
        if PARAM_POS_RE.search(param):
            violations.append(f"pixel shader parameter '{param}' uses forbidden POSITION semantic")
            continue
        tokens = [t for t in re.split(r"\s+", param.split(":")[0].strip()) if t not in ("in", "out", "inout", "const", "uniform")]
        if len(tokens) < 2 or tokens[0] not in structs:
            continue
        stype, pname = tokens[0], tokens[1]
        pos_fields = [f for f, sem in structs[stype] if re.fullmatch(r"POSITION\d*", sem)]
        for fname in pos_fields:
            if stype != vs_ret_type:
                violations.append(f"pixel shader input struct '{stype}' contains forbidden POSITION semantic on '{fname}'")
            elif re.search(rf"\b{re.escape(pname)}\s*\.\s*{re.escape(fname)}\b", ps_body):
                violations.append(f"pixel shader reads forbidden POSITION field '{pname}.{fname}' from '{stype}'")
            else:
                shared_unused = True
                violations.append(
                    f"pixel shader input struct '{stype}' shares VS output with forbidden POSITION semantic on '{fname}'"
                )
    return violations, shared_unused


def _strip_comments(text):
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
    require(target.is_file() and target.stat().st_size <= 128 * 1024, f"invalid shader source: {target.name}")
    cleaned = _strip_comments(target.read_bytes().decode("utf-8", errors="replace"))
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
        "sha256": digest(target),
        "bytes": target.stat().st_size,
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


def inspect(path):
    require(path.stat().st_size <= 128 * 1024, "shader source too large")
    text = path.read_bytes().decode("latin1")
    includes = re.findall(r'(?m)^[ \t]*#include[ \t]+"([^"]+)"', text)
    cleaned = strip_comments(text)
    match = ENTRY.search(cleaned)
    require(
        match is not None and match[1] == "ps_2_0" and len(list(ENTRY.finditer(cleaned))) == 1,
        f"unexpected pixel shader entry: {path.name}",
    )
    _, value = find_ps_function(cleaned, match[2])
    return {
        "sha256": digest(path),
        "bytes": path.stat().st_size,
        "includes": includes,
        "profile": match[1],
        "entry": match[2],
        "tex2d_sites": len(re.findall(r"\btex2D\s*\(", value)),
        "pow_sites": len(re.findall(r"\bpow\s*\(", value)),
        "multiply_operators": value.count("*"),
        "native_instruction_slots": None,
        "source_preserved": True,
    }


def evaluate_eco_budget(name, row):
    violations = []
    if row["vs_profile"] != ECO_BUDGETS["vs_profile"]:
        violations.append(f"vs_profile={row['vs_profile']} violates required {ECO_BUDGETS['vs_profile']}")
    if row["profile"] != ECO_BUDGETS["ps_profile"]:
        violations.append(f"profile={row['profile']} violates required {ECO_BUDGETS['ps_profile']}")
    max_tex = ECO_BUDGETS["max_tex2d_wave"] if name == "Wave.fx" else ECO_BUDGETS["max_tex2d_water"]
    if row["tex2d_sites"] > max_tex:
        violations.append(f"tex2d_sites={row['tex2d_sites']} exceeds intel-eco limit {max_tex}")
    if row["loop_sites"] > ECO_BUDGETS["max_loops"]:
        violations.append(f"loop_sites={row['loop_sites']} exceeds intel-eco limit 0")
    if row["pow_sites"] > ECO_BUDGETS["max_pow"]:
        violations.append(f"pow_sites={row['pow_sites']} exceeds intel-eco limit 0")
    if row["trig_sites"] > ECO_BUDGETS["max_trig"]:
        violations.append(f"trig_sites={row['trig_sites']} exceeds intel-eco limit 0")
    if row["estimated_alu_slots"] > ECO_BUDGETS["max_estimated_alu_slots"]:
        violations.append(
            f"estimated_alu_slots={row['estimated_alu_slots']} exceeds intel-eco limit {ECO_BUDGETS['max_estimated_alu_slots']}"
        )
    return violations


def inspect_p9_shader(path, tier):
    require(path.stat().st_size <= 128 * 1024, "shader source too large")
    text = path.read_bytes().decode("latin1")
    includes = re.findall(r'(?m)^[ \t]*#include[ \t]+"([^"]+)"', text)
    cleaned = strip_comments(text)
    ps_matches = list(ENTRY.finditer(cleaned))
    vs_matches = list(VS_ENTRY.finditer(cleaned))
    require(len(ps_matches) == 1 and len(vs_matches) == 1, f"unexpected shader compile entries: {tier}/{path.name}")
    ps_profile, ps_entry = ps_matches[0][1], ps_matches[0][2]
    vs_profile, vs_entry = vs_matches[0][1], vs_matches[0][2]
    ps_params, ps_body = find_ps_function(cleaned, ps_entry)
    samplers, sampler_violations = check_samplers(cleaned)
    pos_violations, shared_unused = check_ps_position_semantic(cleaned, vs_entry, ps_params, ps_body)
    row = {
        "sha256": digest(path),
        "bytes": path.stat().st_size,
        "includes": includes,
        "tier": tier,
        "vs_profile": vs_profile,
        "vs_entry": vs_entry,
        "profile": ps_profile,
        "entry": ps_entry,
        "tex2d_sites": len(TEX2D_RE.findall(ps_body)),
        "pow_sites": len(re.findall(r"\bpow\s*\(", ps_body)),
        "trig_sites": len(TRIG_RE.findall(ps_body)),
        "loop_sites": len(LOOP_RE.findall(ps_body)),
        "multiply_operators": ps_body.count("*"),
        "estimated_alu_slots": estimate_alu_slots(ps_body),
        "alu_slot_basis": "static_source_estimate_not_fxc",
        "native_instruction_slots": None,
        "sampler_registers": samplers,
        "shared_vs_output_unused_position": shared_unused,
        "source_preserved": True,
    }
    violations = list(sampler_violations) + list(pos_violations)
    if tier == "intel-eco":
        violations.extend(evaluate_eco_budget(path.name, row))
    row["violations"] = violations
    row["gate_passed"] = len(violations) == 0
    return row


def audit_p9_water(p9_dir, enforce):
    root = no_links(p9_dir)
    require(root.is_dir(), f"p9_water directory missing: {p9_dir}")
    files = {}
    all_violations = []
    for tier in P9_TIERS:
        tier_dir = no_links(root / tier)
        for name in P9_FILES:
            path = source_only(tier_dir, name)
            rel_key = f"{tier}/{name}"
            row = inspect_p9_shader(path, tier)
            files[rel_key] = row
            for msg in row["violations"]:
                all_violations.append(f"{rel_key}: {msg}")
    try:
        display_dir = str(root.relative_to(BASE))
    except ValueError:
        display_dir = str(root)
    return {
        "dir": display_dir,
        "enforced": enforce,
        "all_passed": len(all_violations) == 0,
        "budgets": ECO_BUDGETS,
        "files": files,
    }, all_violations


def compile_exact(fxc, path, row):
    # FXC reads the file at its original relative include location. No source or
    # texture is modified, and output assembly is kept in a temporary directory.
    with tempfile.TemporaryDirectory(prefix="kritika-fxc-") as work:
        asm = Path(work) / "native.asm"
        obj = Path(work) / "native.bin"
        args = [
            str(fxc),
            "/nologo",
            "/O3",
            "/T",
            row["profile"],
            "/E",
            row["entry"],
            "/Fc",
            str(asm),
            "/Fo",
            str(obj),
            str(path),
        ]
        proc = subprocess.run(args, cwd=path.parent, capture_output=True, check=False, timeout=45)
        require(
            proc.returncode == 0 and asm.is_file() and obj.is_file(),
            f"native FXC failed for {path.name}; check the original includes and the legacy SDK",
        )
        listing = asm.read_text(encoding="utf-8", errors="replace")
        m = SLOT.search(listing)
        require(m is not None, "FXC listing had no instruction-slot line")
        row["native_instruction_slots"] = int(m[1])
        row["fxc_bytecode_sha256"] = digest(obj)
        row["fxc_assembly_sha256"] = hashlib.sha256(asm.read_bytes()).hexdigest()


def _emit_output(doc, output_path, protected_roots=()):
    if output_path:
        dest = no_links(output_path)
        for guard_root in protected_roots:
            require(guard_root not in dest.parents, "report cannot overwrite or modify shader sources")
        dest.write_bytes(manifest_json(doc))
    else:
        print(manifest_json(doc).decode(), end="")


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource-root", type=Path, default=None)
    ap.add_argument("--p9-water-dir", type=Path, default=None)
    ap.add_argument(
        "--enforce-eco-budget",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="fail with non-zero exit code when p9_water redline rules are violated",
    )
    ap.add_argument("--fxc", type=Path, help="installed official legacy-capable fxc.exe (Windows only)")
    ap.add_argument("--face-sdf", type=Path, help="read-only path to shaders/p9_face_sdf.fx")
    ap.add_argument("--face-sdf-only", action="store_true", help="audit only p9_face_sdf.fx without --resource-root")
    ap.add_argument("--output", type=Path)
    return ap.parse_args()


def main():
    args = parse_args()
    face_sdf_path = args.face_sdf if args.face_sdf is not None else DEFAULT_FACE_SDF
    if args.face_sdf_only:
        doc = {"schema": 1, "face_sdf_audit": inspect_face_sdf(face_sdf_path)}
        _emit_output(doc, args.output)
        return
    p9_dir = args.p9_water_dir
    if args.resource_root is None and p9_dir is None:
        p9_dir = BASE / "shaders" / "p9_water"
    protected_roots = []
    doc = {"schema": 1}
    root = None
    fxc = no_links(args.fxc) if args.fxc else None
    if fxc is not None:
        require(
            os.name == "nt" and fxc.name.casefold() == "fxc.exe" and fxc.is_file(),
            "native instruction count requires an official Windows fxc.exe",
        )
    doc = {
        "schema": 1,
        "scope": "original FX sources only; exact engine runtime/GPU output is not simulated",
    }
    if args.resource_root is not None:
        root = no_links(args.resource_root)
        protected_roots.append(root)
        folder = root / "AppleMain/ClientShaders"
        result = {}
        for name in NAMES:
            path = source_only(folder, name)
            row = inspect(path)
            if fxc:
                compile_exact(fxc, path, row)
            result[name] = row
        doc["shader_files"] = result
    if args.face_sdf is not None or face_sdf_path.is_file():
        doc["face_sdf_audit"] = inspect_face_sdf(face_sdf_path)
    if fxc:
        doc["fxc_sha256"] = digest(fxc)
    p9_violations = []
    if p9_dir is not None:
        protected_roots.append(no_links(p9_dir))
        doc["p9_water_audit"], p9_violations = audit_p9_water(p9_dir, args.enforce_eco_budget)
    _emit_output(doc, args.output, protected_roots=protected_roots)
    if p9_violations and args.enforce_eco_budget:
        for item in p9_violations:
            print(f"p9_water gate violation: {item}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"shader audit refused: {exc}") from None
