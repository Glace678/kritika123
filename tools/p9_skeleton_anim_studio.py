#!/usr/bin/env python3
# 【模块职责】以交换数据校验绑定矩阵、动画与线性和双四元数蒙皮。
# 【上游入口与下游输出】CLI 读取已声明的骨骼或自有示例，输出 GLB 及误差报告。
# 【线程模型与不变量】单进程工作；当前顶点只受正权重骨骼影响，不修改原始输入。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整蒙皮须核对相反旋转、零权重邻骨与非刚性有效影响三种情况。
"""Kritika local skin workshop. NumPy; glTF XYZW and column-major matrices. Never writes native inputs."""

from pathlib import Path
import argparse
import hashlib
import json
import math
import struct
from unittest import TestCase
import numpy as np
from p6_skeleton_anim_engine import audit, write_glb, native_reader, checked_native, skeleton, require


def quat(q):
    a = np.asarray(q, dtype=float)
    length = np.linalg.norm(a)
    require(a.shape == (4,) and length > 1e-9 and np.isfinite(length), "invalid quaternion")
    return a / length


def mul(a, b):
    return np.r_[a[3] * b[:3] + b[3] * a[:3] + np.cross(a[:3], b[:3]), a[3] * b[3] - a[:3] @ b[:3]]


def matrix(q):
    x, y, z, w = quat(q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
        ]
    )


def rotation(m):
    require(
        np.allclose(m.T @ m, np.eye(3), atol=2e-5) and abs(np.linalg.det(m) - 1) < 2e-5,
        "DQS needs a rigid frame",
    )
    # Largest diagonal pivot avoids division by nearly zero when w is close to 0.
    t = np.trace(m)
    if t > 0:
        a = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1], 1 + t])
    else:
        i = int(np.argmax(np.diag(m)))
        j, k = (i + 1) % 3, (i + 2) % 3
        a = np.zeros(4)
        a[i], a[j], a[k], a[3] = (
            1 + 2 * m[i, i] - t,
            m[i, j] + m[j, i],
            m[i, k] + m[k, i],
            m[k, j] - m[j, k],
        )
    return quat(a)


def dual(m):
    q = rotation(m[:3, :3])
    return q, 0.5 * mul(np.r_[m[:3, 3], 0.0], q)


def skin(point, transforms, weights):
    """Linear and normalized dual-quaternion position in the same mesh frame."""
    w = np.asarray(weights, dtype=float)
    require(
        len(transforms) == len(w) > 0 and np.isfinite(w).all() and min(w) >= 0 and sum(w) > 0, "weights"
    )
    # A joint with zero influence contributes neither rotation nor scale for this vertex.
    active = [(frame, weight) for frame, weight in zip(transforms, w) if weight > 0]
    transforms, active_weights = zip(*active)
    w = np.array(active_weights) / sum(active_weights)
    qs = [dual(frame) for frame in transforms]
    reference = qs[int(np.argmax(w))][0]
    signed = np.array([k if reference @ q[0] >= 0 else -k for k, q in zip(w, qs)])
    a, b = np.tensordot(signed, np.array(qs), axes=1)
    n = np.linalg.norm(a)
    require(n > 1e-9, "empty DQ blend")
    a, b = a / n, b / n
    b -= a * (a @ b)
    t = 2 * mul(b, np.r_[-a[:3], a[3]])[:3]
    lbs = (np.tensordot(w, transforms, axes=1) @ np.r_[point, 1.0])[:3]
    return lbs, matrix(a) @ point + t


def world(bones):
    roots, kids, _ = skeleton({"bones": bones})
    result = [None] * len(bones)
    todo = roots[:]
    while todo:
        i = todo.pop()
        b = bones[i]
        local = np.eye(4)
        local[:3, 3] = b.get("translation", [0, 0, 0])
        local[:3, :3] = matrix(b.get("rotation", [0, 0, 0, 1])) @ np.diag(b.get("scale", [1, 1, 1]))
        result[i] = local if b["parent"] == -1 else result[b["parent"]] @ local
        require(abs(np.linalg.det(result[i])) > 1e-9, "singular bind")
        todo.extend(kids[i])
    return result


