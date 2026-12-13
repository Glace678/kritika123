#!/usr/bin/env python3
"""Offline color-texture mipmaps in IEC sRGB/linear light.

Input/output channels are dimensionless encoded RGB(A), normalized to [0,1].
Linear-light RGB and untinted linear alpha are filtered as a premultiplied
pair. Kernels integrate to unity separately for each output phase. Input
normal maps, roughness maps, masks and HDR values are NOT color textures;
do not use this tool on them. Source original bytes are never modified.
"""

import argparse
import io
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageCms


class Taps(NamedTuple):
    indices: np.ndarray
    weights: np.ndarray


def srgb_to_linear(value):
    encoded = np.clip(np.asarray(value, dtype=np.float64), 0.0, 1.0)
    return np.where(encoded <= 0.04045, encoded / 12.92, ((encoded + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(value):
    light = np.clip(np.asarray(value, dtype=np.float64), 0.0, 1.0)
    return np.where(light <= 0.0031308, 12.92 * light, 1.055 * light ** (1.0 / 2.4) - 0.055)


def border_indices(indices, size, boundary):
    if boundary == "wrap":
        return indices % size
    if boundary == "clamp":
        return np.clip(indices, 0, size - 1)
    if boundary == "reflect":
        folded = indices % (2 * size)
        return np.where(folded < size, folded, 2 * size - 1 - folded)
    raise ValueError("unknown boundary mode")


def kaiser_window(radius_fraction, beta):
    inside = np.abs(radius_fraction) <= 1
    # The radial argument is clamped only to avoid taking sqrt of a negative at the support edge.
    radial = np.sqrt(np.maximum(0.0, 1.0 - radius_fraction**2))
    value = np.i0(beta * radial) / np.i0(beta)
    return np.where(inside, value, 0.0)


def kaiser_taps(input_size, output_size, lobes=4, beta=6.0, boundary="clamp"):
    if not 1 <= output_size <= input_size:
        raise ValueError("Kaiser filter requires a valid non-increasing dimension")
    if input_size == output_size:
        return Taps(np.arange(input_size)[:, None], np.ones((input_size, 1)))
    scale = input_size / output_size
    radius = lobes * scale
    centers = (np.arange(output_size) + 0.5) * scale - 0.5
    left = np.ceil(centers - radius).astype(int)
    # A rectangular tap table allows chunks of output pixels to share one vectorized operation.
    indices = left[:, None] + np.arange(int(np.ceil(2 * radius)) + 1)
    distance = indices - centers[:, None]
    weights = np.sinc(distance / scale) * kaiser_window(distance / radius, beta) / scale
    weights /= weights.sum(axis=1, keepdims=True)
    return Taps(border_indices(indices, input_size, boundary), weights)


def box_taps(input_size, output_size):
    if not 1 <= output_size <= input_size:
        raise ValueError("box filter requires a valid non-increasing dimension")
    scale = input_size / output_size
    left = np.arange(output_size) * scale
    right = left + scale
    indices = np.floor(left).astype(int)[:, None] + np.arange(int(np.ceil(scale)) + 1)
    weights = np.minimum(right[:, None], indices + 1) - np.maximum(left[:, None], indices)
    return Taps(np.clip(indices, 0, input_size - 1), np.maximum(0, weights) / scale)


def apply_axis(image, axis, taps):
    moved = np.moveaxis(image, axis, 0)
    output_shape = (len(taps.indices),) + moved.shape[1:]
    output = np.empty(output_shape, dtype=np.float64)
    # Gather rows in bounded chunks instead of allocating all taps for all pixels.
    footprint = int(np.prod(moved.shape[1:])) * taps.indices.shape[1]
    batch = max(1, (2**18) // footprint)
    for start in range(0, len(output), batch):
        end = min(len(output), start + batch)
        rows = moved[taps.indices[start:end]]
        output[start:end] = np.einsum("nt,ntwc->nwc", taps.weights[start:end], rows)
    return np.moveaxis(output, 0, axis)


def resample_linear(image, shape, beta=6.0, lobes=4, boundary="clamp"):
    if not 1 <= lobes <= 16 or not 0 <= beta <= 20:
        raise ValueError("unsupported Kaiser window")
    height, width = shape
    horizontal = kaiser_taps(image.shape[1], width, lobes, beta, boundary)
    vertical = kaiser_taps(image.shape[0], height, lobes, beta, boundary)
    return apply_axis(apply_axis(image, 1, horizontal), 0, vertical)


def box_filter(image, shape, linear=False):
    image = validate_color(image)
    if image.shape[-1] != 3:
        raise ValueError("benchmark box filter expects opaque RGB")
    if linear:
        image = srgb_to_linear(image)
    height, width = shape
    horizontal = box_taps(image.shape[1], width)
    vertical = box_taps(image.shape[0], height)
    result = apply_axis(apply_axis(image, 1, horizontal), 0, vertical)
    if linear:
        return linear_to_srgb(result)
    return result


def validate_color(image):
    pixels = np.asarray(image, dtype=np.float64)
    if pixels.ndim != 3 or pixels.shape[2] not in (3, 4) or not all(pixels.shape):
        raise ValueError("expected a nonempty RGB or RGBA array")
    if not np.isfinite(pixels).all() or np.min(pixels) < 0 or np.max(pixels) > 1:
        raise ValueError("color texture channels must be finite in [0, 1]")
    return pixels


def downsample(image, shape, beta=6.0, lobes=4, boundary="clamp"):
    pixels = validate_color(image)
    rgb = srgb_to_linear(pixels[..., :3])
    if pixels.shape[2] == 3:
        return linear_to_srgb(resample_linear(rgb, shape, beta, lobes, boundary))
    alpha = pixels[..., 3:4]
    associated = np.concatenate((alpha * rgb, alpha), axis=2)
    reduced = resample_linear(associated, shape, beta, lobes, boundary)
    # Negative lobes can ring: enforce premultiplied RGB in [0, alpha], then unassociate.
    filtered_alpha = np.clip(reduced[..., 3:4], 0.0, 1.0)
    premultiplied = np.clip(reduced[..., :3], 0.0, filtered_alpha)
    color = np.divide(
        premultiplied, filtered_alpha, out=np.zeros_like(premultiplied), where=filtered_alpha > 1e-12
    )
    return np.concatenate((linear_to_srgb(color), filtered_alpha), axis=2)


def mipmap_chain(image, beta=6.0, lobes=4, boundary="clamp"):
    # A level feeds the next at full float precision; quantization is for output PNGs only.
    level = validate_color(image)
    yield level
    while level.shape[:2] != (1, 1):
        shape = tuple(max(1, size // 2) for size in level.shape[:2])
        level = downsample(level, shape, beta, lobes, boundary)
        yield level


def png_bit_depth(path):
    with path.open("rb") as stream:
        header = stream.read(25)
    if len(header) == 25 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
        return header[24]
    return None


def read_png16(path, size, mode):
    # Pillow decodes RGB16 through an RGB8 surface, so demand the optional lossless reader.
    decoder = shutil.which("ffmpeg")
    if decoder is None:
        raise ValueError("RGB16/RGBA16 PNG requires ffmpeg to avoid silent 8-bit truncation")
    channels = len(mode)
    width, height = size
    pixel_format = "rgb48le"
    if mode == "RGBA":
        pixel_format = "rgba64le"
    command = [
        decoder,
        "-v",
        "error",
        "-nostdin",
        "-threads",
        "1",
        "-i",
        str(path.resolve()),
        "-frames:v",
        "1",
        "-pix_fmt",
        pixel_format,
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    decoded = subprocess.run(command, capture_output=True, check=True, timeout=60).stdout
    if len(decoded) != width * height * channels * 2:
        raise ValueError("unexpected 16-bit color decode byte count")
    return np.frombuffer(decoded, dtype="<u2").reshape(height, width, channels) / 65535.0


def read_color(path):
    with Image.open(path) as image:
        if image.mode not in ("RGB", "RGBA"):
            raise ValueError(f"expected RGB(A) color texture, got {image.mode}")
        if image.width * image.height > 2**24:
            raise ValueError("offline mip generator accepts textures up to 16 megapixels")
        profile = image.info.get("icc_profile")
        if png_bit_depth(path) == 16:
            if profile:
                raise ValueError("convert RGB16 PNG with an embedded profile to sRGB before filtering")
            return read_png16(path, image.size, image.mode)
        if profile:
            # Honor embedded color profiles instead of reinterpreting AdobeRGB as sRGB.
            source_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            image = ImageCms.profileToProfile(image, source_profile, ImageCms.createProfile("sRGB"))
        return np.asarray(image, dtype=np.float64) / 255.0


def encode_png(pixels, path):
    image = Image.fromarray(np.rint(np.clip(pixels, 0.0, 1.0) * 255).astype(np.uint8))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    image.save(path, icc_profile=profile.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="new directory to receive mip-XX.png")
    parser.add_argument("--boundary", choices=("clamp", "reflect", "wrap"), default="clamp")
    parser.add_argument("--beta", type=float, default=6.0)
    parser.add_argument("--lobes", type=int, default=4)
    parser.add_argument(
        "--color-srgb", action="store_true", required=True, help="confirm RGB(A) color, not data"
    )
    options = parser.parse_args()
    image = read_color(options.source)
    options.output.mkdir(parents=True, exist_ok=False)
    for index, level in enumerate(mipmap_chain(image, options.beta, options.lobes, options.boundary)):
        encode_png(level, options.output / f"mip-{index:02}.png")


if __name__ == "__main__":
    main()
