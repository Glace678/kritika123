"""【模块职责】从自有模板生成硬件档位、PhysX 步进与显卡别名。
【上游入口与下游输出】读取配置目录及两份 GPU 登记表，输出独立测试目录中的档位和矩阵。
【线程模型与不变量】所有输入先验证，再逐文件原子替换；显卡策略分并非设备实测。
【安全修改指南】保留原有别名与档位字节；坏掉的第二份输入不能改动现有输出。
"""

import argparse
import codecs
import json
import os
from tempfile import NamedTemporaryFile
from pathlib import Path
import xml.etree.ElementTree as ET
from p9_bundle import js
from p9_gpu_bands import BANDS, POLICY, rules

PROFILES = {
    "ultrabook-intel-cool-45fps": (45, 10, (16, 16, 16, 16), 24, 0),
    "ultrabook-intel-60fps": (60, 15, (24, 40, 16, 16), 40, 1),
    "desktop-gpu-balanced-144hz": (144, 20, (60, 80, 24, 24), 72, 2),
    "desktop-gpu-max-144hz": (144, 20, (72, 112, 32, 40), 100, 3),
}
PROFILES.update(BANDS)
PHYSX = {30: 8, 45: 8, 60: 10, 120: 10, 144: 12, 240: 16}
CACHE = [
    "AnimationFormatCacheMemory",
    "SharedTextureCacheMemory",
    "SharedEffectTextureCacheMemory",
    "SharedMapObjectTextureCacheMemory",
]


def amd_aliases():
    amd = {}
    models = ("610m", "660m", "680m", "740m", "760m", "780m", "820m", "840m", "860m", "880m", "890m")
    high = {"680m", "780m", "880m", "890m"}
    for model in models:
        score = 2600
        if model == "610m":
            score = 1600
        elif model in high:
            score = 3600
        for prefix in ("amd radeon ", "radeon ", "amd radeon(tm) "):
            amd[prefix + model] = score
    return amd


def add_generic_intel_aliases(intel):
    for name in (
        "uhd graphics",
        "iris plus graphics",
        "uhd graphics g1",
        "iris plus graphics g4",
        "iris plus graphics g7",
        "iris xe graphics",
        "iris xe graphics 80eu",
        "iris xe graphics 96eu",
        "iris xe graphics g7 80eus",
        "iris xe graphics g7 96eus",
        "iris(r) xe graphics",
        "graphics",
        "arc graphics",
        "arc(tm) graphics",
        "arc 7-core graphics",
        "arc 8-core graphics",
        "arc(tm) 130v gpu",
        "arc(tm) 140v gpu",
        "arc(tm) 130t gpu",
        "arc(tm) 140t gpu",
    ):
        score = 1500
        if name.startswith("arc"):
            score = 4250
        elif name.startswith("iris"):
            score = 2650
        for prefix in ("intel ", "intel(r) "):
            intel[prefix + name] = score


def aliases():
    intel = {}
    # Canonical product spellings plus the matching adapter strings with and without trademarks.
    for group, numbers, band in [
        ("hd graphics", "400 405 500 505 510 515 520 530 610 615 620 630", 1400),
        ("uhd graphics", "600 605 610 615 617 620 630 710 730 750 770", 1750),
        ("iris graphics", "540 550", 1750),
        ("iris plus graphics", "640 645 650 655", 2150),
        ("iris pro graphics", "580", 2200),
        ("arc", "130t 140t 130v 140v", 4650),
    ]:
        for n in numbers.split():
            tail = group + " " + n + (" graphics" if group == "arc" else "")
            for prefix in ("intel ", "intel(r) ", ""):
                intel[prefix + tail] = band
    add_generic_intel_aliases(intel)
    for soc in ("n95", "n97", "n100", "n200"):
        # CPU/product aliases; the generic driver name is also listed independently.
        intel["intel uhd graphics (" + soc + ")"] = 1500
    amd = amd_aliases()
    mapping = {"Etc": intel, "AMD": amd, "Nvidia": {}}
    for vendor, entries in rules().items():
        for model, score in entries.items():
            mapping[vendor].setdefault(model, score)
    return mapping


