"""【模块职责】用十六组明确标为合成的数据验证分流，再真实运行本机工坊预算。
【上游入口与下游输出】读生产 16 XML 和实际宿主探测；执行一次真实数组保留与淘汰，给独立 JSON。
【线程模型与不变量】不模拟实体机读数；合成目标帧率不是手机帧率，数组字节不是进程 RSS。
【安全修改指南】不能把本机合成样例称作任何具体手机、PC GPU 或热传感器的验收。
"""

import argparse
import json
from pathlib import Path
import platform
import sys
import tempfile
import threading
from types import SimpleNamespace
import urllib.request

import numpy as np
from common import p18_device_facts as device
from common import p18_device_policy as policy
from zenith_mpc_hardware_tuner import probe_hardware

STUDIO = Path(__file__).resolve().parents[1] / "model_viewer_upgrade"
sys.path.insert(0, str(STUDIO))
import p9_workshop
import p18_workshop_tuning as workshop
from zenith_motion_view import ARRAY_FIELDS

SYNTHETIC = {
    "T01": {"os": "Windows", "vram_mib": 512, "ram_mib": 4096, "apis": ["d3d9"]},
    "T02": {"os": "Windows", "gpu": "Intel UHD Graphics 620", "ram_mib": 8192, "apis": ["d3d9"]},
    "T03": {"os": "Windows", "gpu": "Intel Iris Xe", "power": "battery", "apis": ["d3d9"]},
    "T04": {"os": "Windows", "gpu": "Intel Iris Xe", "power": "ac", "apis": ["d3d9"], "refresh_hz": 90},
    "T05": {"os": "Windows", "gpu": "AMD Radeon 780M", "apis": ["vulkan1.2"], "refresh_hz": 120},
    "T06": {"os": "Linux", "device": "Steam Deck OLED", "apis": ["vulkan1.2"], "refresh_hz": 90},
    "T07": {"os": "Android", "soc": "Kirin 980", "apis": ["gles3.2"]},
    "T08": {"os": "HarmonyOS", "gpu": "Maleoon 910", "apis": ["gles3.2", "vulkan1.2"]},
    "T09": {"os": "Android", "soc": "Tensor G4", "apis": ["vulkan1.2"]},
    "T10": {"os": "Android", "soc": "Tensor G5", "gpu": "PowerVR", "apis": ["vulkan1.3"]},
    "T11": {"os": "Android", "soc": "Snapdragon 778G", "apis": ["gles3.2"]},
    "T12": {"os": "iOS", "soc": "Apple A11 Bionic", "ram_mib": 3072, "apis": ["metal"]},
    "T13": {"os": "iPadOS", "apple_family": 7, "ram_mib": 8192, "apis": ["metal3"], "refresh_hz": 120},
    "T14": {"os": "Android", "soc": "Dimensity 9300", "apis": ["vulkan1.3"], "refresh_hz": 120},
    "T15": {"os": "macOS", "soc": "Apple M5", "ram_mib": 8192, "apis": ["metal3"]},
    "T16": {
        "os": "Windows",
        "gpu": "NVIDIA RTX 5060 Ti",
        "ram_mib": 32768,
        "apis": ["vulkan1.3"],
        "refresh_hz": 240,
    },
}


def cases():
    results = {}
    for ident, fields in SYNTHETIC.items():
        item = {"refresh_hz": 60} | fields
        result = policy.resolve(device.parse(item), origin="synthetic capability fixture")
        if result["id"] != ident or not result["backend_confirmed"]:
            raise ValueError("fixture did not select intended explicit profile: " + ident)
        results[ident] = {"api": result["backend"], "target_fps_not_measured": result["render_cap_hz"]}
    if results["T16"]["target_fps_not_measured"] != 238:
        raise ValueError("240 Hz target did not reserve two frames per second")
    old = policy.resolve(device.parse(SYNTHETIC["T12"] | {"apis": ["metal3"]}))
    if old["backend"] is not None or old["process_target_bytes"] != 1_050_000_000:
        raise ValueError("A11 must not assume Metal 3 or exceed target budget")
    unknown = policy.resolve(device.parse({"os": "Android", "soc": "Snapdragon 788"}))
    if unknown["id"] is not None:
        raise ValueError("unsupported SKU alias was silently invented")
    return results


def retained(cache, size):
    raw = np.zeros(size, dtype=np.uint8)
    surface = SimpleNamespace(**{key: raw for key in ARRAY_FIELDS})
    motion = SimpleNamespace(source=surface, skin=raw, report={})
    return cache.retain(motion, surface, {})


def run_studio(out):
    host = device.parse(SYNTHETIC["T12"] | {"refresh_hz": 60, "thermal": "critical"})
    target = policy.resolve(host, origin="synthetic critical thermal signal")
    path = out / "budget.json"
    approved = policy.emit(path, target)
    args = p9_workshop.argument_parser().parse_args(
        ["--p18-plan", str(path), "--p18-plan-sha256", approved, "--motion-cache-kib", "8192"]
    )
    budget = workshop.configure(args)
    with p9_workshop.server(motion_kib=args.motion_cache_kib) as app:
        app.p18_budget = budget
        cache = app.zenith_motion_cache
        first = retained(cache, 180_000)
        second = retained(cache, 180_000)
        if first in cache.sessions or second not in cache.sessions or cache.bytes != 180_000:
            raise ValueError("actual retained array eviction did not honor the selected cache envelope")
        thread = threading.Thread(target=app.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            url = "http://127.0.0.1:" + str(app.server_port) + "/zenith/runtime-budget"
            with urllib.request.urlopen(url, timeout=2) as response:
                receipt = json.load(response)
        finally:
            app.shutdown()
            thread.join(2)
    if receipt["cache_limit_bytes"] != 262144 or receipt["cache_retained_bytes"] != 180000:
        raise ValueError("HTTP receipt did not report the actual KiB cap and retained bytes")
    return {
        "applied": receipt,
        "synthetic_thermal_frame_target": target["render_cap_hz"],
        "previous_array_evicted": True,
        "real_device_thermal_data": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = {"synthetic": cases(), "physical_devices_benchmarked": 0}
    host = probe_hardware()
    data["actual_host"] = {
        "probe": host,
        "phase18": policy.resolve(device.from_host(host), origin="actual " + platform.system() + " probe"),
    }
    with tempfile.TemporaryDirectory() as folder:
        data["actual_local_workshop"] = run_studio(Path(folder))
    with args.output.open("x", encoding="utf8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {k: data[k] for k in ("physical_devices_benchmarked", "actual_local_workshop")},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
