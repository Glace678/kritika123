"""【模块职责】构造逐像素跨后端矩阵/色彩夹具与独立浮点参考，不使用商业图像。
【上游入口与下游输出】同源着色器由本模块包装到 GLES；返回浮点帧数组和可证伪误差。
【线程模型与不变量】全像素要求有限；记录无色度或各向同性点，不让删点掩盖误差。
【安全修改指南（供人类与轻量 AI 阅读）】角度以向量叉积和点积计算，不用不稳定的截断反余弦。
"""

from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parent
VERTEX_ES = """#version 300 es
void main() {
  vec2 corners[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
  gl_Position = vec4(corners[gl_VertexID], 0.0, 1.0);
}
"""
FAMILY_ES = """precision highp float;
precision highp int;
#define float2 vec2
#define float3 vec3
#define float4 vec4
"""
PROBE_ES = """
uniform highp sampler2D centerInput;
uniform highp sampler2D historyInput;
uniform highp sampler2D extentInput;
uniform highp sampler2D tensorInput;
layout (location = 0) out vec4 limited;
layout (location = 1) out vec4 tangent;
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec3 center = texelFetch(centerInput, at, 0).xyz;
    vec3 history = texelFetch(historyInput, at, 0).xyz;
    vec3 bound = texelFetch(extentInput, at, 0).xyz;
    vec3 moments = texelFetch(tensorInput, at, 0).xyz;
    limited = centerRay(center, history, bound);
    tangent = tangentFrame(moments);
}
"""


def core():
    return (BASE / "optics_math.hlsl").read_text(encoding="utf8")


def fragment_es():
    return "#version 300 es\n" + FAMILY_ES + core() + PROBE_ES


def fixture(seed, count=4096):
    rng = np.random.default_rng(seed)
    center = rng.uniform(-.25, .7, (count, 4)).astype("<f4")
    history = rng.uniform(-.5, 1.1, (count, 4)).astype("<f4")
    extent = rng.uniform(.03, .45, (count, 4)).astype("<f4")
    center[:5, :3] = [[0., .11, -.22], [0., .1, .1], [0., 0., 0.], [.5, .12, 0.], [.5, .2, .3]]
    history[:5, :3] = [[0., .11, -.22], [.5, -.2, .4], [.2, .8, .8], [.5, .12, .0000001], [.8, .21, .3]]
    extent[:5, :3] = [[0., .5, .3], [0., 0., 0.], [.75, .15, .45], [.3, .3, 0.], [.3, .5, .5]]
    direction = rng.uniform(-np.pi, np.pi, count)
    large = rng.uniform(.03, 2., count)
    small = large * rng.uniform(.05, .99, count)
    direction[:6] = [0, np.pi / 8, np.pi / 4, np.pi / 2, 0., 0.]
    large[4:6] = (1., 0.)
    small[4:6] = large[4:6]
    cosine = np.cos(direction)
    sine = np.sin(direction)
    tensor = np.column_stack((large * cosine**2 + small * sine**2, (large - small) * sine * cosine,
                              large * sine**2 + small * cosine**2, np.ones(count))).astype("<f4")
    return np.stack((center, history, extent, tensor), axis=1).astype("<f4")


def independent_ray(case):
    center, history, extent = [case[:, index, :3].astype(np.float64) for index in range(3)]
    delta = history - center
    with np.errstate(divide="ignore", invalid="ignore"):
        contacts = (extent / np.abs(delta))
    contacts[delta == 0] = 1.
    scale = np.minimum(1.0, contacts.min(axis=1))
    return np.column_stack((center + scale[:, None] * delta, scale))


def independent_axis(case):
    points = case[:, 3, :3].astype(np.float64)
    matrix = np.empty((len(points), 2, 2), dtype=np.float64)
    matrix[:, 0, 0], matrix[:, 0, 1], matrix[:, 1, 1] = points.T
    matrix[:, 1, 0] = matrix[:, 0, 1]
    values, vectors = np.linalg.eigh(matrix)
    gap = values[:, 1] - values[:, 0]
    trace = values.sum(axis=1)
    direction = vectors[:, :, 0]
    iso = gap <= 1e-8 * np.maximum(trace, 1.0)
    direction[iso] = [1., 0.]
    coherence = np.where(iso, 0., gap / (trace + 1e-5))
    return np.column_stack((direction, coherence, values[:, 1])), iso


def degrees(first, second, unsigned=False):
    first = np.asarray(first, dtype=np.float64)
    second = np.asarray(second, dtype=np.float64)
    cross = first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]
    dot = np.einsum("ij,ij->i", first, second)
    return np.degrees(np.arctan2(np.abs(cross), np.abs(dot) if unsigned else dot))


def public_checks(case, computed):
    ray, trace = independent_ray(case), independent_axis(case)
    axis, iso = trace
    observed_ray, observed_axis = computed[:, 0, :], computed[:, 1, :]
    if not np.isfinite(computed).all():
        raise ValueError("Shader emitted NaN/Inf")
    center = case[:, 0, :3].astype(np.float64)
    hue = np.linalg.norm(ray[:, 1:3], axis=1) >= 1e-4
    vector = ray[:, 1:3] - center[:, 1:3]
    defined = np.linalg.norm(vector, axis=1) >= 1e-4
    hue_error = degrees(ray[hue, 1:3], observed_ray[hue, 1:3])
    shift = degrees(vector[defined], observed_ray[defined, 1:3] - center[defined, 1:3])
    tangents = degrees(axis[~iso, :2], observed_axis[~iso, :2], unsigned=True)
    culled = np.clip(case[:, 1, :3] - center, -case[:, 2, :3], case[:, 2, :3])
    negative = degrees(vector[defined], culled[defined, 1:3])
    errors = {"pixels": len(case), "hueDefined": int(hue.sum()), "deltaHueDefined": int(defined.sum()),
              "axisDefined": int((~iso).sum()), "negativeIndependentAxesHueMaxDegrees": float(negative.max()),
              "hueMaxDegrees": float(hue_error.max()), "deltaHueMaxDegrees": float(shift.max()),
              "axisMaxDegrees": float(tangents.max()),
              "rayMaxAbsolute": float(np.max(np.abs(ray - observed_ray))),
              "spectralMaxAbsolute": float(np.max(np.abs(axis[:, 2:] - observed_axis[:, 2:])))}
    if max(errors["hueMaxDegrees"], errors["deltaHueMaxDegrees"], errors["axisMaxDegrees"]) >= .05:
        raise ValueError("Shader exceeded the angular precision contract")
    if errors["rayMaxAbsolute"] >= 2e-6 or errors["negativeIndependentAxesHueMaxDegrees"] < 1.0:
        raise ValueError("Incorrect ray or an ineffective nonparallel clipping check")
    if not np.array_equal(observed_axis[iso, :2], axis[iso, :2]):
        raise ValueError("Isotropic tangent fallback changed")
    return errors
