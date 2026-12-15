"""【模块职责】实测赛璐璐五分量的模型化半球反射预算、Kulla–Conty 数值积分及胶片色相。
【上游入口与下游输出】显式预览材质、解析半球和高亮色输入；只返回数值与真实后端回执。
【线程模型与不变量】独立 CPU 反照率表，GLES32F全读回；不以浏览器近似曲线称正式 AgX。
【安全修改指南（供人类与轻量 AI 阅读）】保留过曝失色和过预算反例、角色材质与实机的证据边界。
"""

import argparse
import json
import os
from pathlib import Path
import resource
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.optics.contracts import BASE, FAMILY_ES, VERTEX_ES, degrees
from zenith.optics.egl32 import Context
from zenith.optics.temporal_reference import rgba, to_space


def verify(condition, reason):
    if not condition:
        raise ValueError(reason)


def quadrature():
    nodes, coefficients = np.polynomial.legendre.leggauss(64)
    mu = (nodes + 1) * .5
    psi = (np.arange(128) + .5) * (2 * np.pi / 128)
    sino = np.sqrt(1 - mu[:, None]**2)
    light = np.stack((sino * np.cos(psi), sino * np.sin(psi), np.broadcast_to(mu[:, None], (64, 128))), axis=-1)
    alpha_weights = np.broadcast_to((coefficients * mu * np.pi / 128)[:, None], (64, 128))
    return mu, coefficients, psi, light, alpha_weights


def ideal_single(alpha, views, light):
    light = light.reshape(-1, 3)
    nv = np.asarray(views, dtype=np.float64)
    view = np.stack((np.sqrt(1 - nv**2), np.zeros_like(nv), nv), axis=1)
    halfway = view[:, None, :] + light[None, :, :]
    alignment = halfway[:, :, 2] / np.linalg.norm(halfway, axis=2)
    distribution = alpha**2 / (np.pi * (1 + (alpha**2 - 1) * alignment**2)**2)
    nl = light[:, 2]
    geometry_l = 2 * nl / (nl + np.sqrt(alpha**2 + (1 - alpha**2) * nl**2))
    geometry_v = 2 * nv / (nv + np.sqrt(alpha**2 + (1 - alpha**2) * nv**2))
    return distribution * geometry_v[:, None] * geometry_l[None, :] / (4 * nv[:, None] * nl[None, :])


def energy_lookup(alpha, probes, q):
    mu, factors, _, light, weights = q
    angular = np.concatenate((mu, probes))
    single = ideal_single(alpha, angular, light)
    energy = single @ weights.ravel()
    hemispheric = float((energy[:len(mu)] * factors) @ mu)
    verify(np.all((energy > 0) & (energy <= 1.0 + 1e-6)) and 0 < hemispheric < 1, "Invalid integrated E table")
    split = energy[:len(mu)]
    expected_multi = (1 - energy[len(mu):, None]) * (1 - split[None, :]) / (np.pi * (1 - hemispheric))
    new_hemisphere = energy[len(mu):] + (expected_multi @ (2 * np.pi * mu * factors * .5))
    verify(np.max(np.abs(new_hemisphere - 1)) < 1e-9, "Unit Fresnel multiple-scatter closure")
    return split, energy[len(mu):], hemispheric


def sources():
    return read_source("cel_math.hlsl") + read_source("cel_brdf.hlsl")


def read_source(name):
    return (BASE / name).read_text(encoding="utf-8")


def lit_shader(overload):
    text = """
uniform highp sampler2D lighting;
uniform highp sampler2D data;
out vec4 pixel;
void main() {
    ivec2 at=ivec2(gl_FragCoord.xy);
    vec3 response=reflectiveSample(texelFetch(lighting,at,0),texelFetch(data,at,0));
    pixel=vec4(response*BUDGET_SCALE,1.0);
}
"""
    define = "#define BUDGET_SCALE 3.0\n" if overload else "#define BUDGET_SCALE 1.0\n"
    return "#version 300 es\n" + FAMILY_ES + define + sources() + text


