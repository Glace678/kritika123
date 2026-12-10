#!/usr/bin/env python3
"""Phase 5 Hardware Profiler & 5-Tier High-Refresh XML Legality Validator for Kritika (JFZR.exe).

1. Recommends the optimal P5 profile (tier1..tier5), Intel 12-14th Gen P-Core affinity mask,
   32-bit VAS cache budget, and D3D9/DXVK mode from hardware topology inputs.
2. Strictly validates all P5 XML profiles and dxvk.conf against docs/ENGINE_CONFIG_REGISTRY_490.json,
   docs/ENGINE_CONFIG_CATALOG.json, and AppleMain Option type schemas (zero fictitious keys).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = REPO_ROOT / "docs" / "ENGINE_CONFIG_REGISTRY_490.json"
DEFAULT_CATALOG = REPO_ROOT / "docs" / "ENGINE_CONFIG_CATALOG.json"
DEFAULT_GPU_MODELS = REPO_ROOT / "tools" / "p4-gpu-models.json"
DEFAULT_P5_DIR = REPO_ROOT / "kritika_test" / "profiles" / "p5"


def discover_apple_high() -> Path | None:
    candidates: list[Path] = []
    env_res = os.environ.get("KRITIKA_RESOURCE_DIR")
    if env_res:
        candidates.append(Path(env_res) / "AppleMain" / "DefaultHigh.xml")
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    if env_root:
        candidates.append(Path(env_root) / "Resource" / "AppleMain" / "DefaultHigh.xml")
    candidates.extend([
        REPO_ROOT / "Resource" / "AppleMain" / "DefaultHigh.xml",
        REPO_ROOT.parent / "Resource" / "AppleMain" / "DefaultHigh.xml",
        REPO_ROOT.parents[2] / "Resource" / "AppleMain" / "DefaultHigh.xml" if len(REPO_ROOT.parents) > 2 else REPO_ROOT,
        Path(r"E:\疾风之刃\Resource\AppleMain\DefaultHigh.xml"),
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


DEFAULT_APPLE_HIGH = discover_apple_high()

MIB = 1024 * 1024

P5_TIERS = (
    "tier1-handheld-60hz",
    "tier2-mainstream-120hz",
    "tier3-esports-144hz",
    "tier4-highrefresh-165hz",
    "tier5-flagship-240hz",
)

# Exact Option XML type & bounds verified from JFZR.exe (0x00D856C0..0x00D87854, 0x00D8B910) & AppleMain/Default*.xml
APPROVED_OPTION_SCHEMA: dict[str, tuple[str, float, float]] = {
    "FXAAEnable": ("uint32", 0, 1),
    "TextureSize": ("uint32", 0, 2),
    "BackGlowEffect": ("uint32", 0, 1),
    "DofEffect": ("uint32", 0, 1),
    "ShadowRendering": ("uint32", 0, 1),
    "DynamicLight": ("uint32", 0, 1),
    "BillboardRendering": ("uint32", 0, 1),
    "LightMapQuality": ("uint32", 0, 3),
    "ObjectQuantity": ("uint32", 0, 2),
    "EffectPerformance": ("uint32", 0, 2),
    "BlurEffect": ("uint32", 0, 1),
    "ClimateEffect": ("uint32", 0, 1),
    "RenderingDistance": ("float", 100.0, 1000.0),
    "EnableOffScreenEffect": ("bool", 0, 1),
    "StarFilterQuality": ("int32", 0, 3),
    "BloomQuality": ("int32", 0, 3),
    "RefreshRateLock": ("uint32", 0, 1),
    # Native PE32 clamp proven at VA 0x00D882FD / 0x00D8B910 (.rdata 0x024886A0=10.0f, 0x0254E510=500.0f)
    "ForegroundMaxFrameRate": ("float", 10.0, 500.0),
    "BackgroundMaxFrameRate": ("float", 10.0, 500.0),
}

APPROVED_SYSTEM_VALUES: dict[tuple[str, str], object] = {
    ("cache", "animationformatcachememory"): ("bytes_mib_range", 16, 128),
    ("cache", "sharedtexturecachememory"): ("bytes_mib_range", 16, 128),
    ("cache", "sharedeffecttexturecachememory"): ("bytes_mib_range", 16, 128),
    ("cache", "sharedmapobjecttexturecachememory"): ("bytes_mib_range", 16, 128),
    ("graphics", "backgroundloadmipmap"): {"true"},
    ("preload", "usemappreload"): {"true"},
    ("dev", "emptyworkingset"): {"false"},
    ("physx", "timestepinverse"): {"60", "120"},
    ("physx", "interation"): {"8", "10"},
    ("physx", "gpuheapsize"): {"32"},
    ("physx", "hwpagemax"): {"256"},
    ("physx", "hwconvexmax"): {"2048"},
    ("physx", "loadstaticobject"): {"true"},
    ("physx", "enablevisualization"): {"false"},
}

APPROVED_DXVK_KEYS = {
    "d3d9.maxFrameRate",
    "d3d9.presentInterval",
    "d3d9.numBackBuffers",
    "d3d9.tearFree",
    "d3d9.evictManagedOnUnlock",
    "d3d9.dpiAware",
    "d3d9.samplerAnisotropy",
    "d3d9.maxAvailableMemory",
    "dxvk.enableGraphicsPipelineLibrary",
    "dxvk.enableAsync",
    "dxvk.gplAsyncCache",
    "dxvk.numCompilerThreads",
    "dxvk.hud",
}


def load_engine_evidence(registry_path: Path, catalog_path: Path) -> tuple[set[tuple[str, str]], dict[str, dict]]:
    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    cat = json.loads(catalog_path.read_text(encoding="utf-8"))

    writable_system: set[tuple[str, str]] = set()
    for row in cat.get("registrations", []):
        if row.get("profile_writable") and row.get("classification") != "dangerous-no-write":
            writable_system.add((row["section"].casefold(), row["key"].casefold()))
    for row in cat.get("nonregistrar_reader_evidence", []):
        if row.get("profile_writable"):
            writable_system.add((row["section"].casefold(), row["key"].casefold()))

    option_fields = reg.get("option_xml_fields", {})
    return writable_system, option_fields


def load_apple_option_types(apple_high_path: Path | None) -> dict[str, str]:
    if apple_high_path is None or not apple_high_path.is_file():
        return {}
    raw = apple_high_path.read_bytes()
    text = raw.decode("utf-16le" if raw.startswith(b"\xff\xfe") else "utf-8-sig")
    root = ET.fromstring(text)
    opt = root.find("Option")
    if opt is None:
        return {}
    return {child.tag: child.get("type", "") for child in opt if child.get("type")}


def validate_profile_xml(
    xml_path: Path,
    writable_system: set[tuple[str, str]],
    option_fields: dict[str, dict],
    apple_types: dict[str, str],
) -> dict[str, object]:
    raw_text = xml_path.read_text(encoding="utf-8")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", raw_text, re.I):
        raise ValueError(f"{xml_path.name}: DTD/ENTITY prohibited")
    root = ET.fromstring(raw_text)
    expected_name = xml_path.stem
    if root.tag != "KritikaProfile" or root.get("name") != expected_name:
        raise ValueError(f"{xml_path.name}: root must be <KritikaProfile name='{expected_name}'>")

    warmup = int(root.get("warmupMiB", "-1"))
    if not (0 <= warmup <= 128):
        raise ValueError(f"{xml_path.name}: warmupMiB={warmup} out of [0, 128]")

    sys_el = root.find("System")
    opt_el = root.find("Option")
    if sys_el is None or opt_el is None:
        raise ValueError(f"{xml_path.name}: missing <System> or <Option>")

    seen_sys: set[tuple[str, str]] = set()
    total_cache_bytes = 0
    sys_count = 0
    for sec in sys_el:
        for prop in sec:
            pair = (sec.tag.casefold(), prop.tag.casefold())
            if pair in seen_sys:
                raise ValueError(f"{xml_path.name}: duplicate System key {sec.tag}/{prop.tag}")
            seen_sys.add(pair)
            if pair not in writable_system or pair not in APPROVED_SYSTEM_VALUES:
                raise ValueError(
                    f"{xml_path.name}: illegal or unverified System key {sec.tag}/{prop.tag} (not in 490/catalog writable domain)"
                )
            if list(prop) or set(prop.attrib.keys()) != {"value"}:
                raise ValueError(f"{xml_path.name}: malformed System leaf {sec.tag}/{prop.tag}")
            val = prop.attrib["value"]
            rule = APPROVED_SYSTEM_VALUES[pair]
            if isinstance(rule, tuple) and rule[0] == "bytes_mib_range":
                _, lo_m, hi_m = rule
                n_bytes = int(val)
                if n_bytes % MIB != 0 or not (lo_m * MIB <= n_bytes <= hi_m * MIB):
                    raise ValueError(f"{xml_path.name}: cache {prop.tag}={val} out of [{lo_m}, {hi_m}] MiB")
                total_cache_bytes += n_bytes
            elif isinstance(rule, set):
                if val not in rule:
                    raise ValueError(f"{xml_path.name}: {sec.tag}/{prop.tag}={val!r} not in {sorted(rule)}")
            sys_count += 1

    if total_cache_bytes > 256 * MIB:
        raise ValueError(f"{xml_path.name}: total Cache memory {total_cache_bytes // MIB} MiB exceeds 256 MiB 32-bit safe cap")

    seen_opt: set[str] = set()
    fg_fps = None
    refresh_lock = None
    for child in opt_el:
        tag = child.tag
        if tag in seen_opt:
            raise ValueError(f"{xml_path.name}: duplicate Option key {tag}")
        seen_opt.add(tag)
        if tag not in option_fields or not option_fields[tag].get("reader_probe_va"):
            raise ValueError(f"{xml_path.name}: illegal Option key {tag} (no native reader VA in JFZR.exe)")
        if tag not in APPROVED_OPTION_SCHEMA:
            raise ValueError(f"{xml_path.name}: Option key {tag} outside P5 tuning schema")
        if list(child) or set(child.attrib.keys()) != {"type", "value"}:
            raise ValueError(f"{xml_path.name}: malformed Option leaf {tag}")
        expected_type, lo, hi = APPROVED_OPTION_SCHEMA[tag]
        got_type = child.attrib["type"]
        if got_type != expected_type:
            raise ValueError(f"{xml_path.name}: {tag} type={got_type!r} != expected {expected_type!r}")
        if apple_types and tag in apple_types and apple_types[tag] != got_type:
            raise ValueError(f"{xml_path.name}: {tag} type={got_type!r} mismatches AppleMain {apple_types[tag]!r}")
        raw_val = child.attrib["value"]
        if expected_type == "bool":
            if raw_val not in ("true", "false"):
                raise ValueError(f"{xml_path.name}: {tag} invalid bool {raw_val!r}")
        elif expected_type in ("uint32", "int32"):
            iv = int(raw_val)
            if not (int(lo) <= iv <= int(hi)):
                raise ValueError(f"{xml_path.name}: {tag}={iv} out of [{int(lo)}, {int(hi)}]")
            if tag == "RefreshRateLock":
                refresh_lock = iv
        elif expected_type == "float":
            fv = float(raw_val)
            if not (lo <= fv <= hi):
                raise ValueError(f"{xml_path.name}: {tag}={fv} out of [{lo}, {hi}]")
            if tag == "ForegroundMaxFrameRate":
                fg_fps = fv

    return {
        "profile": expected_name,
        "file": str(xml_path.relative_to(REPO_ROOT)) if xml_path.is_relative_to(REPO_ROOT) else str(xml_path),
        "valid": True,
        "warmup_mib": warmup,
        "cache_total_mib": total_cache_bytes // MIB,
        "system_keys_verified": sys_count,
        "option_keys_verified": len(seen_opt),
        "foreground_max_fps": fg_fps,
        "refresh_rate_lock": refresh_lock,
    }


def validate_dxvk_conf(conf_path: Path) -> dict[str, object]:
    if not conf_path.is_file():
        raise FileNotFoundError(f"Missing dxvk.conf: {conf_path}")
    parsed: dict[str, str] = {}
    for lineno, raw_line in enumerate(conf_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"dxvk.conf:{lineno}: invalid syntax {raw_line!r}")
        key, val = [part.strip() for part in line.split("=", 1)]
        if key not in APPROVED_DXVK_KEYS:
            raise ValueError(f"dxvk.conf:{lineno}: unapproved DXVK key {key!r}")
        parsed[key] = val
    for required in ("d3d9.maxFrameRate", "d3d9.numBackBuffers", "dxvk.enableAsync"):
        if required not in parsed:
            raise ValueError(f"dxvk.conf missing required key: {required}")
    return {
        "file": str(conf_path.relative_to(REPO_ROOT)) if conf_path.is_relative_to(REPO_ROOT) else str(conf_path),
        "valid": True,
        "keys_verified": len(parsed),
        "settings": parsed,
    }


def validate_all_p5_profiles(
    p5_dir: Path = DEFAULT_P5_DIR,
    registry_path: Path = DEFAULT_REGISTRY,
    catalog_path: Path = DEFAULT_CATALOG,
    apple_high_path: Path | None = DEFAULT_APPLE_HIGH,
) -> dict[str, object]:
    writable_system, option_fields = load_engine_evidence(registry_path, catalog_path)
    apple_types = load_apple_option_types(apple_high_path)
    results = []
    for tier in P5_TIERS:
        xml_path = p5_dir / f"{tier}.xml"
        if not xml_path.is_file():
            raise FileNotFoundError(f"Missing required P5 profile: {xml_path}")
        results.append(validate_profile_xml(xml_path, writable_system, option_fields, apple_types))
    dxvk_res = validate_dxvk_conf(p5_dir / "dxvk.conf")
    return {
        "all_valid": True,
        "registry_490_verified": True,
        "apple_main_schema_verified": bool(apple_types),
        "profiles": results,
        "dxvk_conf": dxvk_res,
    }


def infer_intel_hybrid_topology(cpu_model: str, p_cores: int | None, e_cores: int | None, smt_p: bool | None) -> tuple[int, int, bool, bool]:
    """Resolve (p_cores, e_cores, smt_on_pcores, is_hybrid) from explicit args or CPU model heuristics."""
    model_low = (cpu_model or "").lower()
    if p_cores is not None and e_cores is not None:
        smt = True if smt_p is None else smt_p
        return p_cores, e_cores, smt, (p_cores > 0 and e_cores > 0)

    # Common Intel 12th-14th Gen hybrid desktop/mobile table when only --cpu-model is passed
    known_hybrid = [
        (r"14900|13900|13950|13980|14900hx", (8, 16, True)),
        (r"12900", (8, 8, True)),
        (r"14700", (8, 12, True)),
        (r"13700", (8, 8, True)),
        (r"12700", (8, 4, True)),
        (r"14600|13600|13500|14500", (6, 8, True)),
        (r"12600k|12600kf", (6, 4, True)),
        (r"13400|14400", (6, 4, True)),
    ]
    for pat, (pc, ec, smt_default) in known_hybrid:
        if re.search(pat, model_low):
            return (
                p_cores if p_cores is not None else pc,
                e_cores if e_cores is not None else ec,
                smt_default if smt_p is None else smt_p,
                True,
            )

    pc_final = p_cores if p_cores is not None else max(2, (os.cpu_count() or 4) // 2)
    ec_final = e_cores if e_cores is not None else 0
    smt_final = True if smt_p is None else smt_p
    return pc_final, ec_final, smt_final, (pc_final > 0 and ec_final > 0)


def compute_pcore_affinity_mask(p_cores: int, e_cores: int, smt_on_pcores: bool = True) -> dict[str, object]:
    """Compute Win32 ProcessAffinityMask pinning JFZR.exe strictly to P-Core logical processors.

    On Intel 12-14th Gen hybrid CPUs under Windows 10/11, P-Core logical processors occupy the lower indices
    [0 .. P_logical - 1], while E-Cores occupy [P_logical .. P_logical + E_cores - 1].
    """
    p_logical = p_cores * (2 if smt_on_pcores else 1)
    # 32-bit WoW64 process affinity mask is a 32-bit DWORD_PTR (up to 32 logical processors in group 0)
    effective_p_bits = max(1, min(p_logical, 32))
    p_mask = (1 << effective_p_bits) - 1
    total_logical = p_logical + max(0, e_cores)
    all_bits = max(1, min(total_logical, 32))
    full_mask = (1 << all_bits) - 1
    is_hybrid = p_cores > 0 and e_cores > 0
    return {
        "is_hybrid_architecture": is_hybrid,
        "p_cores": p_cores,
        "e_cores": e_cores,
        "smt_on_pcores": smt_on_pcores,
        "p_logical_threads": p_logical,
        "total_logical_threads": total_logical,
        "recommended_affinity_mask_hex": f"0x{p_mask:08X}" if is_hybrid else f"0x{full_mask:08X}",
        "recommended_affinity_mask_int": p_mask if is_hybrid else full_mask,
        "bind_pcores_recommended": is_hybrid,
        "rationale": (
            f"Pinning JFZR.exe QPC spin-wait render thread (0x00E62906) to P-Cores [0..{effective_p_bits - 1}] "
            f"excludes {e_cores} E-Cores to prevent P<->E migration & L3 ring latency spikes."
            if is_hybrid
            else "Homogeneous CPU topology detected; full process affinity mask retained."
        ),
    }


def _normalize_gpu_key(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"\((?:r|tm|c)\)", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def lookup_gpu_score(gpu_model: str | None) -> int | None:
    if not gpu_model or not DEFAULT_GPU_MODELS.is_file():
        return None
    data = json.loads(DEFAULT_GPU_MODELS.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    key = _normalize_gpu_key(gpu_model)
    stripped = re.sub(r"^(?:nvidia|amd|ati)\s+", "", key).strip()
    ref_score = data.get("reference_score")

    # Real schema in tools/p4-gpu-models.json: {"reference_score": 5501, "vendors": {"Nvidia": [...], "AMD": [...], "Etc": [...]}}
    vendors = data.get("vendors")
    if isinstance(vendors, dict) and isinstance(ref_score, int):
        all_models: list[str] = []
        for vendor_models in vendors.values():
            if isinstance(vendor_models, list):
                for m in vendor_models:
                    if isinstance(m, str) and m.strip():
                        all_models.append(_normalize_gpu_key(m))
        # Exact match first
        for cand in (key, stripped):
            if cand in all_models:
                return ref_score
        # Longest substring match (so "geforce rtx 5060 ti" beats "geforce rtx 5060")
        best_len = 0
        for m in all_models:
            m_no_gfx = re.sub(r"\s+graphics$", "", m)
            if (m in key or m in stripped or m_no_gfx in stripped) and len(m) > best_len:
                best_len = len(m)
        if best_len > 0:
            return ref_score

    # Legacy dict fallback if ever provided
    entries = data.get("models", data)
    if isinstance(entries, dict):
        if key in entries and isinstance(entries[key], int):
            return entries[key]
        for k, v in entries.items():
            if isinstance(v, int) and (k.lower() in key or key in k.lower()):
                return v
    return None


def recommend_hardware_profile(
    cpu_model: str = "",
    p_cores: int | None = None,
    e_cores: int | None = None,
    smt_on_pcores: bool | None = None,
    ram_gb: float = 16.0,
    vram_gb: float = 6.0,
    refresh_hz: float = 144.0,
    gpu_model: str = "",
    handheld: bool = False,
) -> dict[str, object]:
    pc, ec, smt_p, _ = infer_intel_hybrid_topology(cpu_model, p_cores, e_cores, smt_on_pcores)
    affinity = compute_pcore_affinity_mask(pc, ec, smt_p)
    gpu_score = lookup_gpu_score(gpu_model)

    gpu_low = (gpu_model or "").lower()
    is_vega_igpu = (
        bool(re.search(r"\bvega\s*(3|6|7|8|10|11)\b", gpu_low))
        or "radeon(tm) graphics" in gpu_low
        or "radeon graphics" in gpu_low
    )
    is_igpu = (
        handheld
        or (vram_gb > 0.0 and vram_gb <= 2.5)
        or is_vega_igpu
        or any(tok in gpu_low for tok in ("uhd", "iris", "680m", "780m", "890m", "steam deck", "apu"))
    )
    is_high_tier_rtx = bool(re.search(r"\brtx\s*(30|40|50)(60|70|80|90)\b", gpu_low))
    is_intel_arc = bool(re.search(r"\barc(?:\(tm\))?\s", gpu_low))
    min_vram_tier3_gb = 7500.0 / 1024.0
    min_vram_tier5_gb = (7500.0 / 1024.0) if is_high_tier_rtx else 9.57

    reasons: list[str] = []
    if is_igpu or ram_gb < 12.0 or refresh_hz < 90.0:
        tier = "tier1-handheld-60hz"
        target_fps = 60
        reasons.append("Handheld/iGPU, <12 GiB RAM, or <=60-75Hz display detected -> 128 MiB cache + VSync ON to stop QPC spin power drain.")
    elif refresh_hz < 138.0 or (vram_gb > 0.0 and vram_gb < 5.66) or pc < 4:
        tier = "tier2-mainstream-120hz"
        target_fps = 120
        reasons.append("120Hz display class or 4-5 GiB mainstream dGPU -> 192 MiB cache + 120Hz unlocked immediate present.")
    elif refresh_hz < 160.0 or (vram_gb > 0.0 and vram_gb < min_vram_tier3_gb) or pc < 6:
        tier = "tier3-esports-144hz"
        target_fps = 144
        reasons.append("144Hz class or 6-8 GiB esports dGPU -> 192 MiB cache + 120Hz PhysX substep + zero-blur low-latency preset.")
    elif refresh_hz < 220.0 or (vram_gb > 0.0 and vram_gb < min_vram_tier5_gb) or ram_gb < 23.0 or pc < 8:
        tier = "tier4-highrefresh-165hz"
        target_fps = 165
        reasons.append("165Hz enthusiast display with >=8 GiB VRAM & >=6 P-Cores -> 224 MiB cache + 165Hz high-detail preset.")
    else:
        tier = "tier5-flagship-240hz"
        target_fps = 240
        reasons.append("240Hz+ flagship display with >=8 P-Cores, >=24 GiB RAM & flagship/high-tier RTX VRAM -> 256 MiB max safe 32-bit cache + 240Hz anti-jitter preset.")

    # DXVK recommendation: beneficial for Vulkan-capable modern dGPUs at >=144Hz or Intel Arc to bypass D3D9 draw-call bottleneck
    dxvk_recommended = (not is_igpu and vram_gb >= 5.66 and target_fps >= 144) or is_intel_arc
    renderer_flag = "dxvk" if dxvk_recommended else "native"

    cli_parts = [
        "KritikaLauncher.exe",
        f"--profile p5/{tier}",
        "--fast-overlay",
    ]
    if affinity["bind_pcores_recommended"]:
        cli_parts.append("--pcore-affinity")
    cli_parts.append("--mem-guard 3481")
    if dxvk_recommended:
        cli_parts.append("--renderer dxvk")

    return {
        "input_hardware": {
            "cpu_model": cpu_model or "unspecified",
            "gpu_model": gpu_model or "unspecified",
            "gpu_catalog_score": gpu_score,
            "ram_gb": ram_gb,
            "vram_gb": vram_gb,
            "refresh_hz": refresh_hz,
            "handheld_or_igpu": is_igpu,
        },
        "recommended_profile": tier,
        "recommended_profile_arg": f"p5/{tier}",
        "target_foreground_fps": target_fps,
        "cpu_topology_and_affinity": affinity,
        "renderer_recommendation": {
            "preferred_mode": renderer_flag,
            "fallback_mode": "native",
            "dxvk_evict_managed_on_unlock": True,
            "note": (
                "Optional DXVK-D3D9 recommended to offload D3D9 draw-call & shader compile stalls via Vulkan GPL/Async; instant rollback via --renderer native."
                if dxvk_recommended
                else "Native Windows D3D9 recommended for minimal VAS footprint on iGPU/entry-level VRAM; DXVK remains optional."
            ),
        },
        "vas_32bit_guard": {
            "laa_4gib_ceiling_mib": 4096,
            "critical_watermark_gib": 3.4,
            "critical_watermark_mib": 3481,
        },
        "recommended_launcher_command": " ".join(cli_parts),
        "reasons": reasons,
    }


def run_self_test() -> dict[str, object]:
    validation = validate_all_p5_profiles()
    cases = [
        ("handheld_60hz", dict(cpu_model="AMD Custom APU 0405", p_cores=4, e_cores=0, ram_gb=16, vram_gb=2, refresh_hz=60, handheld=True), "tier1-handheld-60hz"),
        ("mainstream_120hz", dict(cpu_model="Intel Core i5-10400F", p_cores=6, e_cores=0, ram_gb=16, vram_gb=6, refresh_hz=120, gpu_model="GeForce GTX 1660 SUPER"), "tier2-mainstream-120hz"),
        ("esports_144hz", dict(cpu_model="Intel Core i5-13400F", p_cores=6, e_cores=4, ram_gb=16, vram_gb=8, refresh_hz=144, gpu_model="GeForce RTX 4060"), "tier3-esports-144hz"),
        ("highrefresh_165hz", dict(cpu_model="Intel Core i7-13700K", p_cores=8, e_cores=8, ram_gb=32, vram_gb=12, refresh_hz=165, gpu_model="GeForce RTX 4070"), "tier4-highrefresh-165hz"),
        ("flagship_240hz", dict(cpu_model="Intel Core i9-14900K", p_cores=8, e_cores=16, ram_gb=64, vram_gb=24, refresh_hz=240, gpu_model="GeForce RTX 4090"), "tier5-flagship-240hz"),
        ("rtx5060ti_8gb_240hz", dict(cpu_model="Intel Core i7-14700K", p_cores=8, e_cores=12, ram_gb=32, vram_gb=8, refresh_hz=240, gpu_model="NVIDIA GeForce RTX 5060 Ti"), "tier5-flagship-240hz"),
        ("discrete_rx_vega64_144hz", dict(cpu_model="AMD Ryzen 7 5800X", p_cores=8, e_cores=0, ram_gb=16, vram_gb=8, refresh_hz=144, gpu_model="AMD Radeon RX Vega 64"), "tier3-esports-144hz"),
        ("intel_arc_tm_120hz", dict(cpu_model="Intel Core i5-13400F", p_cores=6, e_cores=4, ram_gb=16, vram_gb=12, refresh_hz=120, gpu_model="Intel(R) Arc(TM) B580 Graphics"), "tier2-mainstream-120hz"),
        ("low_ram_safety_cap", dict(cpu_model="Intel Core i7-12700K", p_cores=8, e_cores=4, ram_gb=8, vram_gb=8, refresh_hz=240, gpu_model="GeForce RTX 3070"), "tier1-handheld-60hz"),
    ]
    matrix_results = []
    for label, kwargs, expected_tier in cases:
        rec = recommend_hardware_profile(**kwargs)
        if rec["recommended_profile"] != expected_tier:
            raise AssertionError(f"Self-test {label} expected {expected_tier}, got {rec['recommended_profile']}")
        if label == "rtx5060ti_8gb_240hz" and rec["input_hardware"]["gpu_catalog_score"] != 5501:
            raise AssertionError(f"Expected RTX 5060 Ti catalog score 5501, got {rec['input_hardware']['gpu_catalog_score']}")
        if label == "discrete_rx_vega64_144hz" and rec["input_hardware"]["handheld_or_igpu"]:
            raise AssertionError("Discrete RX Vega 64 must NOT be classified as iGPU")
        if label == "intel_arc_tm_120hz" and rec["renderer_recommendation"]["preferred_mode"] != "dxvk":
            raise AssertionError("Intel(R) Arc(TM) must recommend dxvk")
        if kwargs.get("e_cores", 0) > 0 and not rec["cpu_topology_and_affinity"]["bind_pcores_recommended"]:
            raise AssertionError(f"Self-test {label} failed to enable hybrid P-Core affinity")
        matrix_results.append({
            "case": label,
            "recommended_profile": rec["recommended_profile"],
            "affinity_mask": rec["cpu_topology_and_affinity"]["recommended_affinity_mask_hex"],
            "renderer": rec["renderer_recommendation"]["preferred_mode"],
        })
    return {
        "self_test_passed": True,
        "validation": validation,
        "archetype_matrix": matrix_results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="Validate all P5 XML profiles and dxvk.conf against 490 registry")
    parser.add_argument("--self-test", action="store_true", help="Run full validation + 6-archetype recommendation self-test")
    parser.add_argument("--cpu-model", type=str, default="", help="CPU model name (e.g. 'Intel Core i7-13700K')")
    parser.add_argument("--p-cores", type=int, default=None, help="Number of CPU Performance Cores (P-Cores)")
    parser.add_argument("--e-cores", type=int, default=None, help="Number of CPU Efficiency Cores (E-Cores, 0 if homogeneous)")
    parser.add_argument("--no-smt", action="store_true", help="Disable Hyper-Threading assumption on P-Cores")
    parser.add_argument("--ram-gb", type=float, default=16.0, help="System RAM in GiB")
    parser.add_argument("--vram-gb", type=float, default=8.0, help="Dedicated GPU VRAM in GiB")
    parser.add_argument("--refresh-hz", type=float, default=144.0, help="Display refresh rate in Hz")
    parser.add_argument("--gpu-model", type=str, default="", help="GPU model name")
    parser.add_argument("--handheld", action="store_true", help="Handheld / low-power APU mode")
    parser.add_argument("--output", type=Path, help="Optional JSON output file")
    args = parser.parse_args()

    if args.self_test:
        payload_obj = run_self_test()
    elif args.validate_only:
        payload_obj = validate_all_p5_profiles()
    else:
        val = validate_all_p5_profiles()
        rec = recommend_hardware_profile(
            cpu_model=args.cpu_model,
            p_cores=args.p_cores,
            e_cores=args.e_cores,
            smt_on_pcores=(False if args.no_smt else None),
            ram_gb=args.ram_gb,
            vram_gb=args.vram_gb,
            refresh_hz=args.refresh_hz,
            gpu_model=args.gpu_model,
            handheld=args.handheld,
        )
        payload_obj = {"profiles_legality_verified": val["all_valid"], "recommendation": rec}

    out_text = json.dumps(payload_obj, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(out_text, encoding="utf-8")
    sys.stdout.write(out_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
