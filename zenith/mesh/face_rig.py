"""【模块职责】只对指定面部 UV 网格的真实骨骼依赖闭包重建原始动作，不修复其它部位。
【上游入口与下游输出】网格、骨骼和同系动作已校验 SHA；输出非商业分发用途的离线姿态与依赖摘要。
【线程模型与不变量】标签必须保持原序，缺失标签只能是未引用叶；实际所需轨道任意 NaN 即拒绝。
【安全修改指南（供人类与轻量 AI 阅读）】绝不写回或用零、身份矩阵、上一帧替代缺失的原始轨道。
"""

from dataclasses import replace
import struct

import numpy as np
from p9_native_clip import names as binary_names
from p9_native_clip import pose, quantized_bind, tree

from .loose import CHANNELS, LAYOUTS, bone_metadata, metadata
from .native import read_surface
from .rig import Motion, require


def label_projection(spine, clip, source_bones):
    names = spine["names"]
    target = clip["bone_table"]
    wanted = set(target)
    require(len(wanted) == len(target), "Duplicate source clip labels")
    ordered = [index for index, name in enumerate(names) if name in wanted]
    require([names[index] for index in ordered] == target, "Clip labels are not an exact ordered subset")
    crosswalk = {original: clip_index for clip_index, original in enumerate(ordered)}
    parents = spine["hierarchy"]
    require(all(-1 <= parent < index for index, parent in enumerate(parents)), "Unsupported source hierarchy")
    missing = set(range(len(names))) - crosswalk.keys()
    require(missing.isdisjoint(parents), "Missing non-leaf or used bone")
    require(
        all(0 <= int(bone) < len(names) and int(bone) in crosswalk for bone in source_bones),
        "Unbound mesh bone index",
    )
    old_parents = np.asarray(parents)[ordered]
    clip_parents = np.asarray([crosswalk[parent] if parent >= 0 else -1 for parent in old_parents])
    return ordered, crosswalk, clip_parents, sorted(missing)


def ancestors(roots, parents):
    closure = set(int(node) for node in roots)
    for root in list(closure):
        visited = set()
        cursor = int(root)
        while cursor != -1:
            require(0 <= cursor < len(parents) and cursor not in visited, "Cyclic or unbound source dependency")
            visited.add(cursor)
            cursor = int(parents[cursor])
        closure.update(visited)
    return np.asarray(sorted(closure), dtype=np.intp)


