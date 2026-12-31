"""【模块职责】从当前授权归档选择清单校验 FE126 松散原件，识别双基准均已认证的原始动作字段。
【上游入口与下游输出】选择器提供 SHA-256；先用两套机主描述对账，再把同结构原件送入姿势和几何验证。
【线程模型与不变量】未达同骨架名称和拓扑的原件拒绝；不假设静止动作、未知数值或缺失骨骼。
【安全修改指南（供人类与轻量 AI 阅读）】每个新增标签先同机主描述对账，不把自读回写的描述当独立证明。
"""

import hashlib
import json
from pathlib import Path, PurePosixPath
import struct
import zipfile

import numpy as np
from p9_native_clip import animation, names, pose, skeleton, tree

from .native import MAX_FILE_BYTES, read_surface
from .rig import Motion, checked_member, descriptor, require

COUNTS = {"bone": 977004, "frame": 45797634, "start_looping": 9774227, "end_looping": 52981676,
          "after_stop": 50623191, "dyn_rot": 7986641, "dyn_pos": 33191686, "dyn_scale": 50985350}
STATIC = {"static_rot": 61737251, "static_pos": 22942296, "static_scale": 20275060}
CHANNELS = {"dyn_rot": 18854571, "dyn_pos": 36183766, "dyn_scale": 18177110,
            "static_rot": 10265881, "static_pos": 27595076, "static_scale": 25444520}
LAYOUTS = {"rot": (4, 3843412), "pos": (3, 21172607), "scale": (3, 2691661)}


def _tag_offset(tags, label):
    if label not in tags:
        raise ValueError("Missing required SB4 tag")
    return tags[label]


def _unpack(fmt, data, offset, limit=None):
    bound = len(data) if limit is None else min(limit, len(data))
    needed = struct.calcsize(fmt)
    require(offset >= 0 and offset + needed <= bound, "Binary unpack out of bounds")
    try:
        return struct.unpack_from(fmt, data, offset)
    except struct.error as exc:
        raise ValueError("Binary unpack failed") from exc


