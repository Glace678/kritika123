#!/usr/bin/env python3
# 【模块职责】对齐 P9/P18 硬件档位的双档（intel-eco / gpu-max）DDS 显存与 HLSL/FX 着色器预算裁决引擎及 CLI。
# 【上下游】只读消费 kritika_test/profiles/p9/hardware-matrix.json、p18/T01–T16.xml 及目标目录 DDS/着色器；输出确定性 JSON 与退出码。
# 【不变量】纯 Python 3 标准库实现，100% 只读审计，绝不修改美术资产、着色器或配置；所有数组与字典键确定性排序。
# 【验证方法】运行 python3 -m unittest tools/asset_auditor/test_l193_texture_shader_budget_audit.py 及 CLI 全仓扫描确认退出码与 JSON 一致性。

from __future__ import annotations

import argparse, json, math, re, struct, sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SCHEMA_VERSION, MIB = "1.0.0", 1024 * 1024
SKIP_DIRS = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv"})
SHADER_EXTS = frozenset({".hlsl", ".fx", ".fxh", ".psh", ".vsh"})
DDS_MAGIC, DDSCAPS2_CUBEMAP = b"DDS ", 0x200
DDPF_FOURCC, DDPF_RGB, DDPF_LUMINANCE, DDPF_ALPHA = 0x4, 0x40, 0x20000, 0x2

DEFAULT_TIERS: dict[str, dict[str, Any]] = {
    "intel-eco": {
        "max_total_vram_mib": 156, "max_uncompressed_bytes": 1 * MIB, "max_uncompressed_dim": 512,
        "max_shader_variants": 16, "max_branch_depth": 3, "max_sampler_slots_exclusive": 16,
        "mip_drop_range": [1, 2], "shader_model": "ps_2_0",
    },
    "gpu-max": {
        "max_total_vram_mib": 512, "max_uncompressed_bytes": 4 * MIB, "max_uncompressed_dim": None,
        "max_shader_variants": 64, "max_branch_depth": 4, "max_sampler_slots_exclusive": 16,
        "mip_drop_range": [0, 0], "shader_model": "ps_3_0",
    },
}

FOURCC_FORMATS: dict[bytes, tuple[str, bool, int]] = {
    b"DXT1": ("BC1_DXT1", True, 8), b"DXT2": ("BC2_DXT3", True, 16), b"DXT3": ("BC2_DXT3", True, 16),
    b"DXT4": ("BC3_DXT5", True, 16), b"DXT5": ("BC3_DXT5", True, 16),
    b"ATI1": ("BC4", True, 8), b"BC4U": ("BC4", True, 8), b"BC4S": ("BC4", True, 8),
    b"ATI2": ("BC5", True, 16), b"BC5U": ("BC5", True, 16), b"BC5S": ("BC5", True, 16),
}

NUMERIC_FOURCC: dict[int, tuple[str, bool, int]] = {
    111: ("R16F", False, 2), 112: ("RG16F", False, 4), 113: ("RGBA16F", False, 8),
    114: ("R32F", False, 4), 115: ("RG32F", False, 8), 116: ("RGBA32F", False, 16),
}

DXGI_FORMATS: dict[int, tuple[str, bool, int]] = {
    2: ("RGBA32F", False, 16), 3: ("RGBA32F", False, 16), 4: ("RGBA32F", False, 16),
    10: ("RGBA16F", False, 8), 11: ("RGBA16F", False, 8), 12: ("RGBA16F", False, 8),
    27: ("RGBA8", False, 4), 28: ("RGBA8", False, 4), 29: ("RGBA8", False, 4), 87: ("BGRA8", False, 4), 91: ("BGRA8", False, 4),
    49: ("RG8", False, 2), 54: ("R16F", False, 2), 61: ("R8", False, 1),
    70: ("BC1", True, 8), 71: ("BC1", True, 8), 72: ("BC1", True, 8), 73: ("BC2", True, 16), 74: ("BC2", True, 16), 75: ("BC2", True, 16),
    76: ("BC3", True, 16), 77: ("BC3", True, 16), 78: ("BC3", True, 16), 79: ("BC4", True, 8), 80: ("BC4", True, 8), 81: ("BC4", True, 8),
    82: ("BC5", True, 16), 83: ("BC5", True, 16), 84: ("BC5", True, 16), 94: ("BC6H", True, 16), 95: ("BC6H", True, 16), 96: ("BC6H", True, 16),
    97: ("BC7", True, 16), 98: ("BC7", True, 16), 99: ("BC7", True, 16),
}

