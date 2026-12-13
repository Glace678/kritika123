"""P9 R2 profiles shared by the catalog compiler and the deterministic load estimator.
These scores are policy choices, not claims to be driver performance measurements.
"""

BANDS = {
    "potato-512mb-720p-30fps": (30, 10, (16, 32, 16, 16), 64, 0),
    "legacy-1gb-gtx650-hd7750-60fps": (60, 15, (16, 48, 16, 16), 96, 0),
    "ultrabook-igpu-cool-45fps": (45, 10, (16, 32, 16, 16), 64, 0),
    "ultrabook-igpu-60fps": (60, 15, (24, 48, 16, 16), 128, 1),
    "legacy-2gb-gtx750ti-rx550-60fps": (60, 15, (24, 64, 16, 24), 128, 1),
    "desktop-mid-120fps": (120, 30, (48, 80, 24, 24), 256, 2),
    "desktop-high-144hz": (144, 30, (60, 96, 24, 32), 512, 2),
    "desktop-ultra-240hz": (240, 30, (72, 112, 32, 40), 1024, 3),
}
# Runtime asset budgets: QEM face share, candidates, top mip count, particle limit, D3D profile.
POLICY = [
    (0.12, 2000, 2, 0.20, "ps_2_0"),
    (0.25, 569, 1, 0.35, "ps_2_0"),
    (0.25, 569, 1, 0.30, "ps_2_0"),
    (0.50, 569, 1, 0.45, "ps_2_0"),
    (0.50, 569, 1, 0.55, "ps_2_0"),
    (1.0, 0, 0, 0.8, "ps_3_0"),
    (1.0, 0, 0, 1.0, "ps_3_0"),
    (1.0, 0, 0, 1.0, "ps_3_0"),
]


def models():
    # Exact SKU families, not a numerical cartesian product. Preserve all earlier scores on collision.
    return {
        "Nvidia": {
            1000: "gt 630|gt 640|gt 710|gt 730|gt 740",
            2100: (
                "gtx 650|gtx 650 ti|gtx 650 ti boost|gt 650m|gtx 660|gtx 670|gtx 680|"
                "gtx 750|gtx 850m|gtx 860m|gt 1030|mx150"
            ),
            3200: (
                "gtx 750 ti|gtx 760|gtx 950|gtx 960|gtx 970|gtx 980|mx250|mx350|"
                "mx450|mx550|gtx 1050|gtx 1050 ti"
            ),
            4700: (
                "gtx 1060|gtx 1070|gtx 1070 ti|gtx 1080|gtx 1080 ti|gtx 1650|gtx 1650 super|gtx "
                "1660|gtx 1660 ti|gtx 1660 super|rtx 2060|rtx 2060 super|rtx 3050"
            ),
            5501: (
                "rtx 2070|rtx 2070 super|rtx 2080|rtx 2080 super|rtx 2080 ti|rtx 3060|rtx 3060 ti|"
                "rtx 3070|rtx 3070 ti|rtx 3080|rtx 3080 ti|rtx 3090|rtx 3090 ti|rtx 4050 laptop gpu|"
                "rtx 4060|rtx 4060 ti|rtx 4070|rtx 4070 super|rtx 4070 ti|rtx 4070 ti super|rtx "
                "4080|rtx 4080 super|rtx 4090|rtx 5050|rtx 5060|rtx 5060 ti|rtx 5070|rtx 5070 ti|"
                "rtx 5080|rtx 5090"
            ),
        },
        "AMD": {
            1050: "hd 6670|hd 6770|hd 6850|r5 240|r7 240|vega 3|610m",
            2100: (
                "hd 7750|hd 7770|hd 7850|hd 7950|r7 260x|r9 270x|r9 280x|r9 290|r7 "
                "370|r9 380|r9 390|vega 6|vega 7|vega 8"
            ),
            3200: "rx 460|rx 470|rx 480|rx 550|rx 560|rx 570|vega 10|vega 11|660m|680m|760m|780m|880m|890m",
            4700: (
                "rx 580|rx 590|rx 5500|rx 5500 xt|rx 5600 xt|rx 5700|rx 5700 xt|rx 6400|rx 6500 xt|"
                "rx 6600|rx 6600 xt|rx 6650 xt|rx 7600|rx 7600 xt"
            ),
            5501: (
                "rx 6700|rx 6700 xt|rx 6750 xt|rx 6800|rx 6800 xt|rx 6900 xt|rx 6950 xt|rx 7700 xt|"
                "rx 7800 xt|rx 7900 gre|rx 7900 xt|rx 7900 xtx|rx 9060 xt|rx 9070|rx 9070 xt"
            ),
        },
        "Etc": {
            1050: (
                "hd graphics 4000|hd graphics 4400|hd graphics 4600|hd graphics 500|hd graphics 510|"
                "hd graphics 515|hd graphics 520|hd graphics 530|hd graphics 5500|hd graphics 610|"
                "hd graphics 615|hd graphics 620|hd graphics 630|uhd graphics 600"
            ),
            1750: (
                "uhd graphics 605|uhd graphics 610|uhd graphics 615|uhd graphics 617|uhd graphics "
                "620|uhd graphics 630|uhd graphics 710|uhd graphics 730|uhd graphics 750|uhd "
                "graphics 770|uhd graphics g1|iris plus graphics g4|iris plus graphics g7|iris pro "
                "graphics 5200|iris pro graphics 580"
            ),
            3000: (
                "iris xe graphics|iris xe graphics 80eu|iris xe graphics 96eu|arc graphics|arc 130v "
                "gpu|arc 140v gpu|arc 130t gpu|arc 140t gpu"
            ),
            3700: "arc a310 graphics|arc a380 graphics",
            5100: "arc a580 graphics|arc a750 graphics|arc a770 graphics|arc b570 graphics|arc b580 graphics",
        },
    }


def adapter_aliases(vendor, model):
    if vendor == "Nvidia":
        names = ["geforce " + model, "nvidia geforce " + model]
    elif vendor == "AMD":
        names = [prefix + model for prefix in ("amd radeon ", "amd radeon(tm) ", "radeon ")]
        if "vega " in model:
            names += [
                "amd radeon(tm) " + model + " graphics",
                "radeon " + model + " graphics",
            ]
    else:
        names = [prefix + model for prefix in ("intel ", "intel(r) ")]
        if model.startswith("arc "):
            names += ["intel(r) " + model.replace("arc ", "arc(tm) ")]
    return names


def rules():
    result = {"Nvidia": {}, "AMD": {}, "Etc": {}}
    for vendor, families in models().items():
        for score, series in families.items():
            for model in series.split("|"):
                names = adapter_aliases(vendor, model)
                for name in names:
                    result[vendor][name] = score
    return result
