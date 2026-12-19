"""【模块职责】把授权 CIE 色配表积分成连续、可重建的 Planck u,v 多项式参数。
【上游入口与下游输出】CIE 官方 CSV 的确定版本；生成独立 CC BY-SA 数据模块与独立留点误差。
【线程模型与不变量】离线、无下载、无游戏资源；仅使用温度域参数，未经游戏测试样例拟合。
【安全修改指南】勿提高允许误差来通过。除 c2 与物理积分外，系数由官方数据重算。
"""
from hashlib import sha256
from pathlib import Path
import csv
import json
import math
import sys

import numpy as np


SOURCE = "https://doi.org/10.25039/CIE.DS.xvudnb9b"
CIE_SHA = "fa663e3535a7e0763a745993a1f0a192eb0275ac46ad2d1befd7626841e713c1"
C2_NM_K = 14_387_768.77
RECIPROCAL_MIN, RECIPROCAL_MAX = 1000 / 100000, 1000 / 1667
TARGET = 5e-10


def checked_samples(raw):
    assert sha256(raw).hexdigest() == CIE_SHA
    table = np.array([tuple(map(float, row)) for row in csv.reader(raw.decode("ascii").splitlines())])
    assert table.shape == (471, 4)
    assert np.array_equal(table[:, 0], np.arange(360, 831))
    assert np.isfinite(table).all() and np.all(table[:, 1:] >= 0)
    observer = table[:, 1:].copy()
    observer[[0, -1]] *= .5
    return table[:, 0], observer


def normalize(reciprocal):
    return (2 * reciprocal - RECIPROCAL_MAX - RECIPROCAL_MIN) / (RECIPROCAL_MAX - RECIPROCAL_MIN)


def reciprocal_from_basis(basis):
    return (basis * (RECIPROCAL_MAX - RECIPROCAL_MIN) + RECIPROCAL_MAX + RECIPROCAL_MIN) / 2


def integrate(reciprocal, wave, observer):
    normalized_radiance = (550 / wave) ** 5
    primary = normalized_radiance / np.expm1((C2_NM_K / 1000) * reciprocal[:, None] / wave)
    xyz = primary @ observer
    denominator = xyz[:, 0] + 15 * xyz[:, 1] + 3 * xyz[:, 2]
    return np.stack((4 * xyz[:, 0] / denominator, 6 * xyz[:, 1] / denominator), axis=1)


def fit_angular(degree, wavelength, observer):
    count = degree + 1
    theta = np.pi * (np.arange(count) + .5) / count
    data = integrate(reciprocal_from_basis(np.cos(theta)), wavelength, observer)
    waves = np.cos(np.outer(np.arange(count), theta))
    coefficients = (2 / count) * waves @ data
    coefficients[0] *= .5
    return coefficients


def verify(coefficients, held, exact):
    z = normalize(held)
    approximate = np.polynomial.chebyshev.chebval(z, coefficients, tensor=True).T
    errors = np.max(np.abs(exact - approximate), axis=0)
    slope = np.polynomial.chebyshev.chebval(
        z, np.polynomial.chebyshev.chebder(coefficients[:, 0])
    )
    assert np.isfinite(errors).all()
    return approximate, errors, float(np.min(slope))


def serialise(coefficients):
    def rows(channel):
        values = [format(x, ".17g") for x in coefficients[:, channel]]
        return "\n".join("    " + ", ".join(values[i:i + 3]) + "," for i in range(0, len(values), 3))

    return (
        "// 数据模块：对 2019 CIE 1931 2° 色配数据的数学转换，原 CSV 未收录。\n"
        f"// Source: International Commission on Illumination (CIE), {SOURCE}\n"
        "// Derived Planckian coefficients: CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/\n"
        "// Reproduce from the checksum-verified official CSV with tools/zenith_planck_uv_fit.py.\n"
        "export const PLANCKIAN_CURVE = Object.freeze({\n"
        f"  inverseKelvinMin: {RECIPROCAL_MIN:.17g},\n"
        f"  inverseKelvinMax: {RECIPROCAL_MAX:.17g},\n"
        f"  u: Object.freeze([\n{rows(0)}\n  ]),\n"
        f"  v: Object.freeze([\n{rows(1)}\n  ]),\n"
        f"  cieSha256: '{CIE_SHA}',\n"
        "});\n"
    )


def main():
    source, output, report = map(Path, sys.argv[1:4])
    wavelength, observer = checked_samples(source.read_bytes())
    linear_step = (RECIPROCAL_MAX - RECIPROCAL_MIN) / 4097
    linear = RECIPROCAL_MIN + (np.arange(4097) + .5) * linear_step
    geometric_step = math.log(RECIPROCAL_MAX / RECIPROCAL_MIN) / 4097
    geometric = RECIPROCAL_MIN * np.exp((np.arange(4097) + .5) * geometric_step)
    held = np.concatenate((linear, geometric, [RECIPROCAL_MIN, RECIPROCAL_MAX]))
    expected = integrate(held, wavelength, observer)
    chosen = None
    attempts = []
    for degree in (8, 12, 16, 20, 24):
        values = fit_angular(degree, wavelength, observer)
        prediction, error, min_slope = verify(values, held, expected)
        attempts.append({"degree": degree, "max_u": float(error[0]), "max_v": float(error[1]),
                         "min_u_derivative_on_holdout": min_slope})
        if float(error.max()) < TARGET and min_slope > 0:
            chosen = values
            break
    assert chosen is not None, "no compact fit met the predetermined physical precision"
    raw = serialise(chosen).encode()
    result = {"source": SOURCE, "cie_sha256": CIE_SHA, "degree": len(chosen) - 1,
              "released_dataset_license": "CC BY-SA 4.0", "domain_kelvin": [1667, 100000],
              "held_out_temperature_count": len(held), "absolute_uv_error_threshold": TARGET,
              "module_sha256": sha256(raw).hexdigest(), "attempts": attempts,
              "scope": "Planckian locus only; no per-minute game or scene vectors used in fitting"}
    with output.open("xb") as module:
        module.write(raw)
    with report.open("x", encoding="utf-8") as file:
        json.dump(result, file, allow_nan=False, sort_keys=True, indent=2)
        file.write("\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