PP_KEYWORDS = frozenset({"defined", "true", "false", "and", "or", "not"})
COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
PP_DIRECTIVE_RE = re.compile(r"^\s*#\s*(ifdef|ifndef|if|elif)\s+(.+)$", re.MULTILINE)
PRAGMA_VARIANT_RE = re.compile(r"^\s*#\s*pragma\s+(?:multi_compile|shader_feature)\w*\s+(.+)$", re.MULTILINE)
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
SAMPLER_DECL_RE = re.compile(r"\b(?:sampler(?:1D|2D|3D|CUBE)?|SamplerState|SamplerComparisonState)\s+([A-Za-z_][A-Za-z0-9_]*)")
REGISTER_S_RE = re.compile(r":\s*register\s*\(\s*s(\d+)\s*\)")
COMPILE_PROFILE_RE = re.compile(r"\bcompile\s+([pvgc]s_\d_\d(?:_[a-z])?)\b", re.IGNORECASE)
UNBOUNDED_LOOP_RE = re.compile(r"\bwhile\s*\(\s*(?:true|1)\s*\)|\bfor\s*\(\s*;\s*;\s*\)")
FLOW_TOKEN_RE = re.compile(r"\belse\s+if\b|\b(?:if|else|for|while|switch)\b|[{}();]")


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _iter_files(scan_root: Path, extensions: frozenset[str]) -> list[Path]:
    if not scan_root.exists():
        return []
    found = [
        item for item in scan_root.rglob("*")
        if item.is_file() and item.suffix.lower() in extensions and not any(p in SKIP_DIRS for p in item.parts)
    ]
    return sorted(found, key=lambda p: p.as_posix())


def _parse_p9_matrix(p9_path: Path) -> dict[str, dict[str, Any]]:
    if not p9_path.is_file():
        return {}
    raw = json.loads(p9_path.read_text(encoding="utf-8"))
    grouped: dict[str, dict[str, Any]] = {}
    for tier in ("intel-eco", "gpu-max"):
        entries = [(k, v) for k, v in sorted(raw.items()) if v.get("shaders") == tier]
        if not entries:
            continue
        caches = [int(v["cacheMiB"]) for _, v in entries if "cacheMiB" in v]
        mips = [int(v["mipDrop"]) for _, v in entries if "mipDrop" in v]
        models = sorted({str(v["shaderModel"]) for _, v in entries if "shaderModel" in v})
        fallback_mib = DEFAULT_TIERS[tier]["max_total_vram_mib"]
        grouped[tier] = {
            "profile_count": len(entries), "profile_names": [k for k, _ in entries],
            "cache_mib_min": min(caches) if caches else fallback_mib,
            "cache_mib_max": max(caches) if caches else fallback_mib,
            "mip_drop_values": sorted(set(mips)), "shader_models": models,
        }
    return grouped


def _parse_p18_profiles(p18_dir: Path) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {"intel-eco": [], "gpu-max": []}
    if not p18_dir.is_dir():
        return result
    for xml_path in sorted(p18_dir.glob("T*.xml"), key=lambda p: p.name):
        root = ET.parse(xml_path).getroot()
        render, memory = root.find("Render"), root.find("Memory")
        mip_cut = int(render.attrib.get("mipCut", "0")) if render is not None else 0
        record = {
            "id": root.attrib.get("id", xml_path.stem), "mip_cut": mip_cut,
            "target_bytes": int(memory.attrib.get("targetBytes", "0")) if memory is not None else 0,
            "owned_motion_cache_kib": int(memory.attrib.get("ownedMotionCacheKiB", "0")) if memory is not None else 0,
        }
        result["gpu-max" if mip_cut == 0 else "intel-eco"].append(record)
    return result


