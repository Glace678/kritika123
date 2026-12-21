"""【模块职责】解析可追溯的主机能力与操作员描述，仅用于选择建议档位。
【上游入口与下游输出】使用系统/显卡/SoC/供电/明确报告的图形 API；输出档位 ID 或未识别原因。
【线程模型与不变量】缺指标就是未知；不把芯片名等同于驱动能力，不凭浏览器 UA 猜 GPU。
【安全修改指南】未核实的 Snapdragon 788 不自动改写为 778G；手动 T11 只能表示目标策略。
"""

import json
from pathlib import Path
import re

API = {"metal", "metal3", "vulkan1.2", "vulkan1.3", "d3d9", "gles3.0", "gles3.2"}
TEXT = ("os", "gpu", "soc", "device", "form", "power", "thermal")
NUMBERS = {
    "ram_mib": 4_194_304,
    "free_mib": 4_194_304,
    "vram_mib": 1_048_576,
    "refresh_hz": 1000,
    "apple_family": 64,
}


def normalized(value):
    return re.sub("[^a-z0-9]", "", value.casefold())


def parse(data):
    if not isinstance(data, dict):
        raise ValueError("hardware facts must be a JSON object")
    out = {}
    for key in TEXT:
        field = data.get(key, "")
        if not isinstance(field, str) or len(field) > 180:
            raise ValueError("invalid hardware fact: " + key)
        out[key] = field.strip().casefold()
    for key, upper in NUMBERS.items():
        value = data.get(key, 0)
        if type(value) is not int or not 0 <= value <= upper:
            raise ValueError("invalid numeric hardware fact: " + key)
        out[key] = value
    apis = data.get("apis", [])
    if not isinstance(apis, list) or not all(isinstance(v, str) for v in apis):
        raise ValueError("apis must list explicitly reported graphics interfaces")
    out["apis"] = sorted(set(v.casefold() for v in apis) & API)
    return out


def from_host(hw):
    return parse(
        {
            "os": hw.get("os", ""),
            "gpu": hw.get("gpu_name", ""),
            "ram_mib": hw.get("ram_mb", 0),
            "vram_mib": hw.get("vram_mb", 0),
        }
    )


def from_file(path: Path):
    if path.stat().st_size > 32_768:
        raise ValueError("hardware facts file exceeds 32 KiB")
    return parse(json.loads(path.read_text(encoding="utf8")))


def apple(facts):
    chip = normalized(facts["soc"])
    family = facts["apple_family"]
    if 4 <= family <= 6 or re.fullmatch(r"(apple)?a1[123](bionic)?", chip):
        return "T12", "reported old Apple GPU family or exact SoC"
    if family >= 7 or re.fullmatch(r"(apple)?a1[4-9](bionic|pro)?", chip):
        return "T13", "reported newer Apple GPU family or exact SoC"
    if facts["os"] == "ipados" and re.fullmatch(r"(apple)?m[1-9](pro|max|ultra)?", chip):
        return "T13", "reported Apple silicon iPad"
    return None, "unrecognized Apple device; no automatic capability inference"


def android(facts):
    soc = normalized(facts["soc"])
    gpu = normalized(facts["gpu"])
    if "snapdragon788" in soc:
        return None, "unverified Snapdragon 788 label; not treated as 778G"
    if re.fullmatch("(hisilicon)?kirin(970|980|990)(5g)?", soc):
        return "T07", "older Kirin family"
    if "maleoon" in gpu or re.fullmatch("(hisilicon)?kirin(9000[a-z]*|9010[a-z]*|9020[a-z]*)", soc):
        return "T08", "reported newer Kirin or Maleoon, not a driver capability claim"
    if re.fullmatch("(google)?tensor(g[1-4])?", soc):
        return "T09", "reported Tensor generation 1–4"
    if re.fullmatch("(google)?tensorg5", soc):
        return "T10", "reported Tensor G5; no GPU inferred"
    if soc in {"sm7325", "sm7315", "sm7325ae"}:
        return "T11", "documented Qualcomm 778G-family part number"
    if re.fullmatch("(qualcomm)?snapdragon(660|730g|765g|778g)(5g)?", soc):
        return "T11", "listed Snapdragon model"
    if re.match(r"(qualcomm)?snapdragon8(s?gen|elite)", soc) or re.fullmatch(
        r"(mediatek)?dimensity9[0-9]{3}", soc
    ):
        return "T14", "reported flagship Android family"
    return None, "unrecognized Android device"


def desktop(facts):
    gpu = normalized(facts["gpu"])
    device = normalized(facts["device"])
    if any(name in device for name in ("steamdeck", "rogally", "legiongo")):
        return "T06", "reported handheld product"
    if facts["os"] in {"darwin", "macos"}:
        return "T15", "Mac host; backend still needs a capability"
    if facts["os"] == "windows" and 0 < facts["vram_mib"] <= 512 and 0 < facts["ram_mib"] <= 4096:
        return "T01", "positive low VRAM and RAM report"
    if "inteluhd" in gpu or "uhdgraphics" in gpu:
        return "T02", "reported Intel UHD"
    if "irisxe" in gpu or ("intelarc" in gpu and facts["form"] == "integrated-laptop"):
        if facts["power"] == "ac":
            return "T04", "integrated laptop on AC"
        return "T03", "battery or unknown power; conservative laptop profile"
    if any(key in gpu for key in ("680m", "780m", "890m")) and "radeon" in gpu:
        return "T05", "reported AMD integrated family"
    if re.search(r"rtx[0-9]{4}", gpu) or "gtx1060" in gpu:
        return "T16", "reported discrete desktop renderer"
    if facts["form"] == "desktop-discrete" and gpu not in {"", "unknown", "unavailable", "none"}:
        return "T16", "reported discrete desktop renderer"
    return None, "no recognized renderer; do not turn absent VRAM into a 512 MB GPU"


def choose(facts):
    if facts["os"] in {"ios", "ipados"}:
        return apple(facts)
    if facts["os"] in {"android", "harmonyos"}:
        return android(facts)
    return desktop(facts)
