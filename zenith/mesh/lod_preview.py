"""【模块职责】提供 Blender 同源四级作者网格的有界工坊交换包。
【上游入口与下游输出】成功导出后的原收据与实际四级数组；工坊只读装载，不解析 GLB。
【线程模型与不变量】四级同一源与构图，摘要仅用于绑定，不是签名；不读写库存。
【安全修改指南】不要扩大成员、数组或容量上限；绑定姿态不代表运行骨骼或原版资源。
"""
from hashlib import sha256
from io import BytesIO
import json
import re
from struct import unpack_from
from zipfile import ZIP_STORED, ZipFile

import numpy as np

from .native import Surface

FORMAT = "zenith-author-lod-preview-v1"
TEXTURED = "zenith-author-lod-preview-v2"
TEXTURE = "base-color.png"
ANIMATED = "zenith-author-lod-preview-v3"
POSES = "derived-poses.json"
TIMED = "zenith-author-lod-preview-v4"
SLOTTED = "zenith-author-lod-preview-v5"
SLOTS = "face-slots.json"
FIELDS = ("positions", "indices", "uv", "normals")
LEVELS = tuple(f"lod{i}" for i in range(4))
RATIOS = (1., .55, .28, .12)
BOUND = 4_194_304
DIGEST = re.compile(r"[0-9a-f]{64}")


def encode(doc):
    return json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()