def load_tier_budgets(repo_root: Path) -> dict[str, dict[str, Any]]:
    p9_data = _parse_p9_matrix(repo_root / "kritika_test" / "profiles" / "p9" / "hardware-matrix.json")
    p18_data = _parse_p18_profiles(repo_root / "kritika_test" / "profiles" / "p18")
    budgets: dict[str, dict[str, Any]] = {}
    for tier, defaults in DEFAULT_TIERS.items():
        p9, p18 = p9_data.get(tier), p18_data.get(tier, [])
        vram_mib = defaults["max_total_vram_mib"]
        if p9:
            vram_mib = p9["cache_mib_min"] if tier == "intel-eco" else p9["cache_mib_max"]
        budgets[tier] = {
            "tier": tier, "source": "repo_profiles" if (p9 or p18) else "builtin_fallback",
            "max_total_vram_mib": vram_mib, "max_total_vram_bytes": vram_mib * MIB,
            "max_uncompressed_bytes": defaults["max_uncompressed_bytes"], "max_uncompressed_dim": defaults["max_uncompressed_dim"],
            "max_shader_variants": defaults["max_shader_variants"], "max_branch_depth": defaults["max_branch_depth"],
            "max_sampler_slots_exclusive": defaults["max_sampler_slots_exclusive"],
            "p9_metadata": p9 or {
                "profile_count": 0, "profile_names": [], "cache_mib_min": defaults["max_total_vram_mib"],
                "cache_mib_max": defaults["max_total_vram_mib"], "mip_drop_values": sorted(set(defaults["mip_drop_range"])),
                "shader_models": [defaults["shader_model"]],
            },
            "p18_profiles": p18,
        }
    return budgets


