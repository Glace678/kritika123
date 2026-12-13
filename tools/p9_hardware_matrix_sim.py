"""A transparent 60-adapter *scenario*, never a global market share or measured frame-rate claim.
Memory capacity is an assumed available graphics budget where a shared-memory GPU has no dedicated VRAM.
Conservative bandwidth/FP32/power bins include OEM, low-clock and shared-memory variants.
"""

import argparse, json, math
from pathlib import Path
import xml.etree.ElementTree as ET
from p9_gpu_bands import BANDS, POLICY

# adapter string / graphics MiB / GB/s / useful peak FP32 GFLOP/s bin / power W bin / preset
# W is used for a derating curve; for integrated parts it describes the package, not isolated GPU TDP.
MODELS = {
    "Nvidia": """GT 630,512,14,200,50,0
GT 710,1024,14,350,19,0
GT 730,1024,22,680,38,0
GTX 650,1024,80,813,64,1
GTX 650 Ti,1024,86,1400,110,1
GT 650M,1024,29,650,45,1
GTX 750 Ti,2048,86,1300,60,4
GT 1030,2048,48,1100,30,1
MX250,2048,48,1200,25,4
GTX 950,2048,105,1500,90,4
GTX 1050 Ti,4096,112,2100,75,4
GTX 1060,6144,192,3900,120,5
GTX 1650,4096,128,2900,75,5
RTX 2060,6144,336,6400,160,5
RTX 3060,12288,360,12000,170,6
RTX 4060,8192,272,15000,115,6
RTX 4070,12288,504,27000,200,7
RTX 5060,8192,448,19000,145,6
RTX 5060 Ti,16384,448,23000,180,7
RTX 5090,32768,1792,100000,575,7""",
    "AMD": """HD 6670,512,28,760,66,0
HD 7750,1024,72,820,55,1
HD 7770,1024,72,1250,80,1
R5 240,1024,26,380,30,0
R7 260X,1024,104,1880,115,1
RX 460,2048,112,2000,75,4
RX 550,2048,112,1150,50,4
RX 580,4096,256,6100,185,5
Vega 3,768,19,380,15,2
Vega 8,1024,30,1150,15,2
610M,768,32,450,15,2
680M,2048,68,3200,28,3
780M,2048,83,3800,28,3
890M,2048,96,5500,28,3
RX 5500 XT,4096,224,5000,130,5
RX 6600,8192,224,8900,132,5
RX 6700 XT,12288,384,13000,230,6
RX 7700 XT,12288,432,34000,245,6
RX 7900 XTX,24576,960,60000,355,7
RX 9070,16384,640,35000,220,7""",
    "Etc": """HD Graphics 4000,512,17,230,35,0
HD Graphics 4400,512,19,290,15,0
HD Graphics 4600,512,20,350,35,0
HD Graphics 5500,512,22,350,15,0
HD Graphics 510,512,24,170,15,0
HD Graphics 520,768,25,340,15,2
HD Graphics 530,768,34,400,35,2
HD Graphics 620,768,30,380,15,2
HD Graphics 630,768,34,420,35,2
UHD Graphics 600,512,17,100,6,0
UHD Graphics 620,768,30,390,15,2
UHD Graphics 770,1024,42,700,65,2
Iris Plus Graphics G7,1024,52,1000,25,2
Iris Xe Graphics 80EU,1536,58,1450,28,3
Iris Xe Graphics 96EU,1536,68,1800,28,3
Arc Graphics,2048,90,3300,28,3
Arc A380 Graphics,6144,186,4700,75,4
Arc A580 Graphics,8192,512,12500,185,5
Arc A770 Graphics,16384,560,17000,225,6
Arc B580 Graphics,12288,456,13000,190,6""",
}
SOURCES = [
    "https://www.nvidia.com/en-us/geforce/graphics-cards/geforce-gtx-750-ti/specifications/",
    "https://www.nvidia.com/en-us/geforce/graphics-cards/geforce-gtx-650ti/specifications/",
    "https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5060-family/",
    "https://www.nvidia.com/zh-tw/geforce/10-series/10-series-specs/",
    "https://www.nvidia.com/en-eu/geforce/graphics-cards/compare/",
    "https://www.amd.com/en/products/graphics/desktops/radeon/9000-series/amd-radeon-rx-9070.html",
    "https://www.amd.com/en/products/graphics/desktops/radeon/6000-series/amd-radeon-rx-6500-xt.html",
    "https://www.amd.com/en/products/specifications/graphics.html",
    "https://www.amd.com/en/products/graphics/desktops/radeon/7000-series/amd-radeon-rx-7800-xt.html",
    "https://www.amd.com/en/products/graphics/desktops/radeon/7000-series/amd-radeon-rx-7900xtx.html",
    "https://www.intel.com/content/www/us/en/products/sku/227959/intel-arc-a380-graphics/specifications.html",
    "https://www.intel.com/content/www/us/en/ark/products/series/227957/intel-arc-a-series-graphics.html",
    "https://www.intel.com/content/www/us/en/ark/products/series/227960/intel-arc-dedicated-graphics-family.html",
    "https://www.intel.com/content/www/us/en/products/sku/227954/intel-arc-a750-graphics/specifications.html",
    "https://www.intel.com/content/www/us/en/products/sku/241676/intel-arc-b570-graphics/specifications.html",
    "https://www.amd.com/en/products/graphics/desktops/radeon/6000-series/amd-radeon-rx-6600.html",
    "https://www.nvidia.com/en-us/geforce/graphics-cards/geforce-gtx-650/specifications/",
    "https://www.amd.com/en/support/downloads/drivers.html/graphics/radeon-rx/radeon-rx-6000-series/amd-radeon-rx-6600.html",
    "https://www.intel.com/content/www/us/en/products/sku/227961/intel-arc-a580-graphics/specifications.html",
    "https://www.intel.com/content/www/us/en/products/sku/241598/intel-arc-b580-graphics/specifications.html",
    "https://www.amd.com/zh-tw/products/graphics/desktops/radeon/6000-series/amd-radeon-rx-6600.html",
    "https://www.amd.com/zh-cn/products/graphics/desktops/radeon/6000-series/amd-radeon-rx-6600.html",
]
# pixels, shader ALU slots (assumed), overdraw, material bytes/fragment, non-LOD assets (MiB),
# submitted triangles, draws and CPU-side microseconds per draw. Includes a conservative fixed cost.
SCENE = [
    (1280, 720, 38, 1.45, 36, 220, 88000, 180, 31),
    (1280, 720, 50, 1.80, 42, 430, 160000, 305, 24),
    (1280, 720, 42, 1.65, 41, 310, 120000, 230, 28),
    (1600, 900, 54, 1.95, 46, 560, 280000, 340, 20),
    (1600, 900, 58, 2.05, 48, 660, 320000, 360, 20),
    (1920, 1080, 106, 2.38, 56, 1460, 600000, 425, 11),
    (1920, 1080, 128, 2.45, 60, 1980, 800000, 484, 9),
    (2560, 1440, 146, 2.64, 68, 2920, 1180000, 520, 5),
]


