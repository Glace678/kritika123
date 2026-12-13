#!/usr/bin/env python3
"""Read checked owner-supplied FE126 SB4 arrays and flat animation streams, including both raw encodings."""

import hashlib, json, struct, zlib
import numpy as np
from scipy.spatial.transform import Rotation as Rot
from p9_sb4 import parse_sb4_node
from p9_skeleton_anim_studio import native_reader
from p6_skeleton_anim_engine import require


def normalized(v):
    v = np.asarray(v, dtype=np.float64)
    s = np.linalg.norm(v, axis=-1, keepdims=True)
    require(np.isfinite(s).all() and np.min(s) > 1.0e-12, "invalid direction")
    return v / s


def binary(folder, doc, name):
    info = doc["source_files"][name]
    path = folder / info["filename"]
    require(path.parent == folder and not path.is_symlink() and path.is_file(), "source path")
    require(info["size"] == path.stat().st_size <= 32 << 20, "asset size")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == info["sha256"], "asset digest mismatch")
    return data


def tree(data, code):
    version, cut = struct.unpack_from("<II", data)
    require(version == 0xFE126 and 20 < cut < len(data), "expected FE126")
    root, last = parse_sb4_node(data, cut)
    require(
        last == len(data) and root.dump() == data[cut:] and root.entries[0].name_hash == code,
        "SB4 round trip",
    )
    return root.children[0]


def names(data, offsets):
    seq = []
    for offset in offsets:
        size = struct.unpack_from("<I", data, offset)[0]
        require(2 <= size <= 1024 and not size % 2, "name length")
        seq.append(data[offset + 4 : offset + 4 + size].decode("utf-16le").rstrip("\0"))
    return seq


def attach_animated_roots(clip, labels, parents):
    # LinkInfos attaches auxiliary roots to animated body joints for the entire clip.
    # A mid-animation change requires separate transform baking; never reinterpret it as a static link.
    links = tree(clip, 8246869).children[2].children
    require(len(links) == len(labels), "link table length")
    added = 0
    for i, node in enumerate(links):
        if not node.children:
            continue
        require(len(node.children) == 1 and parents[i] == -1, "changing or non-root clip link")
        frame, target = node.children[0].entries
        require(
            frame.name_hash == 11938137
            and target.name_hash == 481004
            and struct.unpack_from("<I", clip, frame.vec_a[0])[0] == 0,
            "changing clip link",
        )
        parents[i] = labels.index(names(clip, target.vec_a)[0])
        added += 1
    return added


def quantized_bind(data, ref, matrices, parents):
    raw = np.asarray([struct.unpack_from("<16f", data, x + 12) for x in matrices])
    require(
        np.max(abs(raw - np.asarray(ref["reference_matrices_row_major"]))) < 1.0e-6, "matrix descriptor"
    )
    bind = raw.reshape(-1, 4, 4).transpose(0, 2, 1)
    require(np.max(abs(bind[:, 3] - [0, 0, 0, 1])) < 1.0e-6, "affine bind")
    prev = bind[parents]
    prev[parents < 0] = np.eye(4)
    local = np.linalg.inv(prev) @ bind
    m = local[:, :3, :3]
    scale = np.linalg.norm(m, axis=1)
    u, s, v = np.linalg.svd(m / scale[:, None, :])
    rot = u @ v
    require(
        np.min(np.linalg.det(rot)) > 0 and np.max(abs(s - 1)) < 0.002, "unsupported shear or reflection"
    )
    q = Rot.from_matrix(rot).as_quat().astype("f").astype(float)
    scale = scale.astype("f").astype(float)
    trans = local[:, :3, 3].astype("f").astype(float)
    # Build the inverse bind of the actual exported TRS, not the rounded JSON reference.
    world = pose(parents, q[None], trans[None], scale[None])[0]
    ibm = np.linalg.inv(world).astype("f").astype(float)
    err = np.max(abs(world @ ibm - np.eye(4)))
    require(err < 2.0e-5, "IBM residual")
    return bind, q, scale, trans, world, ibm, err


def skeleton(data, ref, clip):
    body = tree(data, 33094894)
    labels, matrices, links = (node.entries[0].vec_a for node in body.children[:3])
    labels = names(data, labels)
    require(labels == ref["names"] and len(labels) == len(set(labels)) == ref["bone_count"], "joint names")
    parents = np.asarray([struct.unpack_from("<i", data, x)[0] for x in links], int)
    require(
        parents.tolist() == ref["hierarchy"]
        and np.all(parents < np.arange(len(labels)))
        and min(parents) >= -1,
        "hierarchy",
    )
    added = attach_animated_roots(clip, labels, parents)
    bind, q, scale, trans, world, ibm, err = quantized_bind(data, ref, matrices, parents)
    out = [
        dict(
            name=name,
            parent=int(parents[i]),
            translation=trans[i].tolist(),
            scale=scale[i].tolist(),
            rotation=q[i].tolist(),
            inverseBindMatrix=ibm[i].T.ravel().tolist(),
        )
        for i, name in enumerate(labels)
    ]
    stats = dict(
        bones=len(labels),
        attachedRoots=added,
        roots=int(sum(parents < 0)),
        bindResidual=float(err),
        exportedBindVsNative=float(np.max(abs(world - bind))),
    )
    return out, parents, ibm, stats