def texture_shape(raw):
    if not 33 <= len(raw) <= 300 * 1024 or raw[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError("Author LOD base color must be a bounded PNG")
    width, height = unpack_from(">II", raw, 16)
    if not 1 <= width <= 256 or not 1 <= height <= 256 or raw[24] != 8 or raw[25] not in (2, 6):
        raise ValueError("Author LOD base color expects 8-bit RGB(A) at most 256×256")
    return width, height


def create(path, receipt, levels, rigged, texture=None, poses=None, times=None):
    members = {"receipt.json": encode(receipt)}
    digests = {}
    for name, (_, surface, _) in zip(LEVELS, levels, strict=True):
        member = name + ".json"
        members[member] = encode({key: surface[key].tolist() for key in FIELDS})
        digests[member] = sha256(members[member]).hexdigest()
    manifest = dict(format=FORMAT, receiptSha256=sha256(members["receipt.json"]).hexdigest(),
                    levels=digests, scope="bind-pose" if rigged else "static")
    if texture is not None:
        texture_shape(texture)
        manifest["format"] = TEXTURED
        members[TEXTURE] = texture
    if poses is not None:
        members[POSES] = encode(poses)
        manifest["format"] = ANIMATED
        if times is not None:
            members[POSES] = encode(dict(timesMs=times, frames=poses))
            manifest["format"] = TIMED
        manifest["posesSha256"] = sha256(members[POSES]).hexdigest()
    if "materialIds" in levels[0][1]:
        vectors = [surface["materialIds"].tolist() for _, surface, _ in levels]
        members[SLOTS] = encode(vectors)
        manifest["slotsSha256"] = sha256(members[SLOTS]).hexdigest()
        manifest["format"] = SLOTTED
    members["preview.json"] = encode(manifest)
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_STORED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    blob = out.getvalue()
    load(blob)
    with path.open("xb") as writer:
        writer.write(blob)


def checked_json(archive, file, digest=None):
    blob = archive.read(file)
    if digest is not None and digest != sha256(blob).hexdigest():
        raise ValueError("LOD contents no longer match their digest")
    return json.loads(blob)


def parse_surface(data, name):
    if not isinstance(data, dict) or data.keys() != set(FIELDS):
        raise ValueError("LOD geometry fields")
    points, faces, uv, normals = (np.asarray(data[key]) for key in FIELDS)
    if points.ndim != 2 or points.shape[1] != 3 or not 3 <= len(points) <= 4500:
        raise ValueError("LOD points")
    if normals.shape != points.shape or uv.shape != (len(points), 2):
        raise ValueError("LOD normal / UV sizes")
    if not all(stream.dtype.kind in "fiu" and np.isfinite(stream).all() for stream in (points, normals, uv)):
        raise ValueError("LOD nonfinite geometry")
    if np.max(abs(points.astype(float))) > 100_000 or uv.min() < 0 or uv.max() > 1:
        raise ValueError("LOD geometry range")
    if not np.allclose(np.linalg.norm(normals, axis=1), 1., rtol=0, atol=1.e-5):
        raise ValueError("LOD nonunit normal")
    if faces.ndim != 2 or faces.shape[1] != 3 or not 1 <= len(faces) <= 1500 or faces.dtype.kind not in "iu":
        raise ValueError("LOD faces")
    if faces.min() < 0 or faces.max() >= len(points):
        raise ValueError("LOD face indices")
    label = "作者 " + name.upper()
    return Surface(label, "", points, normals, faces, uv, np.ones((len(points), 1)), np.empty(0),
                   np.zeros(len(faces)), False)


def verify_receipt(doc, manifest):
    if doc["complete"] is not True or len(doc["levels"]) != 4 or not DIGEST.fullmatch(doc["meshSha256"]):
        raise ValueError("Incomplete LOD receipt")
    bind = doc.get("bindSha256")
    if manifest["scope"] == "bind-pose":
        if not isinstance(bind, str) or not DIGEST.fullmatch(bind):
            raise ValueError("Missing author bind")
    elif manifest["scope"] != "static" or bind is not None:
        raise ValueError("Unrecognized LOD scope")


def load(raw):
    if not 1 <= len(raw) <= BOUND:
        raise ValueError("LOD bundle size")
    with ZipFile(BytesIO(raw)) as archive:
        wanted = {"receipt.json", "preview.json", *(name + ".json" for name in LEVELS)}
        members = archive.infolist()
        found = {item.filename for item in members}
        wanted.update(found.intersection((TEXTURE, POSES, SLOTS)))
        if len(members) != len(wanted) or found != wanted:
            raise ValueError("Unexpected LOD bundle members")
        if any(item.compress_type != ZIP_STORED for item in members) or sum(x.file_size for x in members) > BOUND:
            raise ValueError("LOD member budget")
        manifest = checked_json(archive, "preview.json")
        version = manifest["format"]
        expected = TEXTURED if TEXTURE in found else FORMAT
        if POSES in found:
            expected = TIMED if version == TIMED else ANIMATED
        if SLOTS in found:
            if POSES not in found or not DIGEST.fullmatch(manifest["slotsSha256"]):
                raise ValueError("Author LOD slots require bound timed geometry")
            expected = SLOTTED
        if version != expected or not DIGEST.fullmatch(manifest["receiptSha256"]):
            raise ValueError("Unrecognized LOD bundle")
        doc = checked_json(archive, "receipt.json", manifest["receiptSha256"])
        verify_receipt(doc, manifest)
        levels = verified_levels(archive, doc["levels"], manifest["levels"])
        texture = None
        if TEXTURE in found:
            raw_texture = archive.read(TEXTURE)
            size = texture_shape(raw_texture)
            if sha256(raw_texture).hexdigest() != doc["textureSha256"]:
                raise ValueError("LOD base color differs from Blender receipt")
            texture = (raw_texture, size)
        frames, times = None, None
        if version in (ANIMATED, TIMED, SLOTTED):
            frames, times = load_poses(archive, doc, manifest, levels, version in (TIMED, SLOTTED))
        slots = None
        if version == SLOTTED:
            slots = slot_spans(checked_json(archive, SLOTS, manifest["slotsSha256"]), levels)
        return manifest["scope"], levels, texture, frames, times, slots


def slot_spans(vectors, levels):
    if not isinstance(vectors, list) or len(vectors) != len(levels):
        raise ValueError("Unmatched author slot levels")
    assigned = None
    output = []
    for ids, model in zip(vectors, levels, strict=True):
        if not isinstance(ids, list) or len(ids) != len(model.faces):
            raise ValueError("Unmatched author face slot count")
        if any(type(value) is not int or not 0 <= value <= 65535 for value in ids):
            raise ValueError("Invalid author slot identity")
        same = sorted(set(ids))
        if len(same) != 2 or (assigned is not None and same != assigned):
            raise ValueError("Author slot identities differ by LOD")
        assigned = same
        spans = []
        for index, value in enumerate(ids):
            if not spans or spans[-1]["id"] != value:
                spans.append(dict(id=value, start=index, count=0))
            spans[-1]["count"] += 1
        output.append(spans)
    return dict(ids=assigned, levels=output)


def load_poses(archive, receipt, manifest, levels, timed):
    from .lod_pose import is_clock, restore_poses

    digest = manifest["posesSha256"]
    if (manifest["scope"] != "bind-pose" or not DIGEST.fullmatch(digest)
            or not DIGEST.fullmatch(receipt["poseSha256"])):
        raise ValueError("Unbound author LOD motion")
    data = checked_json(archive, POSES, digest)
    if not timed:
        return restore_poses(levels, data), None
    if not isinstance(data, dict) or data.keys() != {"timesMs", "frames"} or not is_clock(data["timesMs"], 2, 28):
        raise ValueError("Invalid author animation time grid")
    frames, times = data["frames"], data["timesMs"]
    if len(frames) != len(times) or max(b - a for a, b in zip(times, times[1:])) > 50:
        raise ValueError("Author animation samples do not match timing")
    return restore_poses(levels, frames, timed=True), times


def verified_levels(archive, rows, digests):
    previous = 1501
    result = []
    for name, row, ratio in zip(LEVELS, rows, RATIOS, strict=True):
        file = name + ".json"
        digest = digests[file]
        if row["id"] != name or row["targetRatio"] != ratio or not DIGEST.fullmatch(digest):
            raise ValueError("LOD receipt differs from requested level")
        mesh = parse_surface(checked_json(archive, file, digest), name)
        count = len(mesh.faces)
        if not 0 < count < previous or count != row["triangles"]:
            raise ValueError("LOD triangle count mismatch")
        if result and count > round(len(result[0].faces) * ratio):
            raise ValueError("LOD missed declared budget")
        previous = count
        result.append(mesh)
    return result