def reconcile(doc, repair=False):
    fixed, edits, report = audit(doc)
    errors = []
    for b, global_bind in zip(fixed["bones"], world(fixed["bones"])):
        ibm = np.array(b["inverseBindMatrix"]).reshape(4, 4, order="F")
        error = float(np.max(np.abs(global_bind @ ibm - np.eye(4))))
        if error > 2e-5:
            require(repair, "bad inverseBindMatrix " + b["name"])
            b["inverseBindMatrix"] = np.linalg.inv(global_bind).ravel(order="F").tolist()
        errors.append(error)
    for b in fixed["bones"]:
        b["rotation"] = quat(b.get("rotation", [0, 0, 0, 1])).tolist()

    end_times = (track["times"][-1] for clip in fixed.get("animations", []) for track in clip["tracks"])

    report.update(
        max_initial_bind_error=max(errors),
        corrected_ibm=sum(e > 2e-5 for e in errors),
        duration_s=max(end_times, default=0),
        hemisphere_aligned=True,
    )
    return fixed, report


def streams(path, manifest):
    """Owner-exported track descriptors define offsets; no inference from opaque animation bytes."""
    data = checked_native(path, native_reader())
    require(hashlib.sha256(data).hexdigest() == manifest["sha256"], "wrong animation generation")
    clips = []
    for clip in manifest["clips"]:
        tracks = []
        for t in clip["tracks"]:
            n = t["count"]
            require(type(n) is int and 0 < n <= 1000000, "invalid key count")
            width = 4 if t["path"] == "rotation" else 3

            def rows(at, k):
                require(type(at) is int and 0 <= at <= len(data) - n * k * 4, "track is out of bounds")
                return np.frombuffer(data, dtype="<f4", count=n * k, offset=at).reshape(n, k).tolist()

            tracks.append(
                dict(
                    bone=t["bone"],
                    path=t["path"],
                    times=[v[0] for v in rows(t["timeOffset"], 1)],
                    values=rows(t["valueOffset"], width),
                )
            )
        clips.append(dict(name=clip["name"], tracks=tracks))
    return clips


def native(bone, mesh, anim, layout):
    """Read confirmed FE126 streams. Bone matrices require a specified role and byte layout."""
    addon = native_reader()
    bone_bytes = checked_native(bone, addon)
    mesh_bytes = checked_native(mesh, addon)
    for key, blob in [("boneHash", bone_bytes), ("meshHash", mesh_bytes)]:
        require(hashlib.sha256(blob).hexdigest() == layout[key], "wrong source generation")
    b = addon.parse_bone_bytes(bone_bytes)["bones"]
    m = addon.parse_mesh_bytes(mesh_bytes)
    require(m["has_skin"] and m["normals"], "native streams missing")
    order = layout["matrixOrder"]
    require(
        order in ("F", "C") and layout["role"] in ("global", "inverse-global"), "declare bind convention"
    )
    global_m = [np.array(r["matrix"]).reshape(4, 4, order=order) for r in b]
    if layout["role"] == "inverse-global":
        global_m = [np.linalg.inv(mat) for mat in global_m]
    bones = []
    for v, g in zip(b, global_m):
        parent = v["parent"]
        local = g if parent < 0 else np.linalg.inv(global_m[parent]) @ g
        require(np.allclose(local[3], [0, 0, 0, 1]), "non-affine matrix")
        scale = np.linalg.norm(local[:3, :3], axis=0)
        require(min(scale) > 1e-7, "degenerate scale")
        rot = rotation(local[:3, :3] / scale)
        bones.append(
            dict(
                name=v["name"],
                parent=parent,
                translation=local[:3, 3].tolist(),
                rotation=rot.tolist(),
                scale=scale.tolist(),
                inverseBindMatrix=np.linalg.inv(g).ravel(order="F").tolist(),
            )
        )
    primitives = []
    for faces, palette in addon.partition(m):
        require(palette and max(palette) < len(b), "unresolved joint")
        mapping = {v: k for k, v in enumerate(palette)}
        order = sorted(set(faces))
        idx = {v: k for k, v in enumerate(order)}
        weights, joints = [], []
        for i in order:
            w = list(m["weights"][i])
            require(0 < len(w) <= 4, "more than four influences; refusing loss")
            keys = [mapping[j] if factor > 0 else 0 for j, factor in zip(m["joints"][i], w)]
            weights.append(w + [0.0] * (4 - len(w)))
            joints.append(keys + [0] * (4 - len(keys)))
        primitives.append(
            dict(
                positions=[list(m["positions"][i]) for i in order],
                normals=[list(m["normals"][i]) for i in order],
                weights=weights,
                joints=joints,
                palette=palette,
                indices=[idx[i] for i in faces],
            )
        )
    return dict(
        version=1, bones=bones, primitives=primitives, animations=streams(anim, layout["animation"])
    )