def pose(parents, q, t, s):
    T, N, _ = q.shape
    f = np.broadcast_to(np.eye(4), (T, N, 4, 4)).copy()
    f[:, :, :3, :3] = Rot.from_quat(q.reshape(-1, 4)).as_matrix().reshape(T, N, 3, 3) * s[:, :, None, :]
    f[:, :, :3, 3] = t
    done = set()
    while len(done) < N:
        size = len(done)
        for j, p in enumerate(parents):
            if j in done or p >= 0 and p not in done:
                continue
            if p >= 0:
                f[:, j] = f[:, p] @ f[:, j]
            done.add(j)
        require(len(done) > size, "cycle in link table")
    return f


def decode_animation_channels(data, ref, lut, tags, F, N, remap):
    def channel(dynamic, name, width):
        info = ref["data"][("dyn_" if dynamic else "static_") + name]
        off = lut[tags[dynamic, name]]
        count = info["count"] * (F if dynamic else 1)
        if info["nested_count"] is not None:
            variant, zero, w, n = struct.unpack_from("<4I", data, off)
            require(n == count and variant == info["variant_hash"] and not zero and not w, "typed payload")
            off += 16
        size = struct.unpack_from("<I", data, off)[0]
        require(
            size == info["bytes"] == count * width * 4 and off + size + 4 <= ref["field2"],
            "channel length",
        )
        v = np.frombuffer(data, "<f4", count * width, off + 4).reshape(F if dynamic else 1, -1, width)
        require(np.isfinite(v).all(), "non-finite key")
        return v

    arrays = []
    masks = []
    tracks = []
    times = np.arange(F) / ref["fps"]
    for name, path, shift, width in [
        ("rot", "rotation", 10, 4),
        ("pos", "translation", 20, 3),
        ("scale", "scale", 0, 3),
    ]:
        slot = (remap >> shift) & 1023
        dynamic = slot >= 512
        v = np.empty((F, N, width), float)
        for typ in (False, True):
            keys = channel(typ, name, width)
            ids = slot[dynamic == typ] & 511
            require(np.array_equal(np.sort(ids), np.arange(keys.shape[1])), "non-bijective slots")
            v[:, dynamic == typ] = keys[:, ids]
        if width == 4:
            require(np.max(abs(np.linalg.norm(v, axis=2) - 1)) < 1.0e-4, "invalid quaternion")
            v = normalized(v)
            for k in range(1, F):
                v[k, np.sum(v[k] * v[k - 1], axis=-1) < 0] *= -1
        for j in range(N):
            n = F if dynamic[j] else 1
            tracks.append(dict(path=path, bone=j, times=times[:n].tolist(), values=v[:n, j].tolist()))
        arrays.append(v)
        masks.append(dynamic)
    return arrays, masks, tracks


def animation(data, ref, bones):
    tags = {
        (1, "rot"): 18854571,
        (1, "pos"): 36183766,
        (1, "scale"): 18177110,
        (0, "rot"): 10265881,
        (0, "pos"): 27595076,
        (0, "scale"): 25444520,
    }
    node = tree(data, 8246869)
    lut = {e.name_hash: int(e.vec_a[0]) for e in node.entries}
    c = ref["counts"]
    F, N = c["frame"], c["bone"]
    require(0 < F <= 1000 and N == len(bones) and ref["hard_ok"], "unsupported clip")
    require(
        names(data, node.children[1].entries[0].vec_a) == ref["bone_table"] == [b["name"] for b in bones],
        "clip skeleton",
    )
    require(struct.unpack_from("<I", data, lut[30362205])[0] == 4 * N, "remap length")
    remap = np.frombuffer(data, "<u4", N, lut[30362205] + 4)
    require(ref["remapping"] == remap.tolist(), "remap descriptor")

    arrays, masks, tracks = decode_animation_channels(data, ref, lut, tags, F, N, remap)
    return arrays, masks, tracks


def encode48(q):
    unit = normalized(q.reshape(-1, 4))
    biggest = np.argmax(abs(unit), axis=1)
    row = np.arange(len(unit))
    unit *= np.where(unit[row, biggest, None] < 0, -1.0, 1.0)
    mask = np.arange(4) != biggest[:, None]
    rest = unit[mask].reshape(-1, 3)
    r = np.rint(rest * (16383 * np.sqrt(2))).astype(np.int64) + 16383
    require(np.min(r) >= 0 and np.max(r) <= 32766, "rotation bounds")
    code = biggest | (r[:, 0] << 2) | (r[:, 1] << 17) | (r[:, 2] << 32)
    return code.astype("<u8").view("u1").reshape(-1, 8)[:, :6].tobytes()


