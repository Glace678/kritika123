# 【模块职责】从本地明确提供的 FE126 骨架和动作读取完整父链上的躯干、四肢标记，不输出商业资产。
# 【上游入口与下游输出】调用者提交受选原件清单，逐片获得只读世界标记、样率与证据元数据。
# 【线程模型与不变量】每次处理一条片段；关节按名称精确映射，拒绝选中父链失配、动态换父和不支持的压缩。
# 【安全修改指南（供人类与轻量 AI 阅读）】允许省略与选中链无关的辅助叶，但须明确计数，不得声称整身蒙皮通过。
import hashlib
import json
from pathlib import PurePosixPath
import re
import struct

import numpy as np
from p9_native_clip import names, pose, tree


LANDMARKS = (
    "Pelvis", "Spine", "Spine1", "Spine2", "Neck", "Head",
    "L Clavicle", "L UpperArm", "L Forearm", "L Hand", "R Clavicle", "R UpperArm", "R Forearm", "R Hand",
    "L Thigh", "L Calf", "L Foot", "R Thigh", "R Calf", "R Foot",
)
CHANNELS = (
    (10, 4, 3843412, 7986641, 61737251, 18854571, 10265881),
    (20, 3, 21172607, 33191686, 22942296, 36183766, 27595076),
    (0, 3, 2691661, 50985350, 20275060, 18177110, 25444520),
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def selected(path, owners):
    skeletons, streams = {}, []
    with path.open("rb") as source:
        for line in source:
            if not line.endswith(b"\n") or b'"motion"' not in line:
                continue
            row = json.loads(line)
            if row["kind"] != "motion":
                continue
            name = PurePosixPath(row["source"])
            if len(name.parts) < 3 or name.parts[-3] not in owners:
                continue
            owner = name.parts[-3]
            if name.suffix == ".bone" and name.stem == owner:
                require(owner not in skeletons, "duplicate skeleton")
                skeletons[owner] = row
            if name.suffix == ".anim":
                streams.append((owner, row))
    return skeletons, streams


def payload(root, row):
    key = row["sha256"]
    ext = PurePosixPath(row["source"]).suffix
    require(re.fullmatch("[0-9a-f]{64}", key) and ext in (".bone", ".anim"), "unexpected asset")
    require(row["local"] == "motion/" + key + ext, "motion source differs")
    file = root / "motion" / (key + ext)
    require(file.is_file() and not file.is_symlink() and file.stat().st_size <= 32 << 20, "invalid motion input")
    data = file.read_bytes()
    require(hashlib.sha256(data).hexdigest() == key, "motion digest")
    return data


def joints(data):
    root = tree(data, 33094894)
    labels, matrices, parent_ids = (n.entries[0].vec_a for n in root.children[:3])
    labels = names(data, labels)
    parents = [struct.unpack_from("<i", data, x)[0] for x in parent_ids]
    count = len(labels)
    require(count == len(parents) == len(matrices) == len(set(labels)), "skeleton cardinality")
    require(all(-1 <= p < i for i, p in enumerate(parents)), "invalid skeleton order")
    keep = set()
    for item in LANDMARKS:
        index = labels.index("Bip01 " + item)
        while index >= 0:
            keep.add(index)
            index = parents[index]
    selected_ids = sorted(keep)
    narrow = []
    for index in selected_ids:
        matrix = np.asarray(struct.unpack_from("<16f", data, matrices[index] + 12))
        require(np.isfinite(matrix).all() and np.array_equal(matrix[3::4], [0, 0, 0, 1]), "invalid bind")
        parent = parents[index]
        narrow.append(-1 if parent < 0 else selected_ids.index(parent))
    return labels, [labels[i] for i in selected_ids], np.asarray(narrow, dtype=int)


def span(data, at, end, count, width, variant):
    expected = width * count * 4
    first = struct.unpack_from("<I", data, at)[0]
    if first == variant:
        _, zero, reserved, elements = struct.unpack_from("<4I", data, at)
        require(zero == reserved == 0 and elements == count, "typed animation size")
        at += 16
        if count == 0:
            require(at <= end, "truncated empty channel")
            return np.empty((0, width))
        first = struct.unpack_from("<I", data, at)[0]
    require(first == expected and at + 4 + expected <= end, "unsupported animation payload")
    values = np.frombuffer(data, "<f4", count * width, at + 4).reshape(-1, width)
    return values


def decode(data, fields, remap, frames, ordered, tags):
    shift, width, variant, dyn_count, static_count, dynamic_tag, static_tag = tags
    result = np.empty((frames, len(ordered), width), dtype=float)
    _, cut = struct.unpack_from("<II", data)
    slot = (remap >> shift) & 1023
    outside_nonfinite = 0
    for dynamic, count_tag, channel in ((True, dyn_count, dynamic_tag), (False, static_count, static_tag)):
        mask = (slot >= 512) == dynamic
        keys = slot[mask] & 511
        require(np.array_equal(np.sort(keys), np.arange(len(keys))), "non-bijective channel")
        if count_tag in fields:
            count = struct.unpack_from("<I", data, fields[count_tag])[0]
            require(count == len(keys), "inconsistent channel count")
        size = frames if dynamic else 1
        values = span(data, fields[channel], cut, size * len(keys), width, variant)
        field = values.reshape(size, len(keys), width)
        indices = ordered[mask[ordered]]
        chosen = field[:, slot[indices] & 511]
        require(np.isfinite(chosen).all(), "nonfinite marker key")
        outside_nonfinite += int(np.count_nonzero(~np.isfinite(field)))
        result[:, mask[ordered]] = chosen
    return result, outside_nonfinite


def refine(parents, q, t, s, stride):
    from scipy.spatial.transform import Rotation

    if stride == 1 or len(q) == 1:
        return pose(parents, q, t, s)
    frames, count, _ = q.shape
    before = Rotation.from_quat(q[:-1].reshape((-1, 4)))
    after = Rotation.from_quat(q[1:].reshape((-1, 4)))
    differences = (before.inv() * after).as_rotvec()
    steps = np.arange((frames - 1) * stride + 1)
    index = np.minimum(steps // stride, frames - 2)
    weight = (steps / stride - index)[:, None, None]
    samples = Rotation.from_quat(q[index].reshape((-1, 4)))
    offsets = differences.reshape((-1, count, 3))[index] * weight
    rotations = samples * Rotation.from_rotvec(offsets.reshape((-1, 3)))
    keys = rotations.as_quat().reshape((-1, count, 4))
    keys[::stride] = q
    translation = t[index] + weight * (t[index + 1] - t[index])
    scaling = s[index] + weight * (s[index + 1] - s[index])
    translation[::stride] = t
    scaling[::stride] = s
    return pose(parents, keys, translation, scaling)


def capture(data, skeleton, sample_hz=None):
    all_names, keep, parents = skeleton
    node = tree(data, 8246869)
    fields = {entry.name_hash: entry.vec_a[0] for entry in node.entries if len(entry.vec_a) == 1}
    count = struct.unpack_from("<I", data, fields[977004])[0]
    frames = struct.unpack_from("<I", data, fields[45797634])[0]
    fps = struct.unpack_from("<f", data, fields[12444261])[0]
    require(1 <= frames <= 1000 and 1 <= fps <= 240, "invalid time grid")
    labels = names(data, node.children[1].entries[0].vec_a)
    require(count == len(labels) == len(set(labels)), "invalid animation cardinality")
    require(all(tag in labels for tag in keep), "missing marker ancestor")
    ordered = np.asarray([labels.index(name) for name in keep], dtype=int)
    if 44938604 in fields:
        links = node.children[2].children
        require(len(links) == count and all(not links[i].children for i in ordered), "animated marker parent")
    else:
        require(not node.children[2].children and not node.children[2].entries, "unexpected link table")
    require(struct.unpack_from("<I", data, fields[30362205])[0] == 4 * count, "remap length")
    remap = np.frombuffer(data, "<u4", count, fields[30362205] + 4)
    channels = [decode(data, fields, remap, frames, ordered, tags) for tags in CHANNELS]
    q, t, s = (channel[0] for channel in channels)
    require(np.max(abs(np.linalg.norm(q, axis=2) - 1.)) < 1.e-4, "nonunit rotation")
    require(np.isfinite(t).all() and np.min(s) > 0, "invalid marker transform")
    stride = 1 if sample_hz is None else round(sample_hz / fps)
    if sample_hz is not None:
        require(1 <= stride <= 16 and stride * fps == sample_hz, "unsupported source rate")
    world = refine(parents, q, t, s, stride)
    require(np.isfinite(world).all(), "invalid world pose")
    metrics = dict(
        frames=frames, fps=fps, selected=len(keep), skeleton_count=len(all_names), animation_count=count,
        full_name_match=all_names == labels, missing=len(set(all_names) - set(labels)),
        additional=len(set(labels) - set(all_names)), explicit_link_table=44938604 in fields,
        nonfinite_outside_selected=sum(channel[1] for channel in channels),
    )
    return keep, world, metrics
