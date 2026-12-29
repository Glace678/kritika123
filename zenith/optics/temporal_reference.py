"""【模块职责】把同源时域数学接进 GLES 数值测试，同时提供独立 CPU 时域参考和低差异姿态输入。
【上游入口与下游输出】显式帧、深度和运动纹素；不读取未授权原材质或训练图像。
【线程模型与不变量】旧帧不在视口或不在同一深度表面时拒绝；负例仅在测试中明确放宽深度。
【安全修改指南（供人类与轻量 AI 阅读）】不把受控遮挡例的零残影推及游戏刀光或未经验证的轨迹。
"""

import numpy as np

from .contracts import BASE, FAMILY_ES, core

TEX = """uniform highp sampler2D currentColor;
uniform highp sampler2D oldColor;
uniform highp sampler2D velocity;
uniform highp sampler2D currentDepth;
uniform highp sampler2D oldDepth;
out vec4 outputPixel;
ivec2 domain() {return textureSize(currentColor, 0);}
ivec2 valid(ivec2 at) {return clamp(at, ivec2(0), domain()-1);}
vec3 current(ivec2 at) {return texelFetch(currentColor, valid(at), 0).rgb;}
vec3 history(ivec2 at) {return texelFetch(oldColor, valid(at), 0).rgb;}
vec3 priorSample(vec2 coordinate) {
    vec2 center = coordinate-0.5;
    ivec2 i = ivec2(floor(center));
    vec2 phase = center - vec2(i);
    vec3 aa = mix(history(i), history(i+ivec2(1,0)), phase.x);
    vec3 bb = mix(history(i+ivec2(0,1)), history(i+ivec2(1,1)), phase.x);
    return mix(aa, bb, phase.y);
}
void stats(ivec2 at, out vec3 mu, out vec3 sigma) {
    // Center before squaring to preserve faint texture on bright surfaces.
    vec3 origin = toYCoCg(current(at));
    mu = vec3(0);
    vec3 second = vec3(0);
    for(int y=-1; y<=1; ++y) {
      for(int x=-1; x<=1; ++x) {
        vec3 value = toYCoCg(current(at+ivec2(x,y))) - origin;
        mu += value;
        second += value * value;
      }
    }
    mu /= 9.0;
    sigma = sqrt(max(vec3(0), second/9.0-mu*mu));
    mu += origin;
}
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec4 direction = texelFetch(velocity,at,0);
    vec2 prior = reproject(gl_FragCoord.xy,direction.xy);
    float depth = texelFetch(currentDepth,at,0).r;
    float back = texelFetch(oldDepth,valid(ivec2(prior)),0).r;
    bool accepted = historicalAllowed(prior,vec2(domain()),depth,back,DEPTH_THRESHOLD,CAMERA_CUT);
    accepted = accepted && direction.w > 0.0;
    vec3 now = current(at);
    if (!accepted) {
        outputPixel = vec4(now, 0.0);
        return;
    }
    vec3 average;
    vec3 deviation;
    stats(at,average,deviation);
    outputPixel = resolveTemporal(now,priorSample(prior),average,deviation,direction.xy,8.0,.9,true);
}
"""


def shader(depth=False, cut=False):
    caps = "#define DEPTH_THRESHOLD " + ("1.0" if depth else "0.03") + "\n"
    caps += "#define CAMERA_CUT " + ("true" if cut else "false") + "\n"
    return "#version 300 es\n" + FAMILY_ES + caps + core() + (BASE / "temporal_math.hlsl").read_text() + TEX


def moving_plate(width=64, height=48):
    y, x = np.indices((height, width))
    bg = np.stack((.14 + .04 * np.sin(x * 2.9), .20 + .06 * np.sin(y * 2.1), .36 + .07 * np.cos(x * 2.9)), axis=2)
    prior, current = bg.copy(), bg.copy()
    strip = (y >= 9) & (y < 39)
    before = strip & (x >= 18) & (x <= 24)
    after = strip & (x >= 26) & (x <= 32)
    edge = np.asarray([.94, .13, .05])
    prior[before], current[after] = edge, edge
    vel = np.zeros((height, width, 4), dtype="<f4")
    vel[after, 0] = 8.0
    vel[:, :, 3] = 1.0
    vel[:2, :, 3] = 0.0
    z, oldz = np.full((height, width), .78), np.full((height, width), .78)
    z[after], oldz[before] = .32, .32
    egress = before & ~after
    return prior, current, vel, z, oldz, egress


def rgba(value):
    shape = (*value.shape[:2], 4)
    output = np.ones(shape, dtype="<f4")
    if value.ndim == 2:
        output[:, :, 0] = value
    else:
        output[:, :, :value.shape[-1]] = value
    return output


def inputs(scene):
    old, present, movement, depth, previous_depth, _ = scene
    return {"currentColor": rgba(present), "oldColor": rgba(old), "velocity": rgba(movement),
            "currentDepth": rgba(depth), "oldDepth": rgba(previous_depth)}


def to_space(rgb):
    matrix = np.asarray([[.25, .5, .25], [.5, 0, -.5], [-.25, .5, -.25]], dtype=np.float64)
    return np.asarray(rgb) @ matrix.T


def cpu(scene, ignore_depth=False, cut=False):
    old, current, movement, depth, past_depth, _ = scene
    height, width, _ = current.shape
    result = np.zeros((height, width, 4), dtype=np.float64)
    base = to_space(current)
    for row, col in np.ndindex(height, width):
        before = np.asarray([row, col], dtype=float) - movement[row, col, :2][::-1]
        y, x = np.rint(before).astype(int)
        local_depth = past_depth[np.clip(y, 0, height - 1), np.clip(x, 0, width - 1)]
        forward = 1.0 if ignore_depth else .03
        color = current[row, col]
        allowed = not cut and movement[row, col, 3] == 1 and 0 <= y < height and 0 <= x < width
        if not allowed or abs(depth[row, col] - local_depth) > forward:
            result[row, col, :3] = color
            continue
        y_axis = np.clip(np.arange(row - 1, row + 2), 0, height - 1)
        x_axis = np.clip(np.arange(col - 1, col + 2), 0, width - 1)
        patch = base[y_axis[:, None], x_axis]
        center = patch.reshape(-1, 3).mean(axis=0)
        sigma = patch.reshape(-1, 3).std(axis=0)
        speed = min(float(np.linalg.norm(movement[row, col, :2])) / 8, 1)
        direction = to_space(old[y, x]) - center
        reach = directional_limit(sigma * (1.25 - .5 * speed), direction)
        yuv = center + reach * direction
        rgb = [yuv[0] + yuv[1] - yuv[2], yuv[0] + yuv[2], yuv[0] - yuv[1] - yuv[2]]
        alpha = .9 + (.15 - .9) * speed
        result[row, col] = [*(color + alpha * (rgb - color)), alpha]
    return result


def directional_limit(extent, direction):
    use = np.abs(direction) > 1e-12
    return min(1.0, float(np.min(extent[use] / np.abs(direction[use]), initial=1.0)))


def inverse_radix(integer, base):
    result, position = 0.0, 1.0
    while integer:
        integer, digit = divmod(integer, base)
        position /= base
        result += digit * position
    return result


def sequence():
    return np.asarray([[inverse_radix(index, 2) - .5, inverse_radix(index, 3) - .5]
                       for index in range(1, 17)], dtype=np.float64)
