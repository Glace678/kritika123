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
ivec2 valid(ivec2 at) {return clamp(at, ivec2(0), max(domain() - ivec2(1), ivec2(0)));}
bool tryCurrent(ivec2 at, out vec3 color) {
    vec3 raw = texelFetch(currentColor, valid(at), 0).rgb;
    if (!isFinite3(raw)) {
        color = vec3(0.0);
        return false;
    }
    color = clamp(raw, vec3(0.0), vec3(65504.0));
    return true;
}
vec3 current(ivec2 at) {return sanitizeHdrColor(texelFetch(currentColor, valid(at), 0).rgb);}
bool tryHistory(ivec2 at, out vec3 color) {
    vec3 raw = texelFetch(oldColor, valid(at), 0).rgb;
    if (!isFinite3(raw)) {
        color = vec3(0.0);
        return false;
    }
    color = clamp(raw, vec3(0.0), vec3(65504.0));
    return true;
}
vec3 history(ivec2 at) {return sanitizeHdrColor(texelFetch(oldColor, valid(at), 0).rgb);}
void accumulateCorner(ivec2 corner, float weight, inout vec3 accum, inout float weightSum) {
    if (weight <= 0.0) {
        return;
    }
    vec3 sampleColor = vec3(0.0);
    if (tryHistory(corner, sampleColor)) {
        accum += weight * sampleColor;
        weightSum += weight;
    }
}
vec3 priorSample(vec2 coordinate) {
    if (!isFinite2(coordinate)) {
        return vec3(0.0);
    }
    vec2 center = coordinate - 0.5;
    ivec2 anchor = ivec2(floor(center));
    vec2 phase = clamp(center - vec2(anchor), vec2(0.0), vec2(1.0));
    vec3 accum = vec3(0.0);
    float weightSum = 0.0;
    accumulateCorner(anchor, (1.0 - phase.x) * (1.0 - phase.y), accum, weightSum);
    accumulateCorner(anchor + ivec2(1, 0), phase.x * (1.0 - phase.y), accum, weightSum);
    accumulateCorner(anchor + ivec2(0, 1), (1.0 - phase.x) * phase.y, accum, weightSum);
    accumulateCorner(anchor + ivec2(1, 1), phase.x * phase.y, accum, weightSum);
    if (weightSum <= 0.0) {
        return vec3(0.0);
    }
    return sanitizeHdrColor(accum / weightSum);
}
vec3 compressYCoCg(vec3 ycocg) {
    float luma = max(ycocg.x, 0.0);
    return ycocg / (1.0 + luma);
}
void stats(ivec2 at, out vec3 mu, out vec3 sigma) {
    // Accumulate finite 3x3 samples in Karis/Reinhard compressed YCoCg space to bound fireflies.
    vec3 centerColor = vec3(0.0);
    vec3 origin = vec3(0.0);
    if (tryCurrent(at, centerColor)) {
        origin = compressYCoCg(toYCoCg(centerColor));
    }
    vec3 meanOffset = vec3(0.0);
    vec3 squared = vec3(0.0);
    float validCount = 0.0;
    for (int y = -1; y <= 1; ++y) {
        for (int x = -1; x <= 1; ++x) {
            vec3 sampleColor = vec3(0.0);
            if (tryCurrent(at + ivec2(x, y), sampleColor)) {
                vec3 compressed = compressYCoCg(toYCoCg(sampleColor)) - origin;
                meanOffset += compressed;
                squared += compressed * compressed;
                validCount += 1.0;
            }
        }
    }
    if (validCount <= 0.0) {
        mu = vec3(0.0);
        sigma = vec3(0.0);
        return;
    }
    meanOffset /= validCount;
    vec3 compressedStd = sqrt(max(vec3(0.0), squared / validCount - meanOffset * meanOffset));
    vec3 compressedMean = meanOffset + origin;
    float invScale = 1.0 / max(1.0 - compressedMean.x, 1.0 / (1.0 + 65504.0));
    mu = clamp(compressedMean * invScale, vec3(0.0, -65504.0, -65504.0), vec3(65504.0));
    vec3 rawSigma = vec3(
        compressedStd.x * invScale * invScale,
        compressedStd.y * invScale,
        compressedStd.z * invScale
    );
    sigma = clamp(rawSigma, vec3(0.0), vec3(65504.0));
}
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec4 direction = texelFetch(velocity, at, 0);
    vec2 prior = reproject(gl_FragCoord.xy, direction.xy);
    float depth = texelFetch(currentDepth, at, 0).r;
    ivec2 priorDepthPixel = isFinite2(prior) ? valid(ivec2(floor(prior))) : ivec2(0);
    float back = texelFetch(oldDepth, priorDepthPixel, 0).r;
    bool accepted = historicalAllowed(prior, vec2(domain()), depth, back, DEPTH_THRESHOLD, CAMERA_CUT);
    accepted = accepted && direction.w > 0.0;
    vec3 now = current(at);
    if (!accepted) {
        outputPixel = vec4(now, 0.0);
        return;
    }
    vec3 average = vec3(0.0);
    vec3 deviation = vec3(0.0);
    stats(at, average, deviation);
    outputPixel = resolveTemporal(now, priorSample(prior), average, deviation, direction.xy, 8.0, .9, true);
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


def _sanitize_hdr(value):
    arr = np.asarray(value, dtype=np.float64)
    return np.clip(np.where(np.isfinite(arr), arr, 0.0), 0.0, 65504.0)


