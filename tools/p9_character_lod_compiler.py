#!/usr/bin/env python3
"""Compile owner-supplied native rigs to animated glTF 2.0 LOD previews.

Meters and seconds are used throughout. QEM operates on the rest surface;
GLB validation covers framing, attribute layout and animation channels.
Surface error is symmetric and area-aware, not blended with clip metrics.
Native files are read-only; output must be a new directory.
"""

import argparse
import hashlib
import json
import shutil
import struct
from pathlib import Path
from time import perf_counter

import numpy as np
from p6_skeleton_anim_engine import audit, require, write_glb
from p9_native_clip import compression, read
from p9_qem import QEM
from p9_smooth_normal_baker import bake
from p10_assets_surface import directed, symmetric_surface_error
from scipy.spatial.transform import Rotation

LOD_RATIOS = (1.0, 0.50, 0.25, 0.12)


def save(path, data):
    encoded = json.dumps(data, allow_nan=False, indent=2, ensure_ascii=False)
    path.write_text(encoded + "\n", encoding="utf-8")


def multiply_quaternions(left, right):
    left_vector = left[..., :3]
    left_scalar = left[..., 3:4]
    right_vector = right[..., :3]
    right_scalar = right[..., 3:4]
    vector = np.cross(left_vector, right_vector) + left_scalar * right_vector + left_vector * right_scalar
    scalar = left_scalar * right_scalar - np.sum(left_vector * right_vector, axis=-1, keepdims=True)
    return np.concatenate((vector, scalar), axis=-1)


def rigid_parts(matrices):
    # Both blend methods use the same polar rotation; dual quaternions cannot represent scale.
    left, singular_values, right = np.linalg.svd(matrices[:, :, :3, :3])
    rotations = left @ right
    translations = matrices[:, :, :3, 3]
    quaternions = Rotation.from_matrix(rotations.reshape(-1, 3, 3)).as_quat()
    return rotations, translations, quaternions.reshape(len(matrices), -1, 4), singular_values


def dual_blend(quaternions, translations, joint_ids, weights):
    pure_translations = np.concatenate((translations, np.zeros_like(quaternions[:, :, :1])), axis=-1)
    dual = multiply_quaternions(pure_translations, quaternions) * 0.5
    selected = quaternions[:, joint_ids]
    alignment = np.sum(selected * selected[:, :, :1], axis=3, keepdims=True)
    sign = np.where(alignment < 0, -1.0, 1.0)
    real_blend = (selected * weights * sign).sum(axis=2)
    norm = np.linalg.norm(real_blend, axis=-1, keepdims=True)
    real = real_blend / norm
    imaginary = (dual[:, joint_ids] * weights * sign).sum(axis=2) / norm
    # Remove the component parallel to the real quaternion to make the blend unit dual.
    imaginary -= real * np.sum(real * imaginary, axis=-1, keepdims=True)
    matrices = Rotation.from_quat(real.reshape(-1, 4)).as_matrix().reshape(len(quaternions), -1, 3, 3)
    inverse = real * [-1, -1, -1, 1]
    offsets = 2 * multiply_quaternions(imaginary, inverse)[:, :, :3]
    return matrices, offsets


def deformation(mesh, matrices):
    positions, _, _, bone_weights = mesh
    rotations, translations, quaternions, singular_values = rigid_parts(matrices)
    joint_ids = np.argsort(-bone_weights, axis=1, kind="stable")[:, :4]
    chosen_weights = np.take_along_axis(bone_weights, joint_ids, axis=1)[None, :, :, None]
    dual_matrices, dual_offsets = dual_blend(quaternions, translations, joint_ids, chosen_weights)
    linear_matrices = (rotations[:, joint_ids] * chosen_weights[..., None]).sum(axis=2)
    linear_offsets = (translations[:, joint_ids] * chosen_weights).sum(axis=2)
    linear_positions = (linear_matrices @ positions[None, :, :, None])[..., 0] + linear_offsets
    dual_positions = (dual_matrices @ positions[None, :, :, None])[..., 0] + dual_offsets
    difference = np.linalg.norm(dual_positions - linear_positions, axis=2)
    return {
        "metric": "Per-vertex local deformation determinant, frozen weights; not a closed body volume.",
        "samples": int(difference.size),
        "lbsMinDet": float(np.min(np.linalg.det(linear_matrices))),
        "dqsMinDet": float(np.min(np.linalg.det(dual_matrices))),
        "maxDistanceMm": float(1000 * difference.max()),
        "worstFrame": int(difference.max(axis=1).argmax()),
        "maxRemovedScale": float(np.max(np.abs(singular_values - 1))),
    }


def torso_tube(positions):
    center = positions.mean(axis=0)
    _, basis = np.linalg.eigh(np.cov(positions.T))
    # Use the torso-aligned principal axis, not the wider shoulder axis.
    axis = basis[:, np.argmax(np.abs(basis[1, :]))]
    projection = (positions - center) @ axis
    lower, upper = np.percentile(projection, [12, 88])
    line = center + np.clip(projection, lower, upper)[:, None] * axis
    radius = float(np.percentile(np.linalg.norm(positions - line, axis=1), 85))
    if not 0.005 <= radius <= 0.42:
        return None
    return [*map(float, center + lower * axis), *map(float, center + upper * axis), radius]


