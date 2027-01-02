"""Offline read-back of the R2 GLB subset. Does not import the exporter or its source meshes.

Reconstruct the bind pose and evaluate every exported key time from the serialized buffers.
This is not a general-purpose glTF validator, a skin-volume measurement or a GPU test.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import struct
import numpy as np


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(data):
    magic, version, length, header, kind = struct.unpack_from("<4s4I", data)
    require((magic, version, length, kind) == (b"glTF", 2, len(data), 0x4E4F534A), "GLB header")
    doc = json.loads(data[20 : 20 + header])
    size, kind = struct.unpack_from("<II", data, 20 + header)
    binary = memoryview(data)[28 + header :]
    require(size == len(binary) and kind == 0x004E4942, "binary chunk")
    declared = doc["buffers"][0]["byteLength"]
    require(0 <= size - declared < 4 and len(doc["buffers"]) == 1, "buffer extent")
    arrays = []
    for a in doc["accessors"]:
        v = doc["bufferViews"][a["bufferView"]]
        code = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
        dims = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[a["type"]]
        n = a["count"] * dims
        offset = v.get("byteOffset", 0)
        width = np.dtype(code).itemsize
        require(n > 0 and v["buffer"] == 0 and offset >= 0 and offset % 4 == 0, "accessor alignment")
        require(
            v.get("byteStride", width * dims) == width * dims and a.get("byteOffset", 0) == 0,
            "unsupported stride",
        )
        require(n * width <= v["byteLength"] <= declared - offset, "accessor extent")
        x = np.frombuffer(binary, code, n, offset).reshape((-1, dims))
        require(np.isfinite(x).all(), "non-finite data")
        if "min" in a:
            require(np.allclose(a["min"], x.min(axis=0)) and np.allclose(a["max"], x.max(axis=0)), "bounds")
        arrays.append(x.astype(float) if code == "<f4" else x.astype(int))
    return doc, arrays


def order(doc):
    nodes = doc["nodes"]
    root = doc["scenes"][doc["scene"]]["nodes"]
    queue = [(r, None) for r in root]
    seen = set()
    for i, _parent in queue:
        require(0 <= i < len(nodes) and i not in seen, "invalid joint tree")
        seen.add(i)
        queue.extend((j, i) for j in nodes[i].get("children", []))
    require(len(seen) == len(nodes), "orphan nodes")
    return queue


def pose(doc, tree, tracks, frame):
    nodes = doc["nodes"]

    def values(name, default):
        return np.array([n.get(name, default) for n in nodes], dtype=float)

    t = values("translation", [0] * 3)
    s = values("scale", [1] * 3)
    q = values("rotation", [0, 0, 0, 1])
    for (i, key), a in tracks.items():
        {"translation": t, "scale": s, "rotation": q}[key][i] = a[0 if len(a) == 1 else frame]
    norm = np.linalg.norm(q, axis=1)
    require(np.max(abs(norm - 1)) < 1e-4, "unnormalized quaternion")
    x, y, z, w = (q / norm[:, None]).T
    matrix = np.zeros((len(t), 4, 4))
    matrix[:, :3, 0] = np.column_stack((1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)))
    matrix[:, :3, 1] = np.column_stack((2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)))
    matrix[:, :3, 2] = np.column_stack((2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)))
    matrix[:, :3, :3] *= s[:, None, :]
    matrix[:, :3, 3] = t
    matrix[:, 3, 3] = 1
    for i, parent in tree:
        if parent is not None:
            matrix[i] = matrix[parent] @ matrix[i]
    return matrix


def channels(doc, buf, joints):
    (animation,) = doc["animations"]
    tracks = {}
    times = None
    for ch in animation["channels"]:
        sample = animation["samplers"][ch["sampler"]]
        require(sample["interpolation"] == "LINEAR", "unsupported sampling")
        label = (ch["target"]["node"], ch["target"]["path"])
        require(label not in tracks and label[0] in joints, "channel target")
        keys = buf[sample["input"]].reshape(-1)
        values = buf[sample["output"]]
        require(len(keys) == len(values) and keys[0] == 0 and np.all(np.diff(keys) > 0), "key time order")
        if len(keys) > 1:
            if times is None:
                times = keys
            require(np.array_equal(times, keys), "mixed time grids")
        tracks[label] = values
    require(times is not None and len(tracks) == len(joints) * 3, "incomplete rig")
    return tracks, len(times)


def checked_mesh(doc, buf, bones):
    (prim,) = doc["meshes"][0]["primitives"]
    pos, norm, smooth, weights, indices = [
        buf[prim["attributes"][key]]
        for key in ("POSITION", "NORMAL", "_SMOOTH_NORMAL", "WEIGHTS_0", "JOINTS_0")
    ]
    require(
        indices.max() < bones and weights.min() >= 0 and len(pos) == len(indices) == len(weights),
        "weight bounds",
    )
    err = float(abs(weights.sum(axis=1) - 1).max())
    require(err < 1e-5, "weight sum")
    for normal in (norm, smooth):
        require(
            len(normal) == len(pos) and np.max(abs(np.linalg.norm(normal, axis=1) - 1)) < 1e-4,
            "normal length",
        )
    faces = buf[prim["indices"]].reshape((-1, 3))
    require(faces.max() < len(pos), "triangle indices")
    a, b, c = (pos[faces[:, i]] for i in range(3))
    require(np.linalg.norm(np.cross(b - a, c - a), axis=1).min() > 1e-14, "degenerate triangle")
    edges = Counter(
        tuple(sorted((int(x), int(y))))
        for triangle in faces
        for x, y in zip(triangle, np.roll(triangle, -1))
    )
    require(max(edges.values()) <= 2, "overfull edge")
    return pos, smooth, weights, indices, faces, edges, err


def same_skin_seams(pos, smooth, weights, indices):
    # Colocated vertices need not be a seam: split garments may have different skin weights.
    # Check seams with the same skin, and report distinct-weight coincidences separately.
    first = {}
    positions = set()
    pairs = []
    for i, p in enumerate(pos):
        positions.add(tuple(p))
        key = (tuple(p), tuple(sorted((j, w) for j, w in zip(indices[i], weights[i]) if w)))
        prior = first.setdefault(key, i)
        if prior != i:
            pairs.append((prior, i))
    pair = np.asarray(pairs, dtype=int).reshape((-1, 2))
    seamNormal = float(abs(smooth[pair[:, 0]] - smooth[pair[:, 1]]).max(initial=0))
    require(seamNormal < 1e-5, "split normal")
    return first, positions, pairs, pair, seamNormal


def verify_animation(pos, doc, tree, tracks, frames, joints, ibm, weights, indices, pair):
    homogeneous = np.column_stack((pos, np.ones(len(pos))))
    gap = motion = 0.0
    for key in range(frames):
        transforms = pose(doc, tree, tracks, key)[joints] @ ibm
        moved = np.einsum("ij,ijkl,il->ik", weights, transforms[indices], homogeneous)
        require(np.isfinite(moved).all() and np.max(abs(moved[:, 3] - 1)) < 1e-5, "skin result")
        if key == 0:
            start = moved
        motion = max(motion, float(np.linalg.norm(moved - start, axis=1).max()))
        gap = max(gap, float(np.max(abs(moved[pair[:, 0]] - moved[pair[:, 1]]), initial=0)))
    require(gap < 1e-5 and motion > 1e-6, "inactive or split animation")
    return gap, motion


def audit(data, bones):
    doc, buf = parse(data)
    tree = order(doc)
    (skin,) = doc["skins"]
    joints = skin["joints"]
    require(len(set(joints)) == len(joints) == bones, "bone count")
    pos, smooth, weights, indices, faces, edges, err = checked_mesh(doc, buf, bones)
    ibm = buf[skin["inverseBindMatrices"]].reshape((-1, 4, 4)).transpose((0, 2, 1))
    require(len(ibm) == bones, "inverse bind count")
    bind = pose(doc, tree, {}, 0)[joints] @ ibm
    residual = float(np.max(abs(bind - np.eye(4))))
    require(residual < 2e-5, "bind mismatch")
    first, positions, pairs, pair, seamNormal = same_skin_seams(pos, smooth, weights, indices)
    tracks, frames = channels(doc, buf, joints)
    gap, motion = verify_animation(pos, doc, tree, tracks, frames, joints, ibm, weights, indices, pair)
    return dict(
        sha256=sha256(data).hexdigest(),
        bones=bones,
        channels=len(tracks),
        animatedFrames=frames,
        triangles=len(faces),
        vertices=len(pos),
        boundaryEdges=sum(n == 1 for n in edges.values()),
        overfullEdges=0,
        degenerateFaces=0,
        maxWeightResidual=err,
        bindResidual=residual,
        coLocatedWeightVariants=len(first) - len(positions),
        sameSkinSeams=len(pairs),
        maxNormalGap=seamNormal,
        maxMotionGap=gap,
        maxKeyDisplacement=motion,
    )


def verify(folder):
    results = {}
    for role, clip, count in [
        ("M_Warrior", "M_Warrior_Attack_A", 244),
        ("F_Rogue", "F_Rogue_AttackStand", 274),
    ]:
        base = folder / role
        for level in range(4):
            name = f"{clip}_LOD{level}.glb"
            raw = (base / name).read_bytes()
            if not level:
                require((base / f"{clip}.glb").read_bytes() == raw, "canonical alias")
            results[name] = audit(raw, count)
    return results


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    print(json.dumps(verify(cli.parse_args().input), indent=2))