def sample():
    bones = []
    for i, name in enumerate(("root", "tip")):
        inv = np.eye(4)
        inv[1, 3] = -i
        bones.append(
            dict(
                parent=i - 1,
                name=name,
                translation=[0, i, 0],
                inverseBindMatrix=inv.ravel(order="F").tolist(),
            )
        )
    pos = []
    ix = []
    weights = []
    for y in range(17):
        for x in (-0.15, 0.15):
            pos.append([x, y / 8, 0])
            v = max(0, min(1, (y - 5) / 6))
            weights.append([1 - v, v, 0, 0])
        if y:
            k = 2 * y
            ix.extend([k - 2, k - 1, k, k, k - 1, k + 1])
    poses = [[0, 0, math.sin(a / 2), math.cos(a / 2)] for a in (0, -1.2, 0, 1.2, 0)]
    poses[1] = [-x for x in poses[1]]
    return dict(
        version=1,
        bones=bones,
        primitives=[
            dict(
                positions=pos,
                indices=ix,
                normals=[[0, 0, 1]] * len(pos),
                joints=[[0, 1, 0, 0]] * len(pos),
                weights=weights,
                palette=[0, 1],
            )
        ],
        animations=[
            dict(
                name="swing",
                loop=True,
                tracks=[dict(bone=1, path="rotation", times=[0, 0.5, 1, 1.5, 2], values=poses)],
            )
        ],
    )


def validate(dest):
    bad = sample()
    bad["bones"][1]["inverseBindMatrix"][13] = 0.75
    with TestCase().assertRaisesRegex(ValueError, "bad inverseBindMatrix"):
        reconcile(bad)
    good, report = reconcile(bad, True)
    assert report["corrected_ibm"] == 1 and reconcile(good)[1]["corrected_ibm"] == 0
    tracks = good["animations"][0]["tracks"][0]
    assert min(np.dot(a, b) for a, b in zip(tracks["values"], tracks["values"][1:])) >= 0
    write_glb(good, dest)
    buf = dest.read_bytes()
    magic, ver, size, n, chunk = struct.unpack_from("<4sIIII", buf)
    assert magic == b"glTF" and ver == 2 and size == len(buf) and chunk == 0x4E4F534A
    doc = json.loads(buf[20 : 20 + n])
    assert doc["animations"][0]["channels"][0]["target"]["node"] == 1
    assert doc["accessors"][doc["skins"][0]["inverseBindMatrices"]]["count"] == 2
    transforms = []
    for deg in (80, -80):
        m = np.eye(4)
        a = math.radians(deg)
        m[:3, :3] = matrix([0, 0, math.sin(a / 2), math.cos(a / 2)])
        m[2, 3] = 3.0
        transforms.append(m)
    linear, dq = skin([1, 0, 0], transforms, [0.5, 0.5])
    assert abs(dq[0] - 1) < 1e-9 and abs(linear[0] - math.cos(math.radians(80))) < 1e-8
    assert abs(dq[2] - 3) < 1e-8
    # A non-rigid neighbour affects other vertices, not this vertex with zero weight.
    scaled = np.diag([2.0, 3.0, 1.0, 1.0])
    expected = (transforms[0] @ [1.0, 0.0, 0.0, 1.0])[:3]
    for frames, weights in (([transforms[0], scaled], [1.0, 0.0]), ([scaled, transforms[0]], [0.0, 1.0])):
        linear_one, dual_one = skin([1, 0, 0], frames, weights)
        np.testing.assert_allclose(linear_one, expected, atol=1e-12)
        np.testing.assert_allclose(dual_one, expected, atol=1e-12)
    with TestCase().assertRaisesRegex(ValueError, "DQS needs a rigid frame"):
        skin([1, 0, 0], [transforms[0], scaled], [0.5, 0.5])
    report.update(
        input="generated 2-joint ribbon, not commercial",
        verified_animation_channels=1,
        glb_bytes=size,
        glb_sha256=hashlib.sha256(buf).hexdigest(),
        opposed_80deg_lbs_radius=linear[0],
        opposed_80deg_dqs_radius=dq[0],
        runtime="glTF standard linear skin; DQS is CPU reference",
    )
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("output", type=Path)
    cli.add_argument("--input", type=Path)
    cli.add_argument("--native", type=Path, nargs=4, metavar=("BONE", "MESH", "ANIM", "LAYOUT_JSON"))
    cli.add_argument("--repair-ibm", action="store_true")
    cli.add_argument("--test", action="store_true")
    args = cli.parse_args()
    if args.test:
        print(json.dumps(validate(args.output), indent=2))
    else:
        if args.native:
            doc = native(*args.native[:3], json.loads(args.native[3].read_text(encoding="utf8")))
        elif args.input:
            doc = json.loads(args.input.read_text(encoding="utf8"))
        else:
            cli.error("choose --test, --input or --native")
        complete, result = reconcile(doc, args.repair_ibm)
        write_glb(complete, args.output)
        print(json.dumps(result, indent=2))
