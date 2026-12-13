#!/usr/bin/env python3
(
    "Generate an original stylised head's directional SDF texture set. Not a "
    "reconstruction of missing head assets."
)

import argparse, hashlib, json
from pathlib import Path
import numpy as np
from scipy.ndimage import distance_transform_edt
from PIL import Image


def shape(size):
    y, x = (np.indices((size, size), dtype=float) + 0.5) * (2 / size) - 1
    z = 1 - (x / (0.835 - 0.1 * np.maximum(y, 0))) ** 2 - (y / 0.965) ** 2
    mask = z > 0
    nose = 0.14 * np.exp(-((x / 0.088) ** 2 + ((y - 0.19) / 0.155) ** 2))
    chin = 0.048 * np.exp(-((x / 0.27) ** 2 + ((y - 0.61) / 0.17) ** 2))
    depth = (0.76 * np.sqrt(np.maximum(0, z)) + nose + chin) * mask
    dy, dx = np.gradient(depth, 2 / size)
    normals = np.stack([-dx, -dy, np.ones_like(dx)], axis=2)
    return x, y, mask, normals / np.linalg.norm(normals, axis=2, keepdims=True)


def generate(dest, size):
    x, y, valid, normal = shape(size)
    results = []
    for degree in range(0, 360, 30):
        a = np.radians(degree)
        light = np.array([0.935 * np.sin(a), -0.355, 0.935 * np.cos(a)])
        ndl = normal @ light
        # The top fringe is hand-shaped; do not reconstruct a copyrighted character.
        fringe = -0.52 + 0.11 * np.cos(10 * x + 0.73 * np.sin(a)) + 0.05 * np.cos(23 * x)
        lit = (ndl > -0.035) & valid & (y > fringe)
        if not np.any(lit):
            signed = np.full_like(x, -size)
        else:
            signed = distance_transform_edt(lit) - distance_transform_edt(~lit)
        encoded = np.rint((0.5 + np.clip(signed / (size * 0.16), -0.5, 0.5)) * 255).astype(np.uint8)
        assert np.array_equal(encoded > 127, lit)
        path = dest / f"face_{size}_{degree:03d}.png"
        Image.fromarray(encoded).save(path)
        results.append(
            dict(
                degrees=degree,
                light=light.tolist(),
                path=path.name,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                litFraction=round(float(lit.sum() / valid.sum()), 6),
            )
        )
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    options = ap.parse_args()
    base = options.out
    base.mkdir(parents=True, exist_ok=False)
    meta = dict(
        method="Linear-time exact Euclidean distance transform on procedural masks; inward positive.",
        input="standalone demonstration head, not the two native garment meshes",
        channels=(
            "Sample .r; clamp address, linear filtering, no sRGB. Lerp "
            "adjacent azimuths, degrees wrap at 360."
        ),
        maps={str(size): generate(base, size) for size in (512, 256)},
    )
    (base / "sdf.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print("EDT: 24 masks, 24/24 sign reconstruction checks")
