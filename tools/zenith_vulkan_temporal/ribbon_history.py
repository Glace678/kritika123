"""【模块职责】用原生刀光扫掠和真实纹理测量连续历史拖影。
【上游入口与下游输出】启动器传入冻结源码及现编工具，输出无损测量区和摘要。
【线程模型与不变量】每个工况独占进程，只使用上次真实读回，不跨工况共享历史。
【安全修改指南】只验证首方软件场景，不以静止输入或清零历史冒充原版实机。
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from zipfile import ZIP_LZMA, ZipFile

import numpy as np

WIDTH = 80
HEIGHT = 52
STARTS = (6, 10, 14, 18, 22, 26, 30)
PLANES = ("currentColor", "oldColor", "velocity", "currentDepth", "oldDepth")
V3 = ctypes.c_double * 3


class Sample(ctypes.Structure):
    _fields_ = [("center", V3), ("tangent", V3), ("normal", V3), ("left", V3),
                ("right", V3), ("time", ctypes.c_double), ("distance", ctypes.c_double)]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def samples(library, case):
    lib = ctypes.CDLL(str(library))
    call = lib.kpu_ribbon_keys
    call.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_uint32,
                     ctypes.POINTER(ctypes.c_double), ctypes.c_uint32, ctypes.c_uint32,
                     ctypes.c_double, ctypes.POINTER(Sample), ctypes.c_uint32]
    call.restype = ctypes.c_int
    i = np.linspace(0, 1, 9)
    vertices = np.column_stack((1.55 * i - .78, .22 * np.sin(i * 5.5 + case * .52),
                               .28 + .07 * np.sin(i * 4.3 - case * .6)))
    raw = (ctypes.c_double * 27)(*vertices.ravel())
    up = V3(.06 * case, .96, .3 + .04 * case)
    result = (Sample * 33)()
    if not call(raw, 9, up, 240, 60, .064 + .007 * case, result, len(result)):
        raise ValueError("native ribbon failed")
    points = np.asarray([[tuple(row.left), tuple(row.right)] for row in result], dtype=np.float64)
    return vertices, points


def camera(points):
    coords = np.asarray(points)
    z = 1.15 + coords[..., 2]
    return np.stack((WIDTH * .5 + 57 * coords[..., 0] / z,
                     HEIGHT * .5 + 49 * coords[..., 1] / z,
                     .42 + .25 * coords[..., 2]), axis=-1)


def background(case):
    y, x = np.indices((HEIGHT, WIDTH))
    extra = (.024 * np.sin(x * .42 + case)) * np.cos(y * .29)
    image = np.stack((.075 + x * .001 + extra, .125 + y * .001 - extra,
                      .18 + (x + y) * .0004 + extra), axis=2).astype("f4")
    depth = np.full((HEIGHT, WIDTH), .82, dtype="f4")
    wall = (x > WIDTH * .69) & (x < WIDTH * .76) & (y < HEIGHT * .63)
    image[wall] *= .63
    depth[wall] = .40
    return image, depth


def triangle(image, depth, motion, matte, dest, prev, emissive):
    ys, xs = np.indices(depth.shape)
    samples = np.stack((xs + .5, ys + .5), axis=-1)
    first = dest[1, :2] - dest[0, :2]
    second = dest[2, :2] - dest[0, :2]
    mat = np.stack((first, second), axis=-1)
    if abs(np.linalg.det(mat)) < 1e-10:
        return
    uv = (samples - dest[0, :2]) @ np.linalg.inv(mat).T
    weight = np.stack((1 - uv.sum(axis=-1), uv[..., 0], uv[..., 1]), axis=-1)
    local_depth = weight @ dest[:, 2]
    selected = np.all(weight >= -1e-9, axis=-1) & (local_depth < depth)
    depth[selected] = local_depth[selected]
    image[selected] = emissive
    motion[selected, :2] = (samples - weight @ prev[:, :2])[selected]
    matte[selected] = True


def raster(points, end, old, case):
    pixels = camera(points)
    shift = end - old
    image, depth = background(case)
    motion = np.zeros((HEIGHT, WIDTH, 4), dtype="f4")
    motion[:, :, 3] = 1
    matte = np.zeros(depth.shape, dtype=np.bool_)
    colors = ([9, .54, .12], [.17, 7.8, 1.44], [.4, .96, 11.2])
    for index in range(end - 4, end):
        current = pixels[[index, index + 1]].reshape(4, 3)
        previous = pixels[[index - shift, index + 1 - shift]].reshape(4, 3)
        brightness = .75 + .25 * (index - end + 4) / 3
        for entries in ([0, 1, 2], [2, 1, 3]):
            triangle(image, depth, motion, matte, current[entries], previous[entries],
                     np.asarray(colors[case]) * brightness)
    if shift == 0:
        motion[:, :, :2] = 0
    return image, depth, motion, matte


def needs_cold_start(tick, previous_shape, current_shape):
    return tick == 0 or previous_shape != current_shape


def validated_history(frame, label):
    if not np.isfinite(frame).all():
        raise ValueError(f"non-finite output ({label})")
    return frame[:, :, :3].copy()


def vulkan(base, work, api, scene, mode, cut=False):
    cut = bool(cut) or mode == "current-only"
    distance = 1 if mode in ("no-depth", "neither") else .03
    module = "unclipped" if mode in ("no-ray", "neither") else "current"
    height, width = scene[1].shape[:2]
    params = struct.pack("<5fI8x", width, height, 8, distance, .9, int(cut))
    textures = api.inputs(scene)
    source = work / "planes"
    target = work / "raster"
    source.write_bytes(b"".join(textures[key].tobytes() for key in PLANES) + params)
    completed = subprocess.run([base / "draw", str(width), str(height), base / "quad.spv",
                                base / (module + ".spv"), source, target], check=True,
                               capture_output=True, text=True, timeout=20)
    image = np.frombuffer(target.read_bytes(), dtype="<f4").reshape(height, width, 4)
    if not np.isfinite(image).all():
        raise ValueError("non-finite output")
    return image, completed.stderr.strip()


def measure(outputs, frames, ref, duration):
    last = np.zeros((HEIGHT, WIDTH), dtype=np.bool_)
    recently = last.copy()
    previous_contrast = np.zeros((HEIGHT, WIDTH), dtype=np.float64)
    local_peak = {name: 0.0 for name in outputs}
    residual = {}
    per_frame = []
    scale = float(np.max(np.abs(frames[:, :, :, :3] - ref[:, :, :3])))
    for tick, frame in enumerate(frames):
        mask = frame[:, :, 7] != 0
        vacated = last & ~mask
        exposed = recently & ~mask
        row = {"v": int(vacated.sum()), "old": int(exposed.sum())}
        for name, series in outputs.items():
            output = series[tick]
            delta = np.abs(output[:, :, :3] - ref[:, :, :3])
            peak = float(delta[exposed].max(initial=0) / scale)
            local_error = delta.max(axis=2)[exposed] / previous_contrast[exposed]
            local_peak[name] = max(local_peak[name], float(local_error.max(initial=0)))
            just_peak = float(delta[vacated].max(initial=0) / scale)
            row[name] = {"maxRecentlyVacated": peak, "maxJustVacated": just_peak}
            residual[name] = max(residual.get(name, 0), peak)
        per_frame.append(row)
        contrast = np.abs(frame[:, :, :3] - ref[:, :, :3]).max(axis=2)
        previous_contrast[mask] = np.maximum(previous_contrast[mask], contrast[mask])
        recently |= mask
        last = mask
    if max(row["v"] for row in per_frame) < 12:
        raise ValueError("no nontrivial vacated surfaces")
    pixels = np.linalg.norm(frames[:, :, :, 4:6], axis=-1)
    if float(pixels.max()) < 8 or duration <= 0:
        raise ValueError("no rapid sweep")
    return {"basis": scale, "worst": residual, "local_worst": local_peak, "frames": per_frame,
            "peakForegroundMotion": float(pixels.max()), "seconds": duration}


def capture(client, base, sub, report, points, case):
    sys.path.insert(0, str(client))
    from zenith.optics import contracts, egl32, temporal_reference as api

    for imported in (contracts, egl32, api):
        if not Path(imported.__file__).resolve().is_relative_to(client):
            raise ValueError("not frozen tree")
    modes = ("current", "current-only", "no-depth", "no-ray", "neither")
    frames = []
    outputs = {mode: [] for mode in (*modes, "gles")}
    backdrop, backz = background(case)
    histories = {}
    oldz = None
    old = STARTS[0]
    prev_shape = None
    with tempfile.TemporaryDirectory(dir=sub) as path, egl32.Context() as ctx:
        work = Path(path)
        report["gles_device"] = ctx.renderer
        for tick, index in enumerate(STARTS):
            present, depth, motion, mask = raster(points, index, old, case)
            cold_start = needs_cold_start(tick, prev_shape, present.shape[:2])
            if cold_start:
                histories = {key: np.zeros_like(present) for key in outputs}
                oldz = np.zeros_like(depth)
            frame = np.concatenate((present, depth[..., None], motion[:, :, :3], mask[..., None]), axis=2)
            frames.append(frame)
            for mode in modes:
                scene = histories[mode], present, motion, depth, oldz, None
                out, device = vulkan(base, work, api, scene, mode, cut=cold_start)
                outputs[mode].append(out)
                histories[mode] = validated_history(out, mode)
                report["vulkan_device"] = device
            gles_motion = motion.copy() if cold_start else motion
            if cold_start:
                gles_motion[:, :, 3] = 0.0
            scene = histories["gles"], present, gles_motion, depth, oldz, None
            output, _ = ctx.draw(contracts.VERTEX_ES, api.shader(),
                                 api.inputs(scene), WIDTH, HEIGHT, 1, 3)
            actual = output[:, :, 0, :]
            outputs["gles"].append(actual)
            histories["gles"] = validated_history(actual, "gles")
            oldz = depth
            old = index
            prev_shape = present.shape[:2]
    screens = {name: np.stack(value) for name, value in outputs.items()}
    background_frame = np.concatenate((backdrop, backz[..., None]), axis=2)
    return np.stack(frames), screens, background_frame


def run(client, base, destination, case):
    report = {"pid": os.getpid(), "case": case, "client": str(client), "start_ns": time.monotonic_ns()}
    sub = destination / ("fixed-case-" + str(case))
    sub.mkdir()
    keyframes, points = samples(base / "motion.so", case)
    inputs, outputs, ref = capture(client, base, sub, report, points, case)
    identity = np.max(np.abs(outputs["current-only"][:, :, :, :3] - inputs[:, :, :, :3]))
    if identity != 0 or np.any(outputs["current-only"][:, :, :, 3] != 0):
        raise ValueError("current-only incorrect")
    report.update(measure(outputs, inputs, ref, (STARTS[-1] - STARTS[0]) / 240))
    report["cpu_gbuffer_sha256"] = hashlib.sha256(inputs.tobytes()).hexdigest()
    report["cross_backend_max_abs"] = float(np.max(np.abs(outputs["current"] - outputs["gles"])))
    names = ("current.spv", "quad.spv", "motion.so", "unclipped.spv", "draw")
    report["build"] = {name: sha(base / name) for name in names}
    report["build"]["ribbon_history.py"] = sha(Path(__file__))
    report["full_frame_hashes"] = {name: hashlib.sha256(raw.tobytes()).hexdigest()
                                   for name, raw in outputs.items()}
    report["first_motion_max"] = float(np.linalg.norm(inputs[0, :, :, 4:6], axis=-1).max())
    if report["first_motion_max"] != 0:
        raise ValueError("non-zero initial motion")
    report["source"] = {name: sha(client / name) for name in (
        "zenith/optics/optics_math.hlsl", "zenith/optics/temporal_math.hlsl",
        "zenith/optics/temporal_pixels.hlsl", "zenith/optics/temporal_reference.py",
        "zenith/optics/contracts.py", "zenith/optics/egl32.py", "tools/zenith_vulkan_temporal/draw.cpp",
        "tools/zenith_vulkan_temporal/p18_pass_timer.hpp",
        "tools/zenith_vulkan_temporal/fullscreen.hlsl", "engine_physics_next/zenith_bridge.h",
        "zenith/physics/vectors.hpp", "zenith/physics/motion_math.hpp",
        "engine_physics_next/zenith_motion.cpp", "zenith/physics/ribbon.hpp")}
    report["end_ns"] = time.monotonic_ns()
    out = sub / "raw.npz"
    region = np.any(inputs[..., 7] != 0, axis=0)
    with ZipFile(out, "x", compression=ZIP_LZMA) as bundle:
        members = dict(region=region, input=inputs[:, region], ref=ref[region],
                       control_keys=keyframes, native_ribbon=points)
        members.update({name: raw[:, region] for name, raw in outputs.items()})
        for name, array in members.items():
            with bundle.open(name + ".npy", "w") as stream:
                np.lib.format.write_array(stream, array, allow_pickle=False)
    report["region_pixels"] = int(region.sum())
    report["raw_sha256"] = sha(out)
    (sub / "receipt.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(report["case"], report["pid"], report["vulkan_device"], report["worst"],
          "local", report["local_worst"], report["cross_backend_max_abs"],
          "motion", report["peakForegroundMotion"], "raw", out.stat().st_size)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(),
        Path(sys.argv[3]).resolve(), int(sys.argv[4]))