def update_gpu(raw):
    utf16 = raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    encoding = "utf-16" if utf16 else "utf-8-sig"
    s = raw.decode(encoding)
    table = ET.fromstring(raw)[0]
    stats = {}
    for tag, models in aliases().items():
        branch = table.find(tag)
        if branch is None:
            raise ValueError("missing vendor " + tag)
        known = {row.find("key").get("value").casefold() for row in branch}
        new = {n: v for n, v in models.items() if n.casefold() not in known}
        items = "".join(
            f'<item type="pair"><key value="{n}"/><value value="{v}"/></item>'
            for n, v in sorted(new.items())
        )
        close = "</" + tag + ">"
        if not len(branch) and close not in s:
            import re

            s = re.sub(r"(<" + tag + r"\b[^>]*)\/>", lambda m: m[1] + ">" + close, s, count=1)
        if s.count(close) != 1:
            raise ValueError("ambiguous vendor")
        s = s.replace(close, items + close)
        stats[tag] = len(new)
    data = s.lstrip("\ufeff").replace("\r\n", "\n").encode("utf-8")
    if not data.startswith(b"<allm"):
        raise ValueError("expected a BOM-free allm file")
    check = ET.fromstring(data)[0]
    for branch in table:
        for old, current in zip(branch, check.find(branch.tag)):
            if [e.attrib for e in old] != [e.attrib for e in current]:
                raise ValueError("changed a legacy row")
    return data, stats


def specify_eco(template, catalog, profile, values):
    fps, bg, budgets, warmup, quality = values
    root = ET.fromstring(template)
    root.set("name", profile)
    root.set("warmupMiB", str(warmup))
    for tag, mib in zip(CACHE, budgets):
        root.find("System/Cache/" + tag).set("value", str(mib * 1048576))
    physx = root.find("System/Physx")
    physx.find("timestepinverse").set("value", str(fps))
    physx.find("interation").set("value", str(PHYSX[fps]))
    valid = {item["key"] for item in catalog["registrations"] if item["section"].casefold() == "physx"}
    if set(n.tag for n in physx) - valid:
        raise ValueError("undocumented Physx key")
    options = dict(
        ForegroundMaxFrameRate=fps,
        BackgroundMaxFrameRate=bg,
        FXAAEnable=int(quality > 0),
        ShadowRendering=int(quality >= 2),
        BlurEffect=int(quality >= 3),
        ObjectQuantity=1 + int(quality >= 2),
        EffectPerformance=1 + int(quality >= 2),
        RenderingDistance=[610, 750, 920, 1000][quality],
        StarFilterQuality=max(0, quality - 1),
        BloomQuality=max(0, quality - 1),
    )
    for node in root.find("Option"):
        if not catalog["option_reader_evidence"][node.tag]["profile_writable"]:
            raise ValueError("unverified Option path: " + node.tag)
        if node.tag in options:
            node.set("value", str(options[node.tag]))
    return ET.tostring(root, encoding="utf8", xml_declaration=True) + b"\n"


def publish_file(path, data):
    # Stage beside the destination so replacement never exposes a partially written file.
    output = NamedTemporaryFile(dir=path.parent, prefix=".p9-profile-", delete=False)
    staged = Path(output.name)
    try:
        with output:
            output.write(data)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def build(client, catalog):
    profiles = client / "profiles" / "p9"
    pending = {}
    template = (client / "profiles/p6/handheld-60hz-eco.xml").read_bytes()
    stats = {}
    for profile, values in PROFILES.items():
        xml = specify_eco(template, catalog, profile, values)
        if profile in BANDS:
            xml = xml.replace(b"encoding='utf8'", b"encoding='utf-8'")
        pending[profiles / (profile + ".xml")] = xml
        stats[profile] = dict(
            cacheMiB=sum(values[2]),
            foreground=values[0],
            background=values[1],
            shaders="intel-eco" if values[4] < 2 else "gpu-max",
            renderTarget="1280x720 or 1366x768 if enumerated" if values[4] == 0 else "keep valid mode",
        )
    for name, (lod, count, mips, particles, sm) in zip(BANDS, POLICY):
        stats[name].update(
            faceBudget=lod,
            largeTextureCandidates=count,
            mipDrop=mips,
            particleFillBudget=particles,
            shaderModel=sm,
            warmupMiB=BANDS[name][3],
        )
    for hz, iterations in PHYSX.items():
        root = ET.Element("Physx")
        ET.SubElement(root, "timestepinverse", value=str(hz))
        ET.SubElement(root, "interation", value=str(iterations))
        pending[profiles / f"physx-{hz}.xml"] = ET.tostring(root, encoding="utf8") + b"\n"
    pending[profiles / "hardware-matrix.json"] = js(stats)
    for sub in ("fast_overlay_turbo", "fast_overlay"):
        f = client / sub / "PerformanceStateReferenceTable.xml"
        data, counts = update_gpu(f.read_bytes())
        if update_gpu(data)[0] != data:
            raise ValueError("GPU update not idempotent")
        pending[f] = data
        stats[sub] = counts
    profiles.mkdir(exist_ok=True)
    for path, data in pending.items():
        publish_file(path, data)
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("catalog", type=Path)
    ap.add_argument("--client", type=Path, default=Path(__file__).resolve().parents[1] / "kritika_test")
    args = ap.parse_args()
    print(json.dumps(build(args.client, json.loads(args.catalog.read_text("utf-8-sig"))), indent=2))