def cage(positions, weights, bones):
    tubes = {}
    for index, bone in enumerate(bones):
        name = bone["name"]
        if "spine" not in name.casefold():
            continue
        visible = weights[:, index] > 0.08
        if visible.sum() < 8:
            continue
        tube = torso_tube(positions[visible])
        if tube is not None:
            tubes[name] = tube
    require(tubes, "no supported torso points")
    return {
        "units": "m",
        "scope": "PCA from supplied upper mesh only",
        "joints": list(tubes),
        "tubes": list(tubes.values()),
    }


def primitive(mesh):
    positions, faces, texture_uv, bone_weights = mesh
    normals, outline, stats = bake(positions, faces)
    palette = np.flatnonzero(bone_weights.max(axis=0) > 0)
    weights = bone_weights[:, palette]
    require(4 <= len(palette) <= 70, "native palette")
    indices = np.argsort(-weights, axis=1, kind="stable")[:, :4]
    values = np.take_along_axis(weights, indices, axis=1)
    error = np.max(np.abs(values.astype("f").sum(axis=1) - 1))
    require(error < 1e-5 and len(texture_uv) == len(positions), "attribute mismatch")
    attributes = {
        "positions": positions.tolist(),
        "normals": normals.tolist(),
        "indices": faces.ravel().tolist(),
        "uv": texture_uv.tolist(),
        "smooth": outline.tolist(),
        "weights": values.tolist(),
        "joints": indices.tolist(),
        "palette": palette.tolist(),
    }
    return attributes, {"weightError": float(error), "outline": stats}


def inspect(path):
    raw = path.read_bytes()
    magic, version, total, json_size, json_type = struct.unpack_from("<4s4I", raw)
    header_ok = magic == b"glTF" and version == 2 and total == len(raw) and json_type == 0x4E4F534A
    require(header_ok, "invalid GLB header")
    document = json.loads(raw[20 : 20 + json_size])
    size, binary_type = struct.unpack_from("<II", raw, 20 + json_size)
    require(binary_type == 0x004E4942 and size == len(raw) - 28 - json_size, "binary sizing")
    aligned = all(
        view["byteOffset"] % 4 == 0 and view["byteOffset"] + view["byteLength"] <= size
        for view in document["bufferViews"]
    )
    require(aligned, "offset")
    require(
        len(document["animations"][0]["channels"]) == 3 * len(document["skins"][0]["joints"]), "channels"
    )
    attributes = document["meshes"][0]["primitives"][0]["attributes"]
    require({"_SMOOTH_NORMAL", "TEXCOORD_0"} <= attributes.keys(), "attributes")
    return hashlib.sha256(raw).hexdigest()


def record_surface_error(info, source, lod, span):
    start = perf_counter()
    # Measure the same quantized positions the independent GLB reader actually consumes.
    exported = lod[0].astype(np.float32).astype(float), lod[1]
    result = symmetric_surface_error(source, exported)
    info["surfaceErrorMeters"] = result
    info["surfaceMeterSeconds"] = perf_counter() - start
    info["normalizedHausdorffLower"] = result["hausdorff"]["lower"] / span
    info["normalizedHausdorffUpper"] = result["hausdorff"]["upper"] / span
    forward, first_count = directed(source, exported)
    reverse, second_count = directed(exported, source)
    # Retain old report keys for the Phase 9 viewer and verifier, with their original meaning.
    info.update(sampleCount=first_count + second_count, sampledHausdorff=max(forward, reverse) / span)


def produce_lod(simplifier, mesh, document, name, level, ratio, output):
    start = perf_counter()
    lod, info = simplifier.reduce(round(len(mesh[1]) * ratio))
    info["qemSeconds"] = perf_counter() - start
    if level != 0:
        record_surface_error(info, mesh, lod, simplifier.span)
    attributes, extra = primitive(lod)
    fixed, _, _ = audit(dict(document, primitives=[attributes]))
    target = output / f"{name}_LOD{level}.glb"
    write_glb(fixed, target)
    info.update(sha256=inspect(target), ratio=info["triangles"] / len(mesh[1]), **extra)
    if level == 0:
        shutil.copyfile(target, output / f"{name}.glb")
    return info


def build(folder, output):
    document, mesh, skin, codec, report = read(folder)
    name = report["clip"]
    output.mkdir(parents=True, exist_ok=False)
    report["deformation"] = deformation(mesh, skin)
    report["codec"] = compression(*codec, output / f"{folder.name}.kq48")
    save(output / "cage.json", cage(mesh[0], mesh[3], document["bones"]))
    simplifier = QEM(mesh)
    report["lods"] = []
    for level, ratio in enumerate(LOD_RATIOS):
        info = produce_lod(simplifier, mesh, document, name, level, ratio, output)
        report["lods"].append(info)
        print(
            folder.name,
            level,
            info["triangles"],
            info.get("sampledHausdorff"),
            info["pairedUV"],
            flush=True,
        )
    report["note"] = (
        "Original upper-garment geometry (no head or full body). Chart and seam-lift topology are separate. "
        "Phase 9 sample statistic retained; Phase 10 encloses the continuous symmetric error in meters."
    )
    save(output / "rig-audit.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    for role in ("M_Warrior", "F_Rogue"):
        build(args.source / role, args.out / role)


if __name__ == "__main__":
    main()
