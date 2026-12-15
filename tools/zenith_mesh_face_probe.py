"""【模块职责】原脸独立冷验真实分图、24方向 SDF、原片段变形与故意越出脸部依赖的负对照。
【上游入口与下游输出】从明示清单读取四件已校验原件和原骨架；只输出复测指标，不导出脸部或贴图。
【线程模型与不变量】读取追加清单时仅用完整行；同名、符号链接、长度或散列分歧均拒绝。
【安全修改指南（供人类与轻量 AI 阅读）】禁止接管原生全身动画，把私有案例编进公开成品或放宽拒绝。
"""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.face_capture import FACE_BONE as BONE
from zenith.mesh.face_capture import FACE_CLIP, FACE_MESH, HEAD, capture_list
from zenith.mesh.face_charts import primary_pair
from zenith.mesh.face_rig import reconstruct, selected_tracks
from zenith.mesh.loose import calibrate, loose_motion, metadata, read_selected, selected_assets
from zenith.mesh.native import read_surface
from zenith.mesh.rig import mesh_at, posed
from zenith_mesh_face import face_tracks, lights
from zenith_mesh_oracle import rejects, require

FACE_MAPS = ("F_Lolita_Face_001.dds", "F_Lolita_Face_001_add.dds")
CONTROL = "F_Lolita_FastRun.anim"


def dds_metadata(blob):
    require(blob[:4] == b"DDS " and len(blob) >= 128, "DDS signature")
    header = struct.unpack_from("<31I", blob, 4)
    require(header[0] == 124 and header[18] == 32, "DDS header extent")
    return {"width": header[3], "height": header[2], "levels": header[6],
            "fourcc": blob[84:88].decode("ascii", errors="replace"), "length": len(blob),
            "scope": "original header only; channel semantics and artistic look unverified"}


def check_against_finite_clip(root, catalog, face_blob, bone):
    expected = loose_motion(root, catalog, "F_Lolita_Upper_001.Mesh", BONE, CONTROL)
    raw = read_selected(root, catalog[CONTROL], ".anim")
    partial = reconstruct(face_blob, bone, raw, HEAD)
    full_face = read_surface(face_blob)
    picked = [expected.bone_names.index(name) for name in partial.bone_names]
    matrices = float(np.max(np.abs(partial.skin - expected.skin[:, picked])))
    positions = []
    for index in range(len(partial.skin)):
        reference = posed(full_face, expected.skin[index])
        measured = mesh_at(partial, index)
        positions.append(float(np.max(np.abs(reference.positions - measured.positions))))
    error = max(positions)
    require(matrices <= 1e-7 and error <= 1e-7, "Partial rig disagrees with whole known-finite rig")
    return {"frames": len(partial.skin), "maxMatrixError": matrices, "maxPositionComponentError": error,
            "knownFiniteClipSha256": catalog[CONTROL]["sha256"]}


def expected_reject(function, phrase, *args):
    try:
        function(*args)
    except ValueError as failure:
        require(phrase in str(failure), "Negative control failed for another reason")
        return str(failure)
    raise AssertionError("Malformed face input accepted")


def main_case(options):
    ir, digests = capture_list(options.capture, (FACE_MESH, FACE_CLIP, *FACE_MAPS))
    root, catalog = selected_assets(options.selection)
    bone = read_selected(root, catalog[BONE], ".bone")
    calib = calibrate(options.reference)
    surface = read_surface(ir[FACE_MESH])
    motion = reconstruct(ir[FACE_MESH], bone, ir[FACE_CLIP], HEAD)
    drift = face_tracks(motion, HEAD)
    require(drift["maxRelativeSourceUnits"] > 1e-4, "No observed nonrigid face change")
    control = check_against_finite_clip(root, catalog, ir[FACE_MESH], bone)
    header = metadata(ir[FACE_CLIP])
    bad = [header["bone_table"].index("Weapon_RHBone")]
    rejection = expected_reject(selected_tracks, "actual face dependency", ir[FACE_CLIP], header, np.array(bad))
    partition, chart = primary_pair(surface)
    xyz = surface.positions[:, [1, 0, 2]]
    rejects(primary_pair, replace(surface, positions=xyz))
    original_uv = lights(surface, options.size)
    views = []
    for faces in partition:
        step = lights(replace(surface, faces=faces), options.size)
        require(step["finiteSignedFields"] == 24, "Some directions were not actually measured")
        require(step["pixels"] > original_uv["pixels"] * 8, "Chart split didn't resolve the overlap")
        views.append(step)
    head_slot = motion.source.bones.tolist().index(motion.bone_names.index(HEAD))
    textures = {name: dds_metadata(ir[name]) for name in FACE_MAPS}
    return {"pid": os.getpid(), "calibration": calib, "sourceSha256": dict(digests, bone=catalog[BONE]["sha256"]),
            "vertices": len(surface.positions), "triangles": len(surface.faces),
            "headWeightsAbovePoint85": int(np.count_nonzero(surface.weights[:, head_slot] > .85)),
            "posed": motion.report, "headRelative": drift, "uvUndivided": original_uv,
            "chartTopology": chart, "chartDirectional": views, "originalDds": textures,
            "rigParityControl": control,
            "negative": [rejection, "Wrong mirror plane refused"],
            "scope": "real mesh and face-only clip; analytical light on main UV charts; no visual parity"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "selection", "reference", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--size", type=int, choices=(32, 48, 64), default=48)
    options = parser.parse_args()
    evidence = main_case(options)
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, allow_nan=False)
        stream.write("\n")
    pixels = sum(row["pixelsCompared"] for row in evidence["chartDirectional"])
    print(evidence["pid"], evidence["posed"]["frames"], "frames;", pixels, "truth pixels across both charts;")


if __name__ == "__main__":
    main()