def _decode_dds_format(ddpf: tuple[Any, ...], dx10_fmt: int | None) -> tuple[str, bool, int]:
    _, flags, fourcc, rgb_bits = ddpf[0], ddpf[1], ddpf[2], ddpf[3]
    if dx10_fmt is not None:
        return DXGI_FORMATS.get(dx10_fmt, (f"DXGI_{dx10_fmt}", False, 4))
    if flags & DDPF_FOURCC:
        if fourcc in FOURCC_FORMATS:
            return FOURCC_FORMATS[fourcc]
        code = struct.unpack("<I", fourcc)[0]
        if code in NUMERIC_FOURCC:
            return NUMERIC_FOURCC[code]
        return (f"FOURCC_{code}", False, 4)
    if flags & (DDPF_RGB | DDPF_LUMINANCE | DDPF_ALPHA):
        bpp = max(1, rgb_bits // 8)
        name_map = {1: "R8", 2: "RGB565", 3: "RGB8", 4: "RGBA8", 8: "RGBA16", 16: "RGBA32F"}
        return (name_map.get(bpp, f"UNCOMPRESSED_{rgb_bits}BPP"), False, bpp)
    return ("UNKNOWN", False, 4)


def _compute_dds_vram(
    width: int, height: int, depth: int, mip_count: int,
    compressed: bool, unit_bytes: int, faces: int, array_size: int,
) -> int:
    total = 0
    for level in range(max(1, mip_count)):
        mw, mh, md = max(1, width >> level), max(1, height >> level), max(1, depth >> level)
        level_bytes = math.ceil(mw / 4) * math.ceil(mh / 4) * unit_bytes * md if compressed else mw * mh * unit_bytes * md
        total += level_bytes
    return total * faces * array_size


def parse_dds_file(path: Path, rel_path: str) -> dict[str, Any]:
    raw = path.read_bytes()
    file_size = len(raw)
    if file_size < 128 or raw[:4] != DDS_MAGIC:
        return _invalid_dds_record(rel_path, file_size, "Missing DDS magic or file smaller than 128-byte header")
    dw_size, _, height, width, _, depth, mip_count = struct.unpack_from("<7I", raw, 4)
    ddpf = struct.unpack_from("<II4s5I", raw, 76)
    _, caps2 = struct.unpack_from("<2I", raw, 108)
    if dw_size != 124 or ddpf[0] != 32 or width == 0 or height == 0:
        return _invalid_dds_record(rel_path, file_size, "Invalid DDS header sizes or zero dimensions")
    depth, mip_count = max(1, depth), max(1, mip_count)
    dx10_fmt, array_size, header_size, is_cubemap = None, 1, 128, bool(caps2 & DDSCAPS2_CUBEMAP)
    if (ddpf[1] & DDPF_FOURCC) and ddpf[2] == b"DX10":
        if file_size < 148:
            return _invalid_dds_record(rel_path, file_size, "Truncated DX10 extended DDS header (< 148 bytes)")
        dx10_fmt, _, misc_flag, arr_sz, _ = struct.unpack_from("<5I", raw, 128)
        array_size, is_cubemap, header_size = max(1, arr_sz), is_cubemap or bool(misc_flag & 0x4), 148
    fmt_name, compressed, unit_bytes = _decode_dds_format(ddpf, dx10_fmt)
    vram_bytes = _compute_dds_vram(width, height, depth, mip_count, compressed, unit_bytes, 6 if is_cubemap else 1, array_size)
    expected_mips = int(math.floor(math.log2(max(width, height, depth)))) + 1
    issues = _detect_dds_issues(width, height, mip_count, expected_mips, compressed, file_size, header_size, vram_bytes)
    return {
        "path": rel_path, "valid": True, "format": fmt_name, "compressed": compressed,
        "width": width, "height": height, "depth": depth, "mip_count": mip_count,
        "expected_mips": expected_mips, "is_cubemap": is_cubemap, "array_size": array_size,
        "vram_bytes": vram_bytes, "vram_mib": round(vram_bytes / MIB, 4),
        "file_size": file_size, "header_only": file_size == header_size, "issues": issues,
    }


def _invalid_dds_record(rel_path: str, file_size: int, detail: str) -> dict[str, Any]:
    return {
        "path": rel_path, "valid": False, "format": "INVALID", "compressed": False,
        "width": 0, "height": 0, "depth": 0, "mip_count": 0, "expected_mips": 0,
        "is_cubemap": False, "array_size": 0, "vram_bytes": 0, "vram_mib": 0.0,
        "file_size": file_size, "header_only": False,
        "issues": [{"code": "DDS_INVALID_HEADER", "detail": detail}],
    }


def _detect_dds_issues(
    width: int, height: int, mip_count: int, expected_mips: int,
    compressed: bool, file_size: int, header_size: int, vram_bytes: int,
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if header_size < file_size < header_size + vram_bytes:
        issues.append({"code": "DDS_TRUNCATED_PAYLOAD", "detail": f"File size {file_size}B < expected {header_size + vram_bytes}B"})
    if compressed and (width % 4 != 0 or height % 4 != 0):
        issues.append({"code": "DDS_NON_POWER_OF_TWO_BC", "detail": f"Block-compressed dimensions {width}x{height} not divisible by 4"})
    if max(width, height) >= 256 and mip_count <= 1:
        issues.append({"code": "DDS_MISSING_MIPMAP_CHAIN", "detail": f"{width}x{height} texture has mip_count={mip_count} (expected {expected_mips})"})
    elif 1 < mip_count < expected_mips or mip_count > expected_mips:
        issues.append({"code": "DDS_BROKEN_MIPMAP_CHAIN", "detail": f"mip_count={mip_count} does not match expected full chain {expected_mips}"})
    return issues


def _compute_branch_depth(code: str) -> int:
    block_stack: list[int] = []
    pending_count = paren_depth = max_depth = 0
    for tok in FLOW_TOKEN_RE.findall(code):
        if tok == "(":
            paren_depth += 1
        elif tok == ")":
            paren_depth = max(0, paren_depth - 1)
        elif paren_depth > 0:
            continue
        elif tok in ("if", "for", "while", "switch"):
            pending_count += 1
        elif tok == "else" or tok.startswith("else"):
            pending_count = max(1, pending_count)
        elif tok == "{":
            block_stack.append(pending_count)
            pending_count = 0
            max_depth = max(max_depth, sum(block_stack))
        elif tok == "}":
            if block_stack:
                block_stack.pop()
            pending_count = 0
        elif tok == ";" and pending_count > 0:
            max_depth = max(max_depth, sum(block_stack) + pending_count)
            pending_count = 0
    return max_depth


def parse_shader_file(path: Path, rel_path: str) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    stripped = COMMENT_RE.sub("", raw_text)
    macros: set[str] = set()
    for _, expr in PP_DIRECTIVE_RE.findall(stripped):
        for ident in IDENT_RE.findall(expr):
            if ident not in PP_KEYWORDS and not ident.isdigit():
                macros.add(ident)
    pragma_mult = 1
    for line in PRAGMA_VARIANT_RE.findall(stripped):
        opts = [tok for tok in line.split() if tok]
        pragma_mult *= max(2, len(opts)) if len(opts) == 1 else max(1, len(opts))
    sorted_macros = sorted(macros)
    variant_count = (1 << len(sorted_macros)) * pragma_mult
    branch_depth = _compute_branch_depth(stripped)
    sampler_names = SAMPLER_DECL_RE.findall(stripped)
    explicit_regs = sorted({int(idx) for idx in REGISTER_S_RE.findall(stripped)})
    sampler_slots = max(len(sampler_names), (max(explicit_regs) + 1) if explicit_regs else 0)
    profiles = sorted({m.lower() for m in COMPILE_PROFILE_RE.findall(stripped)})
    unbounded_loops = len(UNBOUNDED_LOOP_RE.findall(stripped))
    issues: list[dict[str, str]] = []
    if unbounded_loops > 0:
        issues.append({"code": "SHADER_UNBOUNDED_LOOP", "detail": f"Detected {unbounded_loops} unbounded loop(s)"})
    return {
        "path": rel_path, "macros": sorted_macros, "macro_count": len(sorted_macros),
        "variant_count": variant_count, "max_branch_depth": branch_depth,
        "sampler_count": len(sampler_names), "sampler_slots": sampler_slots,
        "explicit_sampler_registers": [f"s{i}" for i in explicit_regs],
        "profiles": profiles, "unbounded_loops": unbounded_loops, "issues": issues,
    }


def _make_violation(tier: str, category: str, code: str, path: str, actual: Any, limit: Any, message: str, remediation: str) -> dict[str, Any]:
    return {"tier": tier, "category": category, "code": code, "path": path, "severity": "error", "actual": actual, "limit": limit, "message": message, "remediation": remediation}


def _evaluate_dds_for_tier(tier_cfg: dict[str, Any], dds_files: list[dict[str, Any]], total_vram: int) -> list[dict[str, Any]]:
    tier, violations = tier_cfg["tier"], []
    if total_vram > tier_cfg["max_total_vram_bytes"]:
        violations.append(_make_violation(
            tier, "dds", "DDS_TOTAL_VRAM_OVER_BUDGET", "<scene_total>", total_vram, tier_cfg["max_total_vram_bytes"],
            f"Total VRAM {round(total_vram / MIB, 2)} MiB exceeds {tier} limit {tier_cfg['max_total_vram_mib']} MiB",
            "Compress large textures to BC1/BC3/BC7 or downscale base resolution.",
        ))
    for item in dds_files:
        for issue in item["issues"]:
            is_mip = "MIPMAP" in issue["code"]
            violations.append(_make_violation(
                tier, "dds", issue["code"], item["path"],
                item["mip_count"] if is_mip else f"{item['width']}x{item['height']}",
                item["expected_mips"] if is_mip else "valid_4x4_dds",
                issue["detail"], "Re-export DDS with valid header, 4x4-aligned dimensions, and full mipmap chain.",
            ))
        dim_cap = tier_cfg["max_uncompressed_dim"]
        over_uncomp = (
            item["valid"] and not item["compressed"] and (
                item["vram_bytes"] > tier_cfg["max_uncompressed_bytes"]
                or (dim_cap is not None and max(item["width"], item["height"]) >= dim_cap)
            )
        )
        if over_uncomp:
            violations.append(_make_violation(
                tier, "dds", "DDS_UNCOMPRESSED_OVER_BUDGET", item["path"], item["vram_bytes"], tier_cfg["max_uncompressed_bytes"],
                f"Uncompressed {item['format']} {item['width']}x{item['height']} ({item['vram_mib']} MiB) exceeds {tier} budget",
                "Convert texture to BC1/BC3/BC5/BC7 or reduce dimensions.",
            ))
    return violations


def _evaluate_shaders_for_tier(tier_cfg: dict[str, Any], shader_files: list[dict[str, Any]], strict: bool) -> list[dict[str, Any]]:
    tier, violations = tier_cfg["tier"], []
    for item in shader_files:
        if item["variant_count"] > tier_cfg["max_shader_variants"]:
            violations.append(_make_violation(
                tier, "shader", "SHADER_VARIANT_OVER_BUDGET", item["path"], item["variant_count"], tier_cfg["max_shader_variants"],
                f"Shader variant count {item['variant_count']} ({item['macro_count']} macros) exceeds {tier} limit {tier_cfg['max_shader_variants']}",
                "Prune unused preprocessor toggles or split uber-shader into focused permutations.",
            ))
        if item["max_branch_depth"] > tier_cfg["max_branch_depth"]:
            violations.append(_make_violation(
                tier, "shader", "SHADER_BRANCH_DEPTH_OVER_BUDGET", item["path"], item["max_branch_depth"], tier_cfg["max_branch_depth"],
                f"Dynamic branch nesting depth {item['max_branch_depth']} exceeds {tier} limit {tier_cfg['max_branch_depth']}",
                "Flatten nested branches using step/lerp/saturate or split passes.",
            ))
        if item["sampler_slots"] >= tier_cfg["max_sampler_slots_exclusive"]:
            violations.append(_make_violation(
                tier, "shader", "SHADER_SAMPLER_SLOTS_OVER_BUDGET", item["path"], item["sampler_slots"], tier_cfg["max_sampler_slots_exclusive"] - 1,
                f"Sampler slot usage {item['sampler_slots']} reaches/exceeds D3D limit (< {tier_cfg['max_sampler_slots_exclusive']})",
                "Pack channels into fewer textures or share SamplerState objects.",
            ))
        for issue in item["issues"]:
            violations.append(_make_violation(
                tier, "shader", issue["code"], item["path"], item["unbounded_loops"], 0,
                issue["detail"], "Bound all shader loops with compile-time constants.",
            ))
        if strict and item["sampler_count"] > 0 and len(item["explicit_sampler_registers"]) < item["sampler_count"]:
            violations.append(_make_violation(
                tier, "shader", "SHADER_MISSING_SAMPLER_REGISTER", item["path"], len(item["explicit_sampler_registers"]), item["sampler_count"],
                "Strict mode: sampler declarations missing explicit : register(sN) bindings",
                "Add explicit : register(sN) bindings to all samplers.",
            ))
    return violations


def _build_tier_verdict(
    t_cfg: dict[str, Any], dds_files: list[dict[str, Any]],
    total_vram: int, shader_files: list[dict[str, Any]], strict: bool,
) -> dict[str, Any]:
    t_viols = _evaluate_dds_for_tier(t_cfg, dds_files, total_vram) + _evaluate_shaders_for_tier(t_cfg, shader_files, strict)
    t_viols.sort(key=lambda v: (v["tier"], v["category"], v["code"], v["path"], v["message"]))
    budget_keys = (
        "max_total_vram_mib", "max_total_vram_bytes", "max_uncompressed_bytes",
        "max_uncompressed_dim", "max_shader_variants", "max_branch_depth", "max_sampler_slots_exclusive",
    )
    return {
        "tier": t_cfg["tier"], "passed": len(t_viols) == 0, "violation_count": len(t_viols),
        "budgets": {k: t_cfg[k] for k in budget_keys},
        "profile_metadata": {"source": t_cfg["source"], "p9": t_cfg["p9_metadata"], "p18_count": len(t_cfg["p18_profiles"])},
        "violations": t_viols,
    }


def run_audit(
    repo_root: Path, tier: str = "both", top_n: int = 10,
    dds_dir: Path | None = None, shader_dir: Path | None = None, strict: bool = False,
) -> dict[str, Any]:
    repo_root, dds_root, shader_root = repo_root.resolve(), (dds_dir or repo_root).resolve(), (shader_dir or repo_root).resolve()
    all_budgets = load_tier_budgets(repo_root)
    tiers_evaluated = ["intel-eco", "gpu-max"] if tier == "both" else [tier]
    dds_files = [parse_dds_file(p, _rel_posix(p, dds_root)) for p in _iter_files(dds_root, frozenset({".dds"}))]
    shader_files = [parse_shader_file(p, _rel_posix(p, shader_root)) for p in _iter_files(shader_root, SHADER_EXTS)]
    total_vram, total_variants = sum(d["vram_bytes"] for d in dds_files), sum(s["variant_count"] for s in shader_files)
    tier_verdicts = {t: _build_tier_verdict(all_budgets[t], dds_files, total_vram, shader_files, strict) for t in tiers_evaluated}
    all_violations = sorted(
        [v for t in tiers_evaluated for v in tier_verdicts[t]["violations"]],
        key=lambda v: (v["tier"], v["category"], v["code"], v["path"], v["message"]),
    )
    top_vram = sorted(dds_files, key=lambda d: (-d["vram_bytes"], d["path"]))[: max(0, top_n)]
    top_variants = sorted(shader_files, key=lambda s: (-s["variant_count"], -s["max_branch_depth"], s["path"]))[: max(0, top_n)]
    tier_passed = {t: tier_verdicts[t]["passed"] for t in tiers_evaluated}
    return {
        "schema_version": SCHEMA_VERSION, "repo_root": repo_root.as_posix(), "tiers_evaluated": tiers_evaluated,
        "summary": {
            "total_dds_files": len(dds_files), "total_vram_bytes": total_vram,
            "total_vram_mib": round(total_vram / MIB, 4), "total_shader_files": len(shader_files),
            "total_variants": total_variants, "total_violations": len(all_violations),
            "tier_passed": tier_passed, "all_passed": all(tier_passed.values()),
        },
        "dds_audit": {"scan_root": dds_root.as_posix(), "file_count": len(dds_files), "total_vram_bytes": total_vram, "total_vram_mib": round(total_vram / MIB, 4), "files": dds_files},
        "shader_audit": {"scan_root": shader_root.as_posix(), "file_count": len(shader_files), "total_variants": total_variants, "files": shader_files},
        "tier_verdicts": tier_verdicts,
        "top_vram_culprits": [{"path": d["path"], "format": d["format"], "vram_bytes": d["vram_bytes"], "vram_mib": d["vram_mib"], "width": d["width"], "height": d["height"]} for d in top_vram],
        "top_variant_culprits": [{"path": s["path"], "variant_count": s["variant_count"], "macro_count": s["macro_count"], "max_branch_depth": s["max_branch_depth"], "sampler_slots": s["sampler_slots"]} for s in top_variants],
        "violations": all_violations,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Dual-tier (intel-eco / gpu-max) DDS VRAM & HLSL/FX shader budget auditor.")
    p.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root containing P9/P18 profiles and assets.")
    p.add_argument("--tier", choices=("intel-eco", "gpu-max", "both"), default="both", help="Hardware budget tier to evaluate.")
    p.add_argument("--top-n", type=int, default=10, help="Maximum number of VRAM and variant culprits to report.")
    p.add_argument("--json-out", type=Path, default=None, help="Optional output path for deterministic JSON report.")
    p.add_argument("--dds-dir", type=Path, default=None, help="Optional override directory for DDS scanning.")
    p.add_argument("--shader-dir", type=Path, default=None, help="Optional override directory for HLSL/FX scanning.")
    p.add_argument("--strict", action="store_true", help="Enable strict sampler register binding checks.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    report = run_audit(args.repo_root, args.tier, args.top_n, args.dds_dir, args.shader_dir, args.strict)
    payload = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    return 0 if report["summary"]["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