def simulate(row, vendor, table):
    name, cap, bw, fp, power, band = row.split(",")
    cap, bw, fp, power, band = int(cap), float(bw), float(fp), float(power), int(band)
    adapter = {"Nvidia": "geforce ", "AMD": "radeon ", "Etc": "intel "}[vendor] + name.lower()
    w, h, slots, overdraw, bpp, fixed, triangles, draws, cost = SCENE[band]
    profile = list(BANDS)[band]
    target, _, cache, _, _ = BANDS[profile]
    fragments = w * h * overdraw
    # accounting: effects & streamed geometry, profile caches, color/depth/auxiliary surfaces, geometry
    resident = math.ceil(fixed + sum(cache) + w * h * 28 / 2**20 + triangles * 64 / 2**20)
    capacity = min(cap * 0.90, 749 if band == 1 else math.inf)
    thermal = max(0.56, min(0.95, 0.45 + power / 135))
    cpu = draws * cost / 1000 + (0.7 if band >= 5 else 2.1)
    bandwidth = (fragments * bpp + triangles * 46) / (bw * 1e6 * 0.38 * thermal)
    alu = (fragments * slots * 2 + triangles * 105) / (fp * 1e6 * 0.19 * thermal)
    geometry = triangles / (max(40, fp**0.72 * 3.1) * 1e3 * 0.41 * thermal)
    bottleneck = max(cpu, bandwidth, alu, geometry)
    budget = int(1000 / bottleneck)
    goal = round(1000 / target, 4)
    static_limit = 64 if POLICY[band][-1] == "ps_2_0" else 255
    return dict(
        adapter=name,
        xmlKey=adapter,
        matched=adapter in table,
        profile=profile,
        assumed=dict(
            budgetMiB=cap,
            bandwidthGBs=bw,
            fp32GFLOPS=fp,
            powerW=power,
            shared=band in (2, 3) or (vendor == "Etc" and band == 0),
            drawCalls=draws,
            triangles=triangles,
            fragmentOverdraw=overdraw,
            dimensions=[w, h],
        ),
        residentMiB=resident,
        limitMiB=capacity,
        slots=slots,
        slotLimit=static_limit,
        target=target,
        estimatedCeilingFps=budget,
        estimatedSatisfiedFps=min(budget, target),
        stressCeilingFps=int(1000 / max(cpu, bandwidth * 1.5, alu * 1.5, geometry * 1.5)),
        frameBudgetMs=goal,
        modelCostsMs={
            k: round(v, 4)
            for k, v in zip(["cpu", "bandwidth", "alu", "geometry"], (cpu, bandwidth, alu, geometry))
        },
        inBudget=resident <= capacity and slots <= static_limit and budget >= target and adapter in table,
    )


