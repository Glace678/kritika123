"""【模块职责】探测本机 GPU 显存、CPU 核心与内存，基于模型预测控制（MPC）自动选择最优画质档位与帧时间目标。
【上游入口与下游输出】读取系统只读硬件信息与 kritika_test/profiles/p9 目录，输出推荐档位与 MPC 参数 JSON。
【线程模型与不变量】纯只读探测；绝不修改驱动注册表或系统全局电源计划。
【安全修改指南（供人类与轻量 AI 阅读）】所有档位必须对应 profiles/p9 下真实存在的 XML 文件。
"""
import argparse
import json
import os
import platform
import subprocess
from pathlib import Path
from common import p18_tuning_cli

PROFILES_DIR = Path(__file__).resolve().parents[1] / "kritika_test" / "profiles" / "p9"


def cgroup_scopes(proc, root):
    """Current unified cgroup and its ancestors; kernel limits compose across the hierarchy."""
    membership = proc / "self" / "cgroup"
    root = root.resolve()
    member = root
    if membership.is_file():
        for row in membership.read_text(encoding="utf8").splitlines():
            if row.startswith("0::"):
                member = (root / row[3:].lstrip("/")).resolve()
                break
    if not member.is_relative_to(root):
        raise ValueError("cgroup membership is outside the mounted hierarchy")
    while member.is_relative_to(root):
        yield member
        if member == root:
            return
        member = member.parent


def scope_limits(scope):
    memory = scope / "memory.max"
    cpu = scope / "cpu.max"
    ram = quota = None
    if memory.is_file():
        cap = memory.read_text(encoding="ascii").strip()
        if cap.isdecimal():
            ram = int(cap) // 1048576
    if cpu.is_file():
        share, period = cpu.read_text(encoding="ascii").split()
        if share.isdecimal() and int(period) > 0:
            quota = max(1, (int(share) + int(period) - 1) // int(period))
    return ram, quota


def linux_limits():
    proc = Path("/proc")
    ram, quota = 0, None
    for row in (proc / "meminfo").read_text(encoding="ascii").splitlines():
        if row.startswith("MemTotal:"):
            ram = int(row.split()[1]) // 1024
            break
    for scope in cgroup_scopes(proc, Path("/sys/fs/cgroup")):
        cap, cores = scope_limits(scope)
        if cap is not None:
            ram = min(ram, cap)
        if cores is not None:
            quota = cores if quota is None else min(quota, cores)
    return ram, quota


def windows_probe(hw):
    # Force the child encoding rather than guessing the locale of its output pipe.
    ps = (
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
        "$ErrorActionPreference='Stop';"
        "$g=Get-CimInstance Win32_VideoController | Sort-Object AdapterRAM -Descending | Select-Object -First 1;"
        "$m=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory;"
        "[pscustomobject]@{name=[string]$g.Name;vram=[math]::Round($g.AdapterRAM/1MB);"
        "memory=[math]::Round($m/1MB)} | ConvertTo-Json -Compress"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                            timeout=8, check=True)
    facts = json.loads(result.stdout.decode("utf-8-sig"))
    hw.update(gpu_name=facts["name"].strip() or "unavailable",
              vram_mb=max(0, int(facts["vram"])), ram_mb=max(0, int(facts["memory"])),
              vram_source="Win32_VideoController.AdapterRAM; may underreport large GPUs",
              memory_source="Win32_ComputerSystem")


def available_cores():
    fallback = os.cpu_count() or 1
    if not hasattr(os, "sched_getaffinity"):
        return fallback, ""
    try:
        return len(os.sched_getaffinity(0)), ""
    except OSError as error:
        return fallback, "CPU affinity unavailable: " + type(error).__name__


def probe_hardware() -> dict:
    cores, notice = available_cores()
    hw = {"os": platform.system(), "arch": platform.machine(), "cpu_cores": cores, "ram_mb": 0,
          "gpu_name": "unavailable", "vram_mb": 0, "vram_source": "not measured",
          "memory_source": "not measured", "probe_notice": notice}
    try:
        if hw["os"] == "Windows":
            windows_probe(hw)
        elif hw["os"] == "Linux":
            ram, quota = linux_limits()
            hw.update(ram_mb=ram, cpu_cores=min(cores, quota or cores), memory_source="procfs/cgroup limit")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        probe_failure = "hardware facts unavailable: " + type(error).__name__
        hw["probe_notice"] = "; ".join(filter(None, (notice, probe_failure)))
    return hw


def profile_budget(vram, cores, is_igpu):
    if vram < 1024:
        return "potato-512mb-720p-30fps.xml", 30, 384
    if vram < 2048:
        return "legacy-1gb-gtx650-hd7750-60fps.xml", 60, 768
    if vram < 4096:
        if is_igpu:
            return "ultrabook-igpu-60fps.xml", 60, 1536
        return "legacy-2gb-gtx750ti-rx550-60fps.xml", 60, 1792
    if vram < 8192 and cores < 12:
        return "desktop-mid-120fps.xml", 120, 3584
    if cores >= 12:
        return "desktop-high-144hz.xml", 144, min(6144, int(vram * 0.8))
    return "desktop-gpu-balanced-144hz.xml", 144, int(vram * 0.75)


def select_mpc_profile(hw: dict) -> dict:
    gpu_low = hw["gpu_name"].lower()
    is_igpu = any(k in gpu_low for k in ("uhd", "iris", "vega", "radeon(tm) graphics", "intel"))
    profile, target_fps, vram_budget_mb = profile_budget(hw["vram_mb"], hw["cpu_cores"], is_igpu)
    frame_budget_ms = round(1000.0 / target_fps, 3)
    profile_path = PROFILES_DIR / profile
    return {
        "hardware": hw,
        "recommended_profile": profile,
        "profile_exists": profile_path.is_file(),
        "target_fps": target_fps,
        "mpc_frame_budget_ms": frame_budget_ms,
        "mpc_safety_margin_ms": round(frame_budget_ms * 0.12, 3),
        "vram_budget_mb": vram_budget_mb,
        "dynamic_res_scale_bounds": [0.70, 1.00],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Zenith MPC Hardware Frame-Pacing Tuner")
    parser.add_argument("--vram-mb", type=int, default=0)
    parser.add_argument("--cores", type=int, default=0)
    p18_tuning_cli.options(parser)
    args = parser.parse_args()
    hw = probe_hardware()
    if args.vram_mb > 0:
        hw.update(vram_mb=args.vram_mb, vram_source="operator override")
    if args.cores > 0:
        hw.update(cpu_cores=args.cores, cpu_source="operator override")
    print(json.dumps(p18_tuning_cli.append(select_mpc_profile(hw), hw, args), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