def _parse_tree(blob, code):
    require(len(blob) >= 8, "Truncated FE126 binary payload")
    try:
        return tree(blob, code)
    except (struct.error, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Malformed FE126 SB4 tree") from exc


def linked_parents(blob, labels, parents):
    root = _parse_tree(blob, 8246869)
    require(len(root.children) >= 3, "Missing animation attachment node")
    links = root.children[2].children
    require(len(links) == len(labels), "Source attachment count")
    linked = parents.copy()
    ignored = []
    known = []
    for index, node in enumerate(links):
        if not node.children:
            continue
        target = link_target(blob, node, int(parents[index]))
        if target not in labels:
            ignored.append(index)
        else:
            linked[index] = labels.index(target)
            known.append(index)
    return linked, ignored, known


def link_target(blob, node, original_parent):
    if original_parent != -1 or len(node.children) != 1 or len(node.children[0].entries) != 2:
        return None
    frame, target = node.children[0].entries
    if frame.name_hash != 11938137 or target.name_hash != 481004 or len(frame.vec_a) != 1:
        return None
    if len(target.vec_a) != 1 or frame.vec_a[0] + 4 > len(blob):
        return None
    if struct.unpack_from("<I", blob, frame.vec_a[0])[0] != 0:
        return None
    try:
        resolved = binary_names(blob, target.vec_a)
    except (struct.error, IndexError, UnicodeDecodeError, TypeError) as exc:
        raise ValueError("Malformed attachment target name") from exc
    return resolved[0] if resolved else None


def raw_stream(blob, header, info, key, storage, slots):
    field = header["data"][key]
    tag = CHANNELS[key]
    require(tag in info, "Missing required SB4 tag")
    start = info[tag] + 4 + (16 if field["nested_count"] is not None else 0)
    frame_count = header["counts"]["frame"] if storage else 1
    width = LAYOUTS[key.rsplit("_", 1)[1]][0]
    raw = np.frombuffer(blob, dtype="<f4", offset=start, count=field["bytes"] // 4)
    rows = raw.reshape(frame_count, field["count"], width)
    global_ids = slots[(slots >= 512) == storage] & 511
    addresses = np.arange(field["count"])
    require(np.array_equal(np.sort(global_ids), addresses), "Source slots are not bijective")
    return rows


def selected_tracks(blob, header, subset):
    header_tree = _parse_tree(blob, 8246869)
    require(all(len(entry.vec_a) >= 1 for entry in header_tree.entries), "Empty animation header entry")
    offsets = {entry.name_hash: entry.vec_a[0] for entry in header_tree.entries}
    remap = np.asarray(header["remapping"])
    arrays = []
    off_cut = []
    for channel, shift in (("rot", 10), ("pos", 20), ("scale", 0)):
        all_slots = (remap >> shift) & 1023
        result, outside = selected_channel(blob, header, offsets, channel, all_slots, subset)
        arrays.append(result)
        off_cut.extend(outside)
    return arrays, off_cut


def selected_channel(blob, header, offsets, channel, all_slots, subset):
    complete = np.empty((header["counts"]["frame"], len(subset), LAYOUTS[channel][0]), dtype=np.float64)
    slots = all_slots[subset]
    off_cut = []
    for storage, prefix in ((False, "static_"), (True, "dyn_")):
        rows = raw_stream(blob, header, offsets, prefix + channel, storage, all_slots)
        selected = (slots >= 512) == storage
        values = rows[:, slots[selected] & 511]
        require(np.isfinite(values).all(), "Nonfinite key inside actual face dependency: " + prefix + channel)
        complete[:, selected] = values
        outside = nonfinite_locations(rows, header["bone_table"], all_slots, storage, prefix + channel)
        off_cut.extend(outside)
    if channel == "rot":
        norms = np.linalg.norm(complete, axis=-1, keepdims=True)
        require(np.max(np.abs(norms - 1.0)) < 1e-4, "Non-unit original quaternion in face dependency")
        complete /= norms
    return complete, off_cut


def nonfinite_locations(table, names, slots, storage, key):
    labels = np.asarray(names)
    active = (slots >= 512) == storage
    slots_by_name = slots[active] & 511
    disturbed = table[:, slots_by_name]
    bad = ~np.isfinite(disturbed)
    notes = []
    for index in np.flatnonzero(bad.any(axis=(0, 2))):
        bits = disturbed[:, index, :][bad[:, index, :]].view("<u4")
        notes.append({"bone": str(labels[active][index]), "stream": key, "components": len(bits),
                      "ieee754": [f"0x{int(value):08x}" for value in np.unique(bits)]})
    return notes


def project_pose(bone_blob, clip_blob, spine, clip, source, focus):
    ordered, crosswalk, parents, missing = label_projection(spine, clip, source.bones)
    parents, ambiguous_links, known_links = linked_parents(clip_blob, clip["bone_table"], parents)
    require(focus in clip["bone_table"], "Unknown focus bone")
    mapped_face = [crosswalk[int(bone)] for bone in source.bones]
    subset = ancestors(mapped_face + [clip["bone_table"].index(focus)], parents)
    require(set(subset).isdisjoint(ambiguous_links), "Unresolved attachment inside face dependency")
    arrays, off_cut = selected_tracks(clip_blob, clip, subset)
    by_joint = {int(full): local for local, full in enumerate(subset)}
    refined_parents = np.asarray([by_joint[parent] if parent != -1 else -1 for parent in parents[subset]])
    original_indices = np.asarray(ordered, dtype=np.intp)[subset]
    output = replace(source, bones=np.asarray([by_joint[bone] for bone in mapped_face], dtype=np.int64))
    bone_tree = _parse_tree(bone_blob, 33094894)
    require(len(bone_tree.children) >= 2 and len(bone_tree.children[1].entries) >= 1, "Missing skeleton matrix node")
    matrix_table = bone_tree.children[1].entries[0].vec_a
    require(all(0 <= int(index) < len(matrix_table) for index in original_indices),
            "Skeleton matrix index out of range")
    raw_selected = [matrix_table[index] for index in original_indices]
    ref_values = spine["reference_matrices_row_major"]
    require(all(0 <= int(index) < len(ref_values) for index in original_indices),
            "Reference matrix index out of range")
    reference = {"reference_matrices_row_major": [ref_values[index] for index in original_indices]}
    try:
        _, _, _, _, _, inverse, residual = quantized_bind(bone_blob, reference, raw_selected, refined_parents)
    except (struct.error, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Invalid skeleton bind matrix payload") from exc
    skin = pose(refined_parents, *arrays) @ inverse
    require(np.isfinite(skin).all(), "Nonfinite face-only pose")
    names = tuple(clip["bone_table"][index] for index in subset)
    notes = {"frames": len(skin), "fps": clip["fps"], "skeletonBones": len(spine["names"]),
             "rawClipBones": len(clip["bone_table"]), "faceDependencyBones": len(names),
             "faceDependency": names, "weightedBones": len(output.bones), "bindResidual": float(residual),
             "unusedMissingLeaves": [spine["names"][index] for index in missing],
             "nonfiniteOutsideFace": off_cut,
             "resolvedFaceAttachments": len(set(subset) & set(known_links)),
             "excludedUnknownAttachments": [clip["bone_table"][index] for index in ambiguous_links],
             "scope": "Face-only dependency projection. Full clip remains rejected; no invented poses."}
    return Motion(output, skin, names, clip["fps"], notes)


def reconstruct(mesh_blob, bone_blob, clip_blob, focus):
    surface = read_surface(mesh_blob)
    require(surface.has_skin, "Source face has no skin")
    spine = bone_metadata(bone_blob)
    clip = metadata(clip_blob)
    return project_pose(bone_blob, clip_blob, spine, clip, surface, focus)
