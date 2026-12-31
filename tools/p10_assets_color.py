"""【模块职责】评估可见 sRGB 纹理的 PSNR、高斯 SSIM 与 CIEDE2000。
【上游入口与下游输出】接收同尺寸归一化 RGB，输出无量纲差值与 dB；不处理非颜色贴图。
【线程模型与不变量】离线向量化计算，不写输入；非有限或越界颜色不得被当作指标。
【安全修改指南】保留标准 D65、ICC 转换和高精度 34 对参考值，合法纹理结果需匹配旧版。

PSNR, local Gaussian SSIM, and CIEDE2000 for RGB color texture evaluation.

PSNR uses normalized RGB (peak 1); decibels summarize mean squared error.
SSIM is averaged over the three encoded channels. Lab uses sRGB's D65
reference white. CIEDE2000 uses the usual unit parametric factors and reports
dimensionless perceptual differences, not RGB levels.
"""

import numpy as np
from p10_assets_mipmap import srgb_to_linear, validate_color
from scipy.ndimage import gaussian_filter

XYZ_FROM_LINEAR = np.asarray(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]
)
D65 = np.asarray([0.95047, 1.0, 1.08883])


def psnr(observed, reference):
    squared_error = np.mean((observed - reference) ** 2)
    if squared_error == 0:
        return None
    return float(-10.0 * np.log10(squared_error))


def ssim(observed, reference):
    # Gaussian window with standard sigma 1.5 and radius 5 (11 × 11 support).
    def smooth(image):
        return gaussian_filter(image, (1.5, 1.5, 0), mode="reflect", radius=(5, 5, 0))

    mean_first = smooth(observed)
    mean_second = smooth(reference)
    var_first = np.maximum(0.0, smooth(observed**2) - mean_first**2)
    var_second = np.maximum(0.0, smooth(reference**2) - mean_second**2)
    covariance = smooth(observed * reference) - mean_first * mean_second
    luminance = (2 * mean_first * mean_second + 0.01**2) / (mean_first**2 + mean_second**2 + 0.01**2)
    contrast_structure = (2 * covariance + 0.03**2) / (var_first + var_second + 0.03**2)
    return float(np.mean(luminance * contrast_structure))


def rgb_to_lab(encoded):
    relative_xyz = (srgb_to_linear(encoded) @ XYZ_FROM_LINEAR.T) / D65
    threshold = 6.0 / 29.0
    # The tangent below delta^3 keeps the cube-root transfer continuous near black.
    mapped = np.where(
        relative_xyz > threshold**3, np.cbrt(relative_xyz), relative_xyz / (3 * threshold**2) + 4 / 29
    )
    lightness = 116 * mapped[..., 1] - 16
    green_red = 500 * (mapped[..., 0] - mapped[..., 1])
    blue_yellow = 200 * (mapped[..., 1] - mapped[..., 2])
    return np.stack((lightness, green_red, blue_yellow), axis=-1)


def chroma_scale(average_chroma):
    power = average_chroma**7
    return np.sqrt(power / (power + 25.0**7))


def polar_coordinates(green_red, blue_yellow, correction):
    adjusted_red = green_red * (1.0 + correction)
    chroma = np.hypot(adjusted_red, blue_yellow)
    hue = np.mod(np.degrees(np.arctan2(blue_yellow, adjusted_red)), 360.0)
    return chroma, np.where(chroma > 0.0, hue, 0.0)


def hue_terms(first, second, both_colored):
    difference = second - first
    alternate = np.where(difference > 180, difference - 360, difference)
    alternate = np.where(difference < -180, difference + 360, alternate)
    delta = np.where(both_colored, alternate, 0.0)
    summed = first + second
    wrapped_average = np.where(summed < 360, (summed + 360) * 0.5, (summed - 360) * 0.5)
    average = np.where(np.abs(difference) <= 180, summed * 0.5, wrapped_average)
    return delta, np.where(both_colored, average, summed)


def hue_weight(hue):
    degrees = np.radians
    return (
        1.0
        - 0.17 * np.cos(degrees(hue - 30.0))
        + 0.24 * np.cos(degrees(2.0 * hue))
        + 0.32 * np.cos(degrees(3.0 * hue + 6.0))
        - 0.20 * np.cos(degrees(4.0 * hue - 63.0))
    )


def ciede2000(reference_lab, observed_lab):
    first_light, first_red, first_blue = np.moveaxis(np.asarray(reference_lab), -1, 0)
    second_light, second_red, second_blue = np.moveaxis(np.asarray(observed_lab), -1, 0)
    initial_chroma = (np.hypot(first_red, first_blue) + np.hypot(second_red, second_blue)) * 0.5
    correction = (1.0 - chroma_scale(initial_chroma)) * 0.5
    first_chroma, first_hue = polar_coordinates(first_red, first_blue, correction)
    second_chroma, second_hue = polar_coordinates(second_red, second_blue, correction)
    delta_hue, mean_hue = hue_terms(first_hue, second_hue, (first_chroma * second_chroma) > 0)
    mean_light = (first_light + second_light) * 0.5
    mean_chroma = (first_chroma + second_chroma) * 0.5
    light_offset_squared = (mean_light - 50.0) ** 2
    light_scale = 1 + 0.015 * light_offset_squared / np.sqrt(20.0 + light_offset_squared)
    chroma_weight = 1 + 0.045 * mean_chroma
    hue_scale = 1 + 0.015 * mean_chroma * hue_weight(mean_hue)
    light = (second_light - first_light) / light_scale
    chroma = (second_chroma - first_chroma) / chroma_weight
    hue = 2 * np.sqrt(first_chroma * second_chroma) * np.sin(np.radians(delta_hue * 0.5)) / hue_scale
    rotation = 30.0 * np.exp(-(((mean_hue - 275.0) / 25.0) ** 2))
    interaction = -2.0 * chroma_scale(mean_chroma) * np.sin(np.radians(2 * rotation))
    return np.sqrt(np.maximum(0.0, light**2 + chroma**2 + hue**2 + interaction * chroma * hue))


def color_metrics(observed, reference):
    observed = validate_color(observed)
    reference = validate_color(reference)
    if observed.shape != reference.shape or observed.shape[2] != 3:
        raise ValueError("metrics require equal RGB image shapes")
    difference = ciede2000(rgb_to_lab(reference), rgb_to_lab(observed))
    return {
        "psnrSrgbDb": psnr(observed, reference),
        "psnrLinearDb": psnr(srgb_to_linear(observed), srgb_to_linear(reference)),
        "ssimSrgb": ssim(observed, reference),
        "deltaE00Mean": float(np.mean(difference)),
        "deltaE00P95": float(np.percentile(difference, 95)),
        "deltaE00Max": float(np.max(difference)),
    }
