#!/usr/bin/env python3
"""Reproduce Phase 10 color-filter metrics and publish aggregate rig evidence only."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import matplotlib
import numpy as np
from p10_assets_color import color_metrics
from p10_assets_mipmap import (
    box_filter,
    downsample,
    kaiser_taps,
    linear_to_srgb,
    read_color,
    srgb_to_linear,
)

matplotlib.use("Agg")
import matplotlib.pyplot as plt

METHODS = ("sRGB box", "linear box", "linear Kaiser")
METHOD_COLORS = ("#d65b40", "#e6a32c", "#186a8a")
PUBLIC_TEXTURES = {
    "brick_wall_001": "https://polyhaven.com/a/brick_wall_001",
    "red_brick": "https://polyhaven.com/a/red_brick",
}


def synthetic_texture(size):
    rows, columns = np.mgrid[:size, :size]
    x = (columns + 0.5) * (2 * np.pi / size)
    y = (rows + 0.5) * (2 * np.pi / size)
    grating = np.sin(187 * x + 141 * y)
    checker = np.cos(233 * x) * np.cos(229 * y)
    red = 0.34 + 0.10 * np.sin(29 * x + 5 * y) + 0.14 * grating + 0.08 * checker
    green = 0.38 + 0.14 * np.cos(31 * y) + 0.12 * grating - 0.04 * checker
    blue = 0.44 + 0.09 * np.sin(53 * x - 11 * y) - 0.16 * grating + 0.09 * checker
    return linear_to_srgb(np.stack((red, green, blue), axis=-1))


def ideal_reference(srgb, factor):
    """Periodic source, rectangular Fourier low-pass and destination pixel-center evaluation."""
    height, width = srgb.shape[:2]
    vertical = np.fft.fftfreq(height)
    horizontal = np.fft.fftfreq(width)
    cutoff = 0.5 / factor
    passband = (np.abs(vertical[:, None]) < cutoff) & (np.abs(horizontal[None, :]) < cutoff)
    sampling_phase = (vertical[:, None] + horizontal[None, :]) * (factor - 1) * 0.5
    shift = np.exp(2j * np.pi * sampling_phase)
    spectrum = np.fft.fft2(srgb_to_linear(srgb), axes=(0, 1))
    filtered = np.fft.ifft2(spectrum * (passband * shift)[..., None], axes=(0, 1)).real
    return linear_to_srgb(filtered[::factor, ::factor])


def downsample_stage(image, method):
    shape = tuple(size // 2 for size in image.shape[:2])
    if method == "linear Kaiser":
        return downsample(image, shape, boundary="wrap")
    return box_filter(image, shape, linear=method == "linear box")


def benchmark_pyramid(image):
    reduced = {method: image for method in METHODS}
    metrics = {}
    reference = image
    for factor in (2, 4, 8):
        reference = ideal_reference(image, factor)
        numbers = {}
        for method in METHODS:
            start = perf_counter()
            reduced[method] = downsample_stage(reduced[method], method)
            elapsed = perf_counter() - start
            numbers[method] = color_metrics(reduced[method], reference)
            numbers[method]["stageMilliseconds"] = elapsed * 1000
        metrics[str(factor)] = numbers
    return metrics, reduced, reference


def evidence_for_texture(name, raw_path=None):
    if raw_path is None:
        image = synthetic_texture(512)
        metadata = {"source": "analytic multiband RGB sinusoidal gratings"}
    else:
        image = read_color(raw_path)
        metadata = {
            "source": PUBLIC_TEXTURES[name],
            "license": "CC0",
            "sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
            "inputName": raw_path.name,
        }
    require_opaque_poweroftwo(image)
    metrics, previews, reference = benchmark_pyramid(image)
    metadata.update(inputPixels=list(image.shape[:2]), byReduction=metrics)
    previews["Fourier reference"] = reference
    return metadata, previews


def require_opaque_poweroftwo(image):
    height, width, channels = image.shape
    if height % 8 or width % 8 or channels != 3:
        raise ValueError("benchmark input must be opaque RGB with dimensions divisible by eight")


def arrange_comparison(previews, output):
    columns = ("sRGB box", "linear Kaiser", "Fourier reference", "Error contrast")
    figure, axes = plt.subplots(len(previews), len(columns), figsize=(12, 9), layout="constrained")
    for row, (name, images) in enumerate(previews.items()):
        box_error = np.mean(np.abs(images["sRGB box"] - images["Fourier reference"]), axis=2)
        kaiser_error = np.mean(np.abs(images["linear Kaiser"] - images["Fourier reference"]), axis=2)
        gain = box_error - kaiser_error
        for column, title in enumerate(columns):
            axes[row, column].set_xticks([])
            axes[row, column].set_yticks([])
            if row == 0:
                axes[row, column].set_title(title)
            if column == 0:
                axes[row, column].set_ylabel(name.replace("_", " "), fontsize=10)
            if title == "Error contrast":
                axes[row, column].imshow(gain, cmap="RdBu", vmin=-0.07, vmax=0.07, interpolation="nearest")
            else:
                axes[row, column].imshow(images[title], interpolation="nearest")
    figure.suptitle("Linear-light 8× mip reduction\nBlue: Kaiser closer • Red: sRGB box closer")
    figure.savefig(output, dpi=180)
    plt.close(figure)


def metric_plot(textures, output):
    names = ("psnrSrgbDb", "ssimSrgb", "deltaE00Mean")
    titles = ("sRGB PSNR [dB] ↑", "sRGB SSIM ↑", "Mean ΔE00 ↓")
    figure, axes = plt.subplots(1, 3, figsize=(14, 4.8), layout="constrained")
    positions = np.arange(len(textures))
    for axis, metric, title in zip(axes, names, titles):
        for index, (method, color) in enumerate(zip(METHODS, METHOD_COLORS)):
            scores = [case["byReduction"]["8"][method][metric] for case in textures.values()]
            bars = axis.bar(positions + (index - 1) * 0.25, scores, width=0.24, label=method, color=color)
            precision = "%.2f"
            if metric == "ssimSrgb":
                precision = "%.4f"
            axis.bar_label(bars, fmt=precision, fontsize=7, padding=1)
        axis.set_xticks(positions, [name.replace("_", " ") for name in textures], rotation=15)
        axis.set_title(title)
        axis.set_ylim(top=axis.get_ylim()[1] * 1.13)
        axis.grid(axis="y", alpha=0.2)
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="outside lower center", frameon=False, ncols=3)
    figure.suptitle("8× reduction: agreement with independent Fourier low-pass")
    figure.savefig(output, dpi=185)
    plt.close(figure)


def frequency_plot(output):
    taps = kaiser_taps(256, 128)
    row = 64
    offsets = taps.indices[row] - (row * 2 + 0.5)
    frequencies = np.linspace(0, 0.5, 401)
    response = np.abs(np.exp(2j * np.pi * frequencies[:, None] * offsets) @ taps.weights[row])
    box = np.abs(np.cos(np.pi * frequencies))
    figure, axis = plt.subplots(figsize=(8.5, 4.8), layout="constrained")
    axis.plot(frequencies, response, label="Kaiser-sinc (β=6, 4 lobes)", color=METHOD_COLORS[2])
    axis.plot(frequencies, box, label="two-tap box", color=METHOD_COLORS[0])
    axis.axvline(0.25, color="#333333", linestyle=":", label="new Nyquist (2×)")
    axis.set(
        xlabel="Source cycles per pixel",
        ylabel="Magnitude",
        title="Actual 2× filter tap frequency response",
    )
    axis.legend(frameon=False)
    axis.grid(alpha=0.25)
    figure.savefig(output, dpi=190)
    plt.close(figure)


def rig_report(directory, readback_path):
    if directory is None:
        return {}
    readback = json.loads(readback_path.read_text(encoding="utf-8"))
    rigs = {}
    for role in ("M_Warrior", "F_Rogue"):
        report = json.loads((directory / role / "rig-audit.json").read_text(encoding="utf-8"))
        clip = report["clip"]
        checks = []
        for index, lod in enumerate(report["lods"]):
            data = readback[f"{clip}_LOD{index}.glb"]
            if data["sha256"] != lod["sha256"] or data["triangles"] != lod["triangles"]:
                raise ValueError("GLB read-back does not match compiler report")
            checks.append(data)
        rigs[role] = {"lods": report["lods"], "inputHashes": report["hashes"], "glbReadback": checks}
    return rigs


def rig_plot(rigs, output):
    figure, axes = plt.subplots(1, len(rigs), figsize=(12, 4.8), layout="constrained")
    requested = (50, 25, 12)
    for (role, data), axis in zip(rigs.items(), axes):
        lods = data["lods"][1:]
        x = np.arange(len(lods))
        errors = [lod["surfaceErrorMeters"] for lod in lods]
        lower = 1000 * np.asarray([error["hausdorff"]["lower"] for error in errors])
        upper = 1000 * np.asarray([error["hausdorff"]["upper"] for error in errors])
        rms = 1000 * np.asarray([error["rms"]["value"] for error in errors])
        rms_lower = 1000 * np.asarray([error["rms"]["lower"] for error in errors])
        rms_upper = 1000 * np.asarray([error["rms"]["upper"] for error in errors])
        axis.fill_between(x, rms_lower, rms_upper, color="#f3d1c7", label="RMS enclosure")
        axis.fill_between(x, lower, upper, color="#a1ced5", label="Hausdorff bracket")
        axis.plot(x, upper, color=METHOD_COLORS[2], marker="o", label="Upper bound")
        axis.plot(x, rms, color=METHOD_COLORS[0], marker="s", label="Area RMS estimate")
        labels = [
            f"{target}% target\n{data['triangles']} triangles" for target, data in zip(requested, lods)
        ]
        axis.set_xticks(x, labels)
        axis.set(xlabel="LOD budget", ylabel="Rest surface error [mm]", title=role.replace("_", " "))
        axis.grid(alpha=0.25)
        axis.legend(frameon=False)
    figure.suptitle("Original upper-garment meshes: continuous symmetric Hausdorff and RMS")
    figure.savefig(output, dpi=180)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("texture_directory", type=Path)
    parser.add_argument("report_directory", type=Path)
    parser.add_argument("--lod-reports", type=Path)
    parser.add_argument("--glb-readback", type=Path)
    args = parser.parse_args()
    args.report_directory.mkdir(parents=True, exist_ok=True)
    textures = {}
    previews = {}
    textures["synthetic"], previews["synthetic"] = evidence_for_texture("synthetic")
    for name in PUBLIC_TEXTURES:
        textures[name], previews[name] = evidence_for_texture(name, args.texture_directory / f"{name}.png")
    rigs = rig_report(args.lod_reports, args.glb_readback)
    result = {
        "reference": "Half-pixel centered periodic Fourier low-pass; cutoff equal to new Nyquist, exclusive",
        "textureBoundary": "wrap",
        "levels": "progressive float-precision 2×, 4×, and 8×, no per-level 8-bit rounding",
        "textures": textures,
        "nativeRigs": rigs,
    }
    dest = args.report_directory
    (dest / "task6_benchmark.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    arrange_comparison(previews, dest / "task6_texture_comparison.png")
    metric_plot(textures, dest / "task6_texture_metrics.png")
    frequency_plot(dest / "task6_frequency_response.png")
    if rigs:
        rig_plot(rigs, dest / "task6_hausdorff_bounds.png")


if __name__ == "__main__":
    main()
