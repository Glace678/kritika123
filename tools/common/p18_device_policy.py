"""【模块职责】从 16 份明确的原生目标配置生成受宿主能力约束的预算。
【上游入口与下游输出】设备事实或手动 ID + XML → 建议后端、画质/帧帽、仅自有工坊缓存上限。
【线程模型与不变量】读不到 API 就不挑后端；温度/功率只是目标，不声称测量或改系统功耗。
【安全修改指南】物理内存上界不是 Jetsam 保证；实际只强制本项目明确接管的缓存。
"""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree as ET

from . import p18_device_facts as facts

PROFILES = Path(__file__).resolve().parents[2] / "kritika_test/profiles/p18"
IDS = tuple(f"T{number:02}" for number in range(1, 17))


def nums(element, key):
    return [int(value) for value in element.attrib[key].split(",")]


def load(ident):
    if ident not in IDS:
        raise ValueError("unknown Phase 18 tier ID")
    raw = (PROFILES / (ident + ".xml")).read_bytes()
    root = ET.fromstring(raw)
    if root.tag != "P18RenderPolicy" or root.get("id") != ident or root.get("targetOnly") != "true":
        raise ValueError("invalid local Phase 18 policy")
    display, render, memory, goals = (root.find(k) for k in ("Display", "Render", "Memory", "Goals"))
    return {
        "id": ident,
        "file_sha256": hashlib.sha256(raw).hexdigest(),
        "label": root.attrib["label"],
        "caps": nums(display, "caps"),
        "physics_hints": nums(display, "physicsHints"),
        "api": render.attrib["apiPreferences"].split(","),
        "scale_lo": int(render.attrib["scaleLowPct"]),
        "scale_hi": int(render.attrib["scaleHighPct"]),
        "particle_units": int(render.attrib["particles"]),
        "gi_cascades": int(render.attrib["giCascades"]),
        "volume": render.attrib["volume"],
        "mip_cut": int(render.attrib["mipCut"]),
        "target_bytes": int(memory.attrib["targetBytes"]),
        "host_pct": int(memory.attrib["hostPercent"]),
        "cache_kib": int(memory.attrib["ownedMotionCacheKiB"]),
        "temperature_goal_c": float(goals.attrib["temperatureC"]) or None,
        "power_goal_w": float(goals.attrib["powerW"]) or None,
    }


def frame_cap(candidates, refresh):
    if not refresh:
        return None
    eligible = [value for value in candidates if value <= refresh]
    return max(eligible) if eligible else refresh


def memory_target(policy, host):
    limits = []
    if policy["target_bytes"]:
        limits.append(policy["target_bytes"])
    if host["ram_mib"]:
        fraction = policy["host_pct"] or 40
        limits.append(host["ram_mib"] * 1048576 * fraction // 100)
    if host["free_mib"]:
        limits.append(host["free_mib"] * 1048576 // 2)
    return min(limits) if limits else None


def constrained(policy, host):
    fps = frame_cap(policy["caps"], host["refresh_hz"])
    memory = memory_target(policy, host)
    cache = policy["cache_kib"]
    if memory is not None:
        cache = min(cache, max(1, memory // 8192))
    scale = policy["scale_hi"]
    pressure = host["thermal"]
    if host["power"] in {"battery-saver", "low-power"} or pressure in {"serious", "severe", "critical"}:
        cache = max(1, cache // 2)
        scale = policy["scale_lo"]
        if fps is not None:
            fps = min(fps, 45)
    if pressure == "critical":
        cache = max(1, cache // 2)
        if fps is not None:
            fps = min(fps, 30)
    return {
        "render_cap_hz": fps,
        "internal_scale_percent": scale,
        "process_target_bytes": memory,
        "owned_motion_cache_kib": cache,
        "reported_thermal_state": pressure or "unknown",
    }


def resolve(host, manual=None, origin="supplied capability facts"):
    auto, reason = facts.choose(host)
    ident = manual or auto
    result = {
        "schema": "p18-render-plan-v1",
        "id": ident,
        "reason": reason,
        "fact_source": origin,
        "measured_device_performance": False,
        "applied_to_game": False,
        "manual_override": bool(manual),
    }
    if not ident:
        return result | {"backend": None, "render_cap_hz": None, "owned_motion_cache_kib": None}
    row = load(ident)
    backend = next((api for api in row["api"] if api in host["apis"]), None)
    result.update(constrained(row, host))
    return result | {
        "backend": backend,
        "backend_confirmed": backend is not None,
        "policy_sha256": row["file_sha256"],
        "declared_apis": host["apis"],
        "profile_preferences": row["api"],
        "physics_hints_hz": row["physics_hints"],
        "gi_cascades_target": row["gi_cascades"],
        "volume_target": row["volume"],
        "particle_units_target": row["particle_units"],
        "mip_cut_target": row["mip_cut"],
        "temperature_goal_c": row["temperature_goal_c"],
        "power_goal_w": row["power_goal_w"],
        "thermal_measurements": None,
        "opaque_front_to_back_hint": ident == "T10" and "powervr" in facts.normalized(host["gpu"]),
    }


def emit(path, plan):
    if plan.get("id") not in IDS:
        raise ValueError(
            "an unrecognized machine cannot emit an applied workshop budget; supply actual capabilities"
        )
    if path.exists() or path.is_symlink():
        raise ValueError("choose a new budget output path")
    raw = (json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "budget.json"
        temp.write_bytes(raw)
        os.link(temp, path)
    return hashlib.sha256(raw).hexdigest()


def workshop_budget(path, expected):
    if not re.fullmatch("[a-f0-9]{64}", expected or "") or path.stat().st_size > 32768:
        raise ValueError("expected independent SHA-256 of a small Phase 18 plan")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("workshop plan digest mismatch")
    plan = json.loads(raw)
    row = load(plan["id"])
    if plan.get("schema") != "p18-render-plan-v1" or plan.get("policy_sha256") != row["file_sha256"]:
        raise ValueError("wrong plan format or different profile revision")
    kib = plan.get("owned_motion_cache_kib")
    if type(kib) is not int or not 1 <= kib <= min(65536, row["cache_kib"]):
        raise ValueError("outside the approved local motion-cache budget")
    return {"id": row["id"], "owned_motion_cache_kib": kib, "source_sha256": expected}
