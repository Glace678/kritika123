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


def linux_limits():
    ram, quota = 0, None
    for row in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if row.startswith("MemTotal:"):
            ram = int(row.split()[1]) // 1024
            break
    memory = Path("/sys/fs/cgroup/memory.max")
    if memory.is_file():
        cap = memory.read_text(encoding="ascii").strip()
        if cap.isdecimal():
            ram = min(ram, int(cap) // 1048576)
    cpu = Path("/sys/fs/cgroup/cpu.max")
    if cpu.is_file():
        share, period = cpu.read_text(encoding="ascii").split()
        if share.isdecimal() and int(period) > 0:
            quota = max(1, (int(share) + int(period) - 1) // int(period))
    return ram, quota


def windows_probe(hw):
    ps = (
        "$g=Get-CimInstance Win32_VideoController | Sort-Object AdapterRAM -Descending | Select-Object -First 1;"
        "$m=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory;"
        "Write-Output ($g.Name + '|' + [math]::Round($g.AdapterRAM/1MB) + '|' + [math]::Round($m/1MB))"
    )
    result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                            text=True, timeout=8, check=True)
    parts = result.stdout.strip().splitlines()
    if not parts:
        raise ValueError("no WMI data")
    name, vram, memory = parts[-1].split("|")
    hw.update(gpu_name=name.strip() or "unavailable", vram_mb=max(0, int(vram)), ram_mb=max(0, int(memory)),
              vram_source="Win32_VideoController.AdapterRAM; may underreport large GPUs",
              memory_source="Win32_ComputerSystem")


def probe_hardware() -> dict:
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    hw = {"os": platform.system(), "arch": platform.machine(), "cpu_cores": cores, "ram_mb": 0,
          "gpu_name": "unavailable", "vram_mb": 0, "vram_source": "not measured",
          "memory_source": "not measured", "probe_notice": ""}
    try:
        if hw["os"] == "Windows":
            windows_probe(hw)
        elif hw["os"] == "Linux":
            ram, quota = linux_limits()
            hw.update(ram_mb=ram, cpu_cores=min(cores, quota or cores), memory_source="procfs/cgroup limit")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        hw["probe_notice"] = "hardware facts unavailable: " + type(error).__name__
    return hw


def select_mpc_profile(hw: dict) -> dict:
    vram = hw["vram_mb"]
    cores = hw["cpu_cores"]
    gpu_low = hw["gpu_name"].lower()
    is_igpu = any(k in gpu_low for k in ("uhd", "iris", "vega", "radeon(tm) graphics", "intel"))
    if vram < 1024:
        profile, target_fps, vram_budget_mb = "potato-512mb-720p-30fps.xml", 30, 384
    elif vram < 2048:
        profile, target_fps, vram_budget_mb = "legacy-1gb-gtx650-hd7750-60fps.xml", 60, 768
    elif is_igpu and vram < 4096:
        profile, target_fps, vram_budget_mb = "ultrabook-igpu-60fps.xml", 60, 1536
    elif vram < 4096:
        profile, target_fps, vram_budget_mb = "legacy-2gb-gtx750ti-rx550-60fps.xml", 60, 1792
    elif vram < 8192 and cores < 12:
        profile, target_fps, vram_budget_mb = "desktop-mid-120fps.xml", 120, 3584
    elif cores >= 12 and vram >= 4096:
        profile, target_fps, vram_budget_mb = "desktop-high-144hz.xml", 144, min(6144, int(vram * 0.8))
    else:
        profile, target_fps, vram_budget_mb = "desktop-gpu-balanced-144hz.xml", 144, int(vram * 0.75)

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
