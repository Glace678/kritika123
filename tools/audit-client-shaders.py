#!/usr/bin/env python3
# 【模块职责】只读审计原版三份客户端 FX 源码与 shaders/p9_face_sdf.fx 的 D3D9 跨卡合规性。
# 【上游入口与下游输出】供 CLI、p6_master_verify.ps1 与 L165 兼容测试调用，输出只读审计 JSON（如 docs/P4_SHADER_AUDIT.json）。
# 【线程模型与不变量】无状态只读检查；绝不写入 Resource 或 shaders/p9_face_sdf.fx，face_sdf_audit 告警不阻断构建。
# 【安全修改指南】保持原版三份 FX 的契约与 CLI 参数兼容，修改后运行 shaders/p9_water/test_l165_shader_compat.py。
"""Inspect the three legacy FX files and p9_face_sdf.fx offline; optionally run official FXC on Windows."""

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
    cleaned = re.sub(r"/\*[\s\S]*?\*/|//[^\r\n]*", "", text)
    match = ENTRY.search(cleaned)
    require(
        match is not None and match[1] == "ps_2_0" and len(list(ENTRY.finditer(cleaned))) == 1,
        f"unexpected pixel shader entry: {path.name}",
    )
    body = re.search(
        r"\b" + re.escape(match[2]) + r"\s*\([^)]*\)\s*:\s*\w+\s*\{([^{}]+)\}", cleaned, re.S
    )
    require(body is not None, "unable to isolate source-level pixel entry")
    value = body[1]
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


def _emit_output(doc, output_path, protected_root=None):
    if output_path:
        dest = no_links(output_path)
        if protected_root is not None:
            require(protected_root not in dest.parents, "report cannot overwrite or modify Resource")
        dest.write_bytes(manifest_json(doc))
    else:
        print(manifest_json(doc).decode(), end="")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource-root", type=Path)
    ap.add_argument("--fxc", type=Path, help="installed official legacy-capable fxc.exe (Windows only)")
    ap.add_argument("--face-sdf", type=Path, help="read-only path to shaders/p9_face_sdf.fx")
    ap.add_argument("--face-sdf-only", action="store_true", help="audit only p9_face_sdf.fx without --resource-root")
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    face_sdf_path = args.face_sdf if args.face_sdf is not None else DEFAULT_FACE_SDF
    if args.face_sdf_only:
        doc = {"schema": 1, "face_sdf_audit": inspect_face_sdf(face_sdf_path)}
        _emit_output(doc, args.output)
        return
    require(args.resource_root is not None, "--resource-root is required unless --face-sdf-only is set")
    root = no_links(args.resource_root)
    folder = root / "AppleMain/ClientShaders"
    fxc = no_links(args.fxc) if args.fxc else None
    if fxc is not None:
        require(
            os.name == "nt" and fxc.name.casefold() == "fxc.exe" and fxc.is_file(),
            "native instruction count requires an official Windows fxc.exe",
        )
    result = {}
    for name in NAMES:
        path = source_only(folder, name)
        row = inspect(path)
        if fxc:
            compile_exact(fxc, path, row)
        result[name] = row
    doc = {
        "schema": 1,
        "shader_files": result,
        "scope": "original FX sources only; exact engine runtime/GPU output is not simulated",
    }
    if args.face_sdf is not None or face_sdf_path.is_file():
        doc["face_sdf_audit"] = inspect_face_sdf(face_sdf_path)
    if fxc:
        doc["fxc_sha256"] = digest(fxc)
    _emit_output(doc, args.output, protected_root=root)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"shader audit refused: {exc}") from None
