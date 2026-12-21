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

PROFILES_DIR = Path(__file__).resolve().parents[1] / "kritika_test" / "profiles" / "p9"


def probe_hardware() -> dict:
    cpu_cores = os.cpu_count() or 4
    ram_mb = 8192
    gpu_name = "Generic GPU"
    vram_mb = 2048
    if platform.system() == "Windows":
        ps = (
            "$g=Get-CimInstance Win32_VideoController | Sort-Object AdapterRAM -Descending | Select-Object -First 1;"
            "$m=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory;"
            "Write-Output ($g.Name + '|' + [math]::Round($g.AdapterRAM/1MB) + '|' + [math]::Round($m/1MB))"
        )
        try:
            res = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=8, check=False)
            parts = res.stdout.strip().splitlines()[-1].split("|")
            if len(parts) == 3:
                gpu_name = parts[0].strip() or gpu_name
                vram_mb = max(512, int(parts[1]))
                ram_mb = max(2048, int(parts[2]))
        except Exception:
            pass
    return {"os": platform.system(), "arch": platform.machine(), "cpu_cores": cpu_cores,
            "ram_mb": ram_mb, "gpu_name": gpu_name, "vram_mb": vram_mb}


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
    args = parser.parse_args()
    hw = probe_hardware()
    if args.vram_mb > 0:
        hw["vram_mb"] = args.vram_mb
    if args.cores > 0:
        hw["cpu_cores"] = args.cores
    print(json.dumps(select_mpc_profile(hw), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