def decode48(payload):
    raw = np.frombuffer(payload, "u1").reshape(-1, 6)
    code = np.pad(raw, ((0, 0), (0, 2))).view("<u8").reshape(-1).astype(np.int64)
    largest = code & 3
    r = (((code[:, None] >> [2, 17, 32]) & 32767) - 16383) / (16383 * np.sqrt(2))
    unit = np.empty((len(code), 4))
    unit[np.arange(4) != largest[:, None]] = r.ravel()
    unit[np.arange(len(unit)), largest] = np.sqrt(np.maximum(0, 1 - (r * r).sum(1)))
    return normalized(unit)


def compression(arrays, masks, parents, file):
    q, t, s = arrays
    compact = [np.concatenate([v[:, d].reshape(-1, v.shape[-1]), v[0, ~d]]) for d, v in zip(masks, arrays)]
    raw = sum(v.size * 4 for v in compact)
    N = len(parents)
    F = len(q)

    def stream(v):
        return np.asarray(v, "<f4").tobytes()

    packed = encode48(compact[0]) + stream(compact[1]) + stream(compact[2])
    packet = (
        struct.pack("<4sHHI", b"KQ48", N, F, len(packed))
        + np.packbits(masks).tobytes()
        + zlib.compress(packed, 9)
    )
    file.write_bytes(packet)
    decoded = file.read_bytes()
    sign, n, frames, size = struct.unpack_from("<4sHHI", decoded)
    require(sign == b"KQ48" and n == N and frames == F and size == len(packed), "clip header")
    end = 12 + (3 * n + 7) // 8
    flags = np.unpackbits(np.frombuffer(decoded[12:end], "u1"))[: 3 * N].reshape(3, N).astype(bool)
    data = zlib.decompress(decoded[end:])
    require(data == packed, "codec container")
    at = 0
    result = []
    for idx, d in enumerate(flags):
        k = int(d.sum())
        count = k * F + N - k
        w = 4 if idx == 0 else 3
        payload = count * (6 if idx == 0 else 12)
        records = (
            decode48(data[at : at + payload])
            if idx == 0
            else np.frombuffer(data, "<f4", count * 3, at).reshape(count, 3)
        )
        at += payload
        v = np.empty((F, N, w))
        v[:, d] = records[: k * F].reshape(F, k, w)
        v[:, ~d] = records[k * F :]
        result.append(v)
    require(at == len(data), "unexpected codec tail")
    angular = np.degrees(2 * np.arccos(np.clip(abs(np.sum(result[0] * q, axis=-1)), 0, 1)))
    delta = pose(parents, *result)[:, :, :3, 3] - pose(parents, q, t, s)[:, :, :3, 3]
    return dict(
        inputKeyBytes=raw,
        encodedBytes=len(packet),
        quantizedRotationReduction=0.625,
        keyReduction=1 - len(packet) / raw,
        maxAngleDegrees=float(angular.max()),
        maxJointOffsetMm=float(1000 * np.linalg.norm(delta, axis=-1).max()),
    )


def read(folder):
    ref = json.loads(next(folder.glob("*_owner_rig_descriptor.json")).read_text(encoding="utf-8"))
    require(folder.name == ref["character"], "wrong directory")
    clip = binary(folder, ref, "anim")
    bones, parents, ibm, report = skeleton(binary(folder, ref, "bone"), ref["skeleton"], clip)
    arrays, dynamic, tracks = animation(clip, ref["animation"]["parsed_anim"], bones)
    info = ref["source_files"]
    name = info["anim"]["filename"].rsplit(".", 1)[0]
    mesh = native_reader().parse_mesh_bytes(binary(folder, ref, "mesh"))
    v = np.array(mesh["positions"], float)
    f = np.array(mesh["indices"]).reshape(-1, 3)
    weights = np.zeros((len(v), len(bones)))
    for i, (ids, values) in enumerate(zip(mesh["joints"], mesh["weights"])):
        require(1 <= len(ids) <= 4 and sorted(ids)[-1] < len(bones) and min(values) >= 0, "skin")
        np.add.at(weights[i], list(ids), values)
    weights /= weights.sum(1, keepdims=True)
    skin = pose(parents, *arrays) @ ibm
    report.update(clip=name, frames=len(arrays[0]), hashes={k: info[k]["sha256"] for k in info})
    doc = dict(version=1, bones=bones, animations=[dict(name=name, tracks=tracks)])
    return doc, (v, f, np.asarray(mesh["uvs"]), weights), skin, (arrays, dynamic, parents), report