def run(folder):
    counts = {}
    keys = {}
    for sub in ("fast_overlay", "fast_overlay_turbo"):
        data = (folder / sub / "PerformanceStateReferenceTable.xml").read_bytes()
        assert data.startswith(b"<allm")
        tab = ET.fromstring(data)[0]
        for branch in tab:
            sku = {i[0].get("value").casefold() for i in branch}
            assert len(sku) == len(branch)
            counts.setdefault(sub, {})[branch.tag] = len(sku)
            keys[branch.tag] = sku if branch.tag not in keys else keys[branch.tag] & sku
        assert sum(counts[sub].values()) >= 600
    results = {
        k: [simulate(row, k, keys[k]) for row in models.splitlines()] for k, models in MODELS.items()
    }

    def flatten_tiers():
        result = []
        for values in results.values():
            for i in values:
                result.append(i)
        return result

    nums = flatten_tiers()
    assert all(len(v) == 20 for v in results.values())
    for name, v in BANDS.items():
        doc = ET.parse(folder / "profiles/p9" / (name + ".xml")).getroot()
        assert int(doc.find("Option/ForegroundMaxFrameRate").get("value")) == v[0]
        assert int(doc.find("Option/BackgroundMaxFrameRate").get("value")) == v[1]
    return {
        "scope": "60 scenario bins; no measured FPS, no global market weighting, no driver/thermal certification",
        "assumptions": (
            "Vendor specification cross-checks below. Numerical bins and cost coefficients are "
            "model inputs, not SKU measurements. Shared-memory bandwidth is a system assumption. "
            "ALU slots need actual Windows FXC verification."
        ),
        "selectedOfficialReferences": SOURCES,
        "rows": counts,
        "profiles": len(BANDS),
        "binCount": len(nums),
        "matched": sum(d["matched"] for d in nums),
        "inBudget": sum(d["inBudget"] for d in nums),
        "stressInBudget": sum(d["stressCeilingFps"] >= d["target"] and d["inBudget"] for d in nums),
        "samplePassPercent": round(100 * sum(d["inBudget"] for d in nums) / len(nums), 2),
        "details": results,
    }


