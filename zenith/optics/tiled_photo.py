# 【模块职责】把工作台几何投影为有界 8K 诊断静帧，按块处理采样、可见性和 PNG 输出。
# 【上游入口与下游输出】离线工作台使用自有或已绑定的几何，输出新 PNG，既有图片不被覆盖。
# 【线程模型与不变量】逐块处理仍使用同一全局像素坐标；限制缓冲，边缘样本不随分块改变。
# 【安全修改指南】修改后核对三种网格和整图像素；Linux CPU 导出不等同 Windows 真机游戏摄影。
"""Export a bounded 8K diagnostic still from the offline geometry workbench, without a display."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import pack
import tempfile
import os
import zlib

import numpy as np

from zenith.mesh.analytic import sphere
from .dense_motion import BACKGROUND, coverage, diagnostic_color, project_points
from .studio_camera import project as studio_projection
from .studio_camera import project_aperture


RESOLUTION = (7680, 4320)
SAMPLES = 2
PNG = b"\x89PNG\x0d\x0a\x1a\x0a"


def original_scene(calibration):
    if not calibration:
        points, faces, _ = sphere(20, 44)
        return points, points, faces
    # Own deterministic slanted/overlapping surfaces in near, middle and far planes.
    # No archived mesh, game material, images or native game installation needed.
    rng = np.random.default_rng(407711)
    blocks = rng.uniform(-1, 1, (23, 3, 3))
    blocks[:, :, 2] *= .45
    edges = np.array([[[-.95, -.90, .66], [.85, -.79, .48], [-.70, .94, .54]],
                      [[.99, -.92, .41], [.84, .97, .82], [-.90, .77, .37]]])
    vertices = np.concatenate((blocks, edges)).reshape(-1, 3)
    return vertices, vertices, np.arange(len(vertices)).reshape(-1, 3)


def subject(recovery, frame, calibration):
    if recovery is None:
        if frame != 0:
            raise ValueError("The original sample has only frame zero")
        return original_scene(calibration)
    if calibration:
        raise ValueError("Choose an original calibration scene or an authorized motion, not both")
    motion, _ = recovery
    if len(motion.source.faces) > 20000 or len(motion.source.positions) > 12000:
        raise ValueError("Selected motion exceeds the supported offline preview")
    from zenith.mesh.rig import mesh_at

    surface = mesh_at(motion, frame)
    return motion.source.positions, surface.positions, surface.faces


def fitted(base, vertices, faces, width, height, *, reference=None, camera=None, aperture=None):
    if (len(base) == 0 or vertices.shape != base.shape or base.shape[1:] != (3,)
            or not np.isfinite(base).all() or not np.isfinite(vertices).all() or np.ptp(base).max() == 0):
        raise ValueError("Unfit photograph geometry")
    if not 1 <= len(faces) <= 20000 or np.min(faces) < 0 or np.max(faces) >= len(base):
        raise ValueError("Invalid photograph triangles")
    framing = base
    if reference is not None:
        if (reference.ndim != 2 or reference.shape[1] != 3 or not 1 <= len(reference) <= 12000
                or not np.isfinite(reference).all() or np.ptp(reference).max() == 0):
            raise ValueError("Invalid photograph framing reference")
        framing = reference
    if aperture is not None:
        if camera is None:
            raise ValueError("Thin-lens capture requires perspective studio controls")
        return checked_aperture(project_aperture(camera, aperture, framing, vertices, faces, width, height),
                                width, height)
    if camera is None:
        points = project_points(framing, vertices, (width, height), np.zeros(2))
        if not np.isfinite(points).all() or np.max(np.abs(points[:, :2])) > 20 * max(width, height):
            raise ValueError("Photograph projection outside supported bounds")
        return bounded(points[faces], width, height)
    triangles, labels = studio_projection(camera, framing, vertices, faces, width, height)
    return (*bounded(triangles, width, height), labels)


@dataclass(frozen=True)
class ApertureScenes:
    views: tuple


def checked_aperture(projected, width, height):
    scenes = tuple((*bounded(triangles, width, height), labels) for triangles, labels in projected)
    # 总预算覆盖全部孔径；每样本仍提供自己的深度缓冲，不能用一次遮挡结果代替。
    total = sum(int(np.prod(np.maximum(scene[2] - scene[1], 0), axis=1).sum()) for scene in scenes)
    if total > 12 * width * height:
        raise ValueError("Aperture sample set exceeds software raster budget")
    return ApertureScenes(scenes)


def bounded(triangles, width, height):
    low = np.maximum(np.floor(triangles[:, :, :2].min(axis=1)).astype(np.int64), 0)
    high = np.minimum(np.ceil(triangles[:, :, :2].max(axis=1)).astype(np.int64), [width, height])
    areas = np.prod(np.maximum(high - low, 0), axis=1)
    if int(areas.sum()) > 12 * width * height:
        raise ValueError("Photograph would exceed the software raster budget")
    return triangles, low, high


def draw_triangle(color, depth, points, index, box):
    x, y, right, top = box
    covered = coverage(points, right, top, (x, y))
    if covered is None:
        return
    gy, gx, mass = covered
    # Same arithmetic order independent of batch size and BLAS grouping.
    z = mass[:, 0] * points[0, 2] + mass[:, 1] * points[1, 2] + mass[:, 2] * points[2, 2]
    z = z.astype(np.float32)
    ly, lx = gy - y, gx - x
    wins = z < depth[ly, lx]
    ly, lx = ly[wins], lx[wins]
    depth[ly, lx] = z[wins]
    color[ly, lx] = diagnostic_color(index, mass[wins])


def tile_linear(scene, x, y, width, height):
    triangles, low, high = scene[:3]
    if len(scene) == 4:
        labels = scene[3]
    else:
        labels = np.arange(len(triangles))
    x, y, sw, sh = (v * SAMPLES for v in (x, y, width, height))
    right, top = x + sw, y + sh
    color = np.empty((sh, sw, 3), dtype=np.float32)
    color[:] = BACKGROUND
    depth = np.ones((sh, sw), dtype=np.float32)
    overlap = (low[:, 0] < right) & (low[:, 1] < top) & (high[:, 0] > x) & (high[:, 1] > y)
    for index in np.flatnonzero(overlap):
        draw_triangle(color, depth, triangles[index], labels[index], (x, y, right, top))
    # Each tile begins and ends on output-pixel boundaries; each 2x2 kernel belongs to
    # one output pixel, so no truncated kernels or cross-stripe edge renormalization.
    a, b, c, d = color[::2, ::2], color[::2, 1::2], color[1::2, ::2], color[1::2, 1::2]
    return (a + b + c + d) * .25


def tile(scene, x, y, width, height):
    if isinstance(scene, ApertureScenes):
        linear = np.zeros((height, width, 3), dtype=np.float32)
        for sample in scene.views:
            linear += tile_linear(sample, x, y, width, height)
        linear *= 1. / len(scene.views)
    else:
        linear = tile_linear(scene, x, y, width, height)
    return np.rint(np.clip(linear, 0, 1) * 255).astype(np.uint8)


def bands(scene, width, height, tile_width, band_height):
    for top in range(height, 0, -band_height):
        size = min(band_height, top)
        stripe = np.empty((size, width, 3), dtype=np.uint8)
        for x in range(0, width, tile_width):
            columns = min(tile_width, width - x)
            stripe[:, x:x + columns] = tile(scene, x, top - size, columns, size)[::-1]
        yield stripe


def chunk(out, name, body):
    out.write(pack("!I", len(body)))
    out.write(name)
    out.write(body)
    out.write(pack("!I", zlib.crc32(body, zlib.crc32(name))))


def png(out, width, height, stripes):
    encoder = zlib.compressobj(level=3)
    digest = sha256()
    out.write(PNG)
    chunk(out, b"IHDR", pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0))
    rows = 0
    for stripe in stripes:
        for row in stripe:
            raw = row.tobytes()
            digest.update(raw)
            body = encoder.compress(b"\0" + raw)
            if body:
                chunk(out, b"IDAT", body)
            rows += 1
    if rows != height:
        raise ValueError("Incomplete photograph")
    chunk(out, b"IDAT", encoder.flush())
    chunk(out, b"IEND", b"")
    return digest.hexdigest()


def export(target, geometry, tile_width, band_height, *, reference=None, camera=None, aperture=None):
    if not 32 <= tile_width <= 1024 or not 16 <= band_height <= 128:
        raise ValueError("Photograph tiles outside bounded layout")
    if target.suffix.casefold() != ".png" or target.exists() or target.is_symlink():
        raise ValueError("Choose a new .png file in an existing local directory")
    width, height = RESOLUTION
    scene = fitted(*geometry, width * SAMPLES, height * SAMPLES, reference=reference,
                   camera=camera, aperture=aperture)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temporary = Path(folder) / "still.png"
        with temporary.open("xb") as out:
            rendered = png(out, width, height, bands(scene, width, height, tile_width, band_height))
            out.flush()
            os.fsync(out.fileno())
        os.link(temporary, target)
    samples = len(scene.views) if isinstance(scene, ApertureScenes) else 1
    return {"width": width, "height": height, "subpixelGrid": [SAMPLES, SAMPLES], "apertureSamples": samples,
            "tileWidth": tile_width, "bandHeight": band_height, "rgbSha256": rendered,
            "scope": "offline diagnostic colors, not game materials or temporal effects"}


def calibration_cli():
    """Export the existing calibration scene without importing the HTTP workshop."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Write a new offscreen 8K calibration PNG.")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(export(args.destination, original_scene(True), 512, 96), sort_keys=True))


if __name__ == "__main__":
    calibration_cli()