def measure(ctx, pattern, lenses, weights, negative):
    raw, timing = ctx.draw(VERTEX_ES, lit_shader(negative), {"lighting": pattern, "data": lenses}, 128, 64, 1, 3)
    rgb = raw[:, :, 0, :3]
    verify(np.isfinite(rgb).all() and np.all(rgb >= 0.0), "Invalid BRDF energy")
    integrated = np.sum(rgb * weights[:, :, None], axis=(0, 1))
    if negative:
        verify(integrated.max() > 1, "Amplified budget negative remains below 1")
    else:
        verify(integrated.max() <= 1 + 1e-6, "Model energy is not conserved for tested orientation")
    return integrated.tolist(), timing


def hemisphere():
    params = quadrature()
    mu, _, phi, _, weights = params
    views = np.asarray([.28, .63, .99], dtype=np.float64)
    report = []
    with Context() as ctx:
        for alpha in (.18, .45, .8):
            samples, responses, hemispheric = energy_lookup(alpha, views, params)
            for number, angle in enumerate(views):
                facing = np.ones((64, 128, 4), dtype="<f4")
                facing[:, :, 0] = mu[:, None]
                facing[:, :, 1] = phi[None, :]
                facing[:, :, 2] = angle
                facing[:, :, 3] = alpha
                energies = np.ones_like(facing)
                energies[:, :, 0] = samples[:, None]
                energies[:, :, 1] = responses[number]
                energies[:, :, 2] = hemispheric
                reflectance, times = measure(ctx, facing, energies, weights, False)
                report.append({"viewCosine": angle, "alpha": alpha, "integratedRGB": reflectance,
                               "egression": float(responses[number]), "energyAverage": hemispheric,
                               "fullHemisphereSamples": weights.size, "rawSoftwareNs": times})
        failed, bad_times = measure(ctx, facing, energies, weights, True)
        renderer = ctx.renderer
    return {"renderer": renderer, "physicalOptions": report, "overBudgetNegative": failed,
            "overBudgetRawNs": bad_times}


def film_shader():
    source = """
uniform highp sampler2D energy;
out vec4 pixel;
void main() {
    vec3 rgb = texelFetch(energy,ivec2(gl_FragCoord.xy),0).rgb;
    pixel=vec4(cinematicHueFilm(rgb,-8.0,8.0),1.0);
}
"""
    return "#version 300 es\n" + FAMILY_ES + sources() + source


def film():
    hues = np.asarray([[1., .17, .04], [.08, .55, 1.], [1., .02, .69], [.19, 1., .07]], dtype=np.float32)
    levels = np.exp2(np.linspace(-7., 10., 128))
    authored = hues[:, None, :] * levels[None, :, None]
    with Context() as ctx:
        image, samples = ctx.draw(VERTEX_ES, film_shader(), {"energy": rgba(authored)}, 128, 4, 1, 32)
    rgb = image[:, :, 0, :3]
    before = to_space(authored.reshape(-1, 3))[:, 1:3]
    after = to_space(rgb.reshape(-1, 3))[:, 1:3]
    delta = float(degrees(before, after).max())
    baseline = to_space(np.minimum(authored, 1).reshape(-1, 3))[:, 1:3]
    clipped_white = int(np.count_nonzero(np.linalg.norm(baseline, axis=1) < 1e-8))
    verify(delta < .05 and clipped_white > 0 and np.isfinite(rgb).all(), "True hue conservation control failed")
    return {"samples": len(before), "maxHueDriftDegrees": delta, "hardClipWhiteSamples": clipped_white,
            "scope": "authored log shoulder; not Blender AgX", "rawSoftwareNs": samples}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    energetics = hemisphere()
    tone = film()
    resident = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    verify(resident < 1288490188, "Lighting root process exceeded 1.2 GiB")
    evidence = {"pid": os.getpid(), "hemisphere": energetics, "filmic": tone, "rssPeak": resident}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(evidence["pid"], energetics["overBudgetNegative"], tone["maxHueDriftDegrees"])


if __name__ == "__main__":
    main()