def plot_vendor(ax, vendor, models, bg, txt, palette, np):
    ax.set_facecolor(bg)
    a = np.array(
        [
            [
                d["limitMiB"] / d["residentMiB"],
                d["slotLimit"] / d["slots"],
                d["estimatedCeilingFps"] / d["target"],
                d["stressCeilingFps"] / d["target"],
            ]
            for d in models
        ]
    )
    ax.imshow(a, cmap=palette, vmin=0.5, vmax=1.6, aspect="auto")
    ax.set(xlim=(-0.5, 3.5), ylim=(19.5, -0.5))
    ax.set_xticks(range(4), ["VRAM MiB", "ALU slots", "FPS / goal", "Stress FPS"])
    ax.set_yticks(range(20), [r["adapter"] for r in models])
    ax.tick_params(colors=txt, length=0, labelsize=10, pad=8)
    ax.xaxis.tick_top()
    for sp in ax.spines.values():
        sp.set_visible(False)
    for j, r in enumerate(models):
        values = [
            str(r["residentMiB"]),
            str(r["slots"]),
            str(r["estimatedCeilingFps"]) + "/" + str(r["target"]),
            str(r["stressCeilingFps"]),
        ]
        for i, z in enumerate(values):
            ax.text(i, j, z, ha="center", va="center", color=txt, fontsize=10)
    ax.set_title(
        {"Nvidia": "NVIDIA", "AMD": "AMD", "Etc": "INTEL"}[vendor],
        color="#9fecbc",
        pad=34,
        loc="left",
        fontweight="bold",
        fontsize=15,
    )
    for y in np.arange(0.5, 20, 1):
        ax.axhline(y, color=bg, lw=1)


def plot(report, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.colors import LinearSegmentedColormap

    bg = "#0d161c"
    txt = "#e9f5f6"
    muted = "#aac0c8"
    fig, axes = plt.subplots(1, 3, figsize=(19.2, 10.8), dpi=100, facecolor=bg)
    fig.subplots_adjust(left=0.104, right=0.973, top=0.78, bottom=0.116, wspace=0.61)
    palette = LinearSegmentedColormap.from_list(
        "budgets", ["#853f30", "#bd6e31", "#214452", "#116453", "#1e7d6a"]
    )
    for ax, (vendor, models) in zip(axes, report["details"].items()):
        plot_vendor(ax, vendor, models, bg, txt, palette, np)
    fig.text(0.029, 0.932, "KRITIKA   /   GRAPHICS BUDGETS", fontsize=23, weight="bold", color=txt)
    fig.text(
        0.029,
        0.887,
        "60 representative configurations    /    modeled ceilings, not measured frame rates or market coverage",
        fontsize=13,
        color=muted,
    )
    fig.text(
        0.974,
        0.922,
        f"{report['inBudget']} / 60   within model",
        fontsize=18,
        color="#9fecbc",
        ha="right",
    )
    fig.text(
        0.029,
        0.043,
        (
            "Color: headroom relative to target.   Amber = shortfall.   Stress = 1.5× GPU work.   "
            "Shared memory is a budget, not dedicated VRAM."
        ),
        color=muted,
        fontsize=12,
    )
    fig.savefig(path, dpi=100, facecolor=bg)
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=Path(__file__).resolve().parents[1] / "kritika_test")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--chart", type=Path)
    a = ap.parse_args()
    r = run(a.client)
    a.output.write_text(json.dumps(r, indent=2) + "\n")
    if a.chart:
        plot(r, a.chart)
    print(
        {
            k: r[k]
            for k in ["rows", "profiles", "matched", "inBudget", "stressInBudget", "samplePassPercent"]
        }
    )

    def adapters_over_budget():
        result = []
        for slots in r["details"].values():
            for x in slots:
                if not x["inBudget"]:
                    result.append(x["adapter"])
        return result

    print(
        "exceptions:",
        adapters_over_budget(),
    )