def _parse_tree(data, code):
    require(len(data) >= 8, "Truncated FE126 binary payload")
    try:
        return tree(data, code)
    except (struct.error, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Malformed FE126 SB4 tree") from exc


def _read_names(data, offsets):
    try:
        return names(data, offsets)
    except (struct.error, IndexError, UnicodeDecodeError, TypeError) as exc:
        raise ValueError("Malformed FE126 name table") from exc


def number(data, at, limit=None):
    return _unpack("<I", data, at, limit)[0]


def metadata(data):
    body = _parse_tree(data, 8246869)
    tags = {record.name_hash: record.vec_a[0] for record in body.entries if len(record.vec_a) == 1}
    require(len(tags) == len(body.entries) and len(tags) > 0, "Uncertain animation tag map")
    limit = number(data, 4)
    require(20 < limit <= len(data), "Animation payload limit out of bounds")
    require(min(tags.values()) >= 20 and max(tags.values()) < limit, "Animation tag out of main data")
    children = body.children
    require(len(children) >= 2 and len(children[1].entries) >= 1, "Missing animation bone table node")
    bone_table = _read_names(data, children[1].entries[0].vec_a)
    counts = {key: number(data, _tag_offset(tags, label), limit) for key, label in COUNTS.items()}
    frame_count, bone_count = counts["frame"], counts["bone"]
    valid_counts = 0 < frame_count <= 1000 and 0 < bone_count <= 512 and len(bone_table) == bone_count
    require(valid_counts, "Animation counts")
    version = number(data, 12, limit)
    require(version in (5, 6), "Uncalibrated animation payload form")
    nested = version == 6
    remap_at = _tag_offset(tags, 30362205)
    require(number(data, remap_at, limit) == bone_count * 4, "Wrong remap size")
    require(remap_at + 4 + bone_count * 4 <= limit, "Remap table out of main data")
    remap = np.frombuffer(data, dtype="<u4", count=bone_count, offset=remap_at + 4)
    fields = {}
    for key, tag in CHANNELS.items():
        fields[key] = field_metadata(data, key, _tag_offset(tags, tag), counts, nested, limit)
    if not nested:
        matching = all(number(data, _tag_offset(tags, tag), limit) == counts[key] for key, tag in STATIC.items())
        require(matching, "Static count disagreement")
    fps = _unpack("<f", data, _tag_offset(tags, 12444261), limit)[0]
    require(np.isfinite(fps) and 0 < fps <= 144, "Uncalibrated frame rate")
    play_mode = number(data, _tag_offset(tags, 8448793), limit)
    return {"counts": counts, "fps": fps, "play_mode": play_mode, "bone_table": bone_table,
            "remapping": remap.tolist(), "data": fields, "field2": limit, "hard_ok": True}


def field_metadata(data, key, offset, counts, nested, limit):
    require(len(data) >= 8 and 0 <= limit <= len(data), "Invalid animation stream bounds")
    width, tag = LAYOUTS[key.rsplit("_", 1)[1]]
    the_count = counts.get(key, counts["bone"] - counts["dyn_" + key.rsplit("_", 1)[1]])
    require(the_count >= 0, "More dynamic channels than bones")
    counts[key] = the_count
    all_values = the_count * counts["frame"] if key.startswith("dyn_") else the_count
    at = offset
    if nested:
        variant, zero_first, zero_second, declared = _unpack("<4I", data, offset, limit)
        proper_type = variant == tag and zero_first == zero_second == 0 and declared == all_values
        require(proper_type, "Unknown typed stream")
        at += 16
    size = number(data, at, limit)
    require(size == all_values * width * 4 and at + 4 + size <= limit, "Incorrect stream byte extent")
    return {"count": the_count, "bytes": size, "nested_count": all_values if nested else None,
            "variant_hash": tag}


def bone_metadata(data):
    structure = _parse_tree(data, 33094894)
    limit = number(data, 4)
    require(20 < limit <= len(data), "Skeleton payload limit out of bounds")
    require(len(structure.children) >= 3, "Incomplete skeleton SB4 structure")
    require(all(len(item.entries) >= 1 for item in structure.children[:3]), "Empty skeleton SB4 node")
    offsets = [item.entries[0].vec_a for item in structure.children[:3]]
    joints = _read_names(data, offsets[0])
    require(len(joints) > 0 and len(joints) == len(set(joints)) == len(offsets[1]) == len(offsets[2]),
            "Unresolved skeleton table")
    relations = [_unpack("<i", data, offset, limit)[0] for offset in offsets[2]]
    entries = [_unpack("<16f", data, offset + 12, limit) for offset in offsets[1]]
    affine = np.asarray(entries).reshape(-1, 4, 4)
    require(np.isfinite(affine).all() and np.allclose(affine[:, :, 3], [0, 0, 0, 1]), "Uncertain bind convention")
    require(not np.allclose(affine[:, 3], [0, 0, 0, 1]), "Unidentifiable identity-only bind convention")
    return {"bone_count": len(joints), "names": joints, "hierarchy": relations,
            "reference_matrices_row_major": [list(row) for row in entries]}


def calibrate(path):
    with zipfile.ZipFile(path, "r") as bundle:
        candidates = [n for n in bundle.namelist() if n.endswith("_owner_rig_descriptor.json")]
        require(len(candidates) == 2, "Both native encodings need independent source descriptions")
        proven = []
        for member in candidates:
            folder, doc, checksum = descriptor(bundle, member)
            bone = checked_member(bundle, folder, doc["source_files"]["bone"])
            motion = checked_member(bundle, folder, doc["source_files"]["anim"])
            meta = metadata(motion)
            truth = doc["animation"]["parsed_anim"]
            for key in ("counts", "fps", "play_mode", "bone_table", "remapping", "field2"):
                require(meta[key] == truth[key], "Reported animation layout disagrees")
            for channel, row in meta["data"].items():
                require(all(truth["data"][channel][key] == value for key, value in row.items()), "Stream layout")
            rows = bone_metadata(bone)
            require(all(rows[key] == doc["skeleton"][key] for key in ("bone_count", "names", "hierarchy")),
                    "Independent skeleton directory disagrees")
            oracle = doc["skeleton"]["reference_matrices_row_major"]
            difference = np.max(abs(np.asarray(rows["reference_matrices_row_major"]) - np.asarray(oracle)))
            require(difference < 1e-6, "Independent matrix reference disagrees")
            proven.append({"descriptorSha256": checksum, "versionField": number(motion, 12),
                           "bindFloatMaxDifference": float(difference)})
        require({item["versionField"] for item in proven} == {5, 6}, "Both animation forms weren't checked")
        return proven


def selected_assets(selection):
    folder = selection.resolve(strict=True).parent
    require(selection.name == "selection.jsonl" and selection.stat().st_size <= 128 * 1024 * 1024,
            "Provide the authorized archive selection manifest")
    result = {}
    with selection.open(encoding="utf-8") as stream:
        for row in stream:
            entry = json.loads(row)
            if entry["kind"] == "motion":
                key = PurePosixPath(entry["source"]).name
                if key not in result:
                    result[key] = entry
                else:
                    result[key] = None
    return folder, result


def read_selected(folder, entry, suffix):
    target = folder / entry["local"]
    require(target.resolve(strict=True) == target and target.parent == folder / "motion", "Unsafe selection path")
    require(target.name == entry["sha256"] + suffix and 0 < target.stat().st_size <= MAX_FILE_BYTES,
            "Unexpected selected source size or identity")
    data = target.read_bytes()
    require(hashlib.sha256(data).hexdigest() == entry["sha256"], "Authorized source digest mismatch")
    return data


def loose_motion(folder, entries, mesh_name, bone_name, clip_name):
    for key in (mesh_name, bone_name, clip_name):
        require(entries.get(key) is not None, "Missing or ambiguous selected original")
    mesh_blob = read_selected(folder, entries[mesh_name], ".mesh")
    skeleton_blob = read_selected(folder, entries[bone_name], ".bone")
    clip_blob = read_selected(folder, entries[clip_name], ".anim")
    source = read_surface(mesh_blob)
    spine = bone_metadata(skeleton_blob)
    clip = metadata(clip_blob)
    require(spine["names"] == clip["bone_table"], "Clip does not match the selected bone table")
    try:
        bones, parents, inverse, report = skeleton(skeleton_blob, spine, clip_blob)
        arrays, masks, tracks = animation(clip_blob, clip, bones)
    except (struct.error, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Invalid native skeleton or animation payload") from exc
    transforms = pose(parents, *arrays) @ inverse
    valid_bind = source.has_skin and source.bones.max() < len(bones) and np.isfinite(transforms).all()
    require(valid_bind, "Invalid source bind")
    report.update({"frames": len(transforms), "fps": clip["fps"], "boundBones": len(source.bones),
                   "animatedVectors": len(tracks), "dynamicTrackKeys": [int(sum(mask)) for mask in masks],
                   "scope": "Read-only original files, calibrated same-format offline LBS reconstruction",
                   "sourceSha256": {"mesh": entries[mesh_name]["sha256"], "bone": entries[bone_name]["sha256"],
                                    "clip": entries[clip_name]["sha256"]}})
    return Motion(source, transforms, tuple(spine["names"]), clip["fps"], report)