def _reproject_linear(old_safe, old_finite, prior_xy):
    if not np.isfinite(prior_xy).all():
        return np.zeros(3, dtype=np.float64)
    height, width = old_finite.shape
    center = prior_xy - 0.5
    anchor = np.floor(center).astype(int)
    phase = np.clip(center - anchor, 0.0, 1.0)
    corners = (
        (anchor[0], anchor[1], (1.0 - phase[0]) * (1.0 - phase[1])),
        (anchor[0] + 1, anchor[1], phase[0] * (1.0 - phase[1])),
        (anchor[0], anchor[1] + 1, (1.0 - phase[0]) * phase[1]),
        (anchor[0] + 1, anchor[1] + 1, phase[0] * phase[1]),
    )
    accum = np.zeros(3, dtype=np.float64)
    weight_sum = 0.0
    for cx, cy, weight in corners:
        if weight <= 0.0:
            continue
        sy = int(np.clip(cy, 0, height - 1))
        sx = int(np.clip(cx, 0, width - 1))
        if old_finite[sy, sx]:
            accum += weight * old_safe[sy, sx]
            weight_sum += weight
    if weight_sum <= 0.0:
        return np.zeros(3, dtype=np.float64)
    return _sanitize_hdr(accum / weight_sum)


def _neighborhood_stats(compressed, finite_mask, row, col):
    height, width = finite_mask.shape
    y_axis = np.clip(np.arange(row - 1, row + 2), 0, height - 1)
    x_axis = np.clip(np.arange(col - 1, col + 2), 0, width - 1)
    patch_valid = finite_mask[y_axis[:, None], x_axis].reshape(-1)
    if not np.any(patch_valid):
        return np.zeros(3, dtype=np.float64), np.zeros(3, dtype=np.float64)
    origin = compressed[row, col] if finite_mask[row, col] else np.zeros(3, dtype=np.float64)
    samples = compressed[y_axis[:, None], x_axis].reshape(-1, 3)[patch_valid] - origin
    mean_offset = samples.mean(axis=0)
    squared = np.mean(samples * samples, axis=0)
    compressed_std = np.sqrt(np.maximum(0.0, squared - mean_offset * mean_offset))
    compressed_mean = mean_offset + origin
    inv_scale = 1.0 / max(1.0 - float(compressed_mean[0]), 1.0 / (1.0 + 65504.0))
    average = np.clip(compressed_mean * inv_scale, [0.0, -65504.0, -65504.0], 65504.0)
    deviation = np.clip(
        np.asarray([compressed_std[0] * inv_scale * inv_scale,
                    compressed_std[1] * inv_scale,
                    compressed_std[2] * inv_scale], dtype=np.float64),
        0.0, 65504.0,
    )
    return average, deviation


def cpu(scene, ignore_depth=False, cut=False):
    old, current, movement, depth, past_depth, _ = scene
    height, width, _ = current.shape
    result = np.zeros((height, width, 4), dtype=np.float64)
    current_arr = np.asarray(current, dtype=np.float64)
    old_arr = np.asarray(old, dtype=np.float64)
    current_finite = np.isfinite(current_arr).all(axis=2)
    old_finite = np.isfinite(old_arr).all(axis=2)
    safe_current = _sanitize_hdr(current_arr)
    safe_old = _sanitize_hdr(old_arr)
    ycocg_current = to_space(safe_current)
    compressed = ycocg_current / (1.0 + np.maximum(ycocg_current[:, :, :1], 0.0))
    forward = 1.0 if ignore_depth else .03
    for row, col in np.ndindex(height, width):
        color = safe_current[row, col]
        motion = np.asarray(movement[row, col, :2], dtype=np.float64)
        prior_xy = np.asarray([col + 0.5, row + 0.5], dtype=np.float64) - motion
        prior_finite = bool(np.isfinite(prior_xy).all())
        px = int(np.clip(np.floor(prior_xy[0]), 0, width - 1)) if prior_finite else 0
        py = int(np.clip(np.floor(prior_xy[1]), 0, height - 1)) if prior_finite else 0
        curr_depth = float(depth[row, col])
        local_depth = float(past_depth[py, px])
        in_bounds = prior_finite and 0.5 <= prior_xy[0] <= width - 0.5 and 0.5 <= prior_xy[1] <= height - 0.5
        surfaces = (np.isfinite(curr_depth) and 0.0 <= curr_depth < 1.0
                    and np.isfinite(local_depth) and 0.0 <= local_depth < 1.0)
        valid_vel = np.isfinite(movement[row, col, 3]) and movement[row, col, 3] > 0.0
        allowed = not cut and valid_vel and in_bounds and surfaces and abs(curr_depth - local_depth) <= forward
        if not allowed:
            result[row, col, :3] = color
            continue
        center, sigma = _neighborhood_stats(compressed, current_finite, row, col)
        prior = _reproject_linear(safe_old, old_finite, prior_xy)
        speed = min(float(np.linalg.norm(motion)) / 8.0, 1.0)
        direction = to_space(prior) - center
        reach = directional_limit(sigma * (1.25 - .5 * speed), direction)
        yuv = center + reach * direction
        rgb = _sanitize_hdr([yuv[0] + yuv[1] - yuv[2], yuv[0] + yuv[2], yuv[0] - yuv[1] - yuv[2]])
        alpha = .9 + (.15 - .9) * speed
        result[row, col] = [*_sanitize_hdr(color + alpha * (rgb - color)), alpha]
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
