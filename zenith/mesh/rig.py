"""【模块职责】复用已存在的 FE126 动画解析器，逐字验证机主骨骼、动画与网格来源并计算本地姿势。
【上游入口与下游输出】只接受明确的同代机主描述及同一 ZIP 内精确成员；返回已测骨骼矩阵和预览姿势。
【线程模型与不变量】无临时资源解包、无游戏写回；不从未知原始 .anim 猜矩阵约定或表情。
【安全修改指南（供人类与轻量 AI 阅读）】动画未知版保持拒绝，正常与错散列对照同时复跑。
"""

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import PurePosixPath
import struct
import zipfile
import zlib

import numpy as np
from p9_native_clip import animation, pose, skeleton

from .native import MAX_FILE_BYTES, read_surface
from .oct import unit


@dataclass(frozen=True, slots=True)
class Motion:
    source: object
    skin: np.ndarray
    bone_names: tuple
    fps: float
    report: dict


ALLOWED_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
CHUNK_BYTES = 64 * 1024
MAX_DESCRIPTOR_BYTES = 8 * 1024 * 1024
MAX_TOTAL_EXTRACTED = 32 * 1024 * 1024


def require(valid, detail):
    if not valid:
        raise ValueError(detail)


def _read_member(bundle, entry):
    try:
        return bundle.read(entry)
    except (zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError("Corrupted or unreadable ZIP member") from exc


def _read_bounded_member(bundle, info, limit):
    require(info.compress_type in ALLOWED_COMPRESSION, "Unsupported bundle compression")
    require(limit >= 0 and info.file_size <= limit, "Bundle member exceeds byte limit")
    chunks = []
    total = 0
    try:
        with bundle.open(info, "r") as stream:
            while chunk := stream.read(CHUNK_BYTES):
                total += len(chunk)
                require(total <= limit, "Bundle member exceeds byte limit")
                require(total <= info.file_size, "Bundle member size mismatch")
                chunks.append(chunk)
            decomp = getattr(stream, "_decompressor", None)
            if decomp is not None and (not decomp.eof or decomp.unconsumed_tail):
                raise ValueError("Bundle member exceeds byte limit")
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError("Corrupted or oversized bundle member") from exc
    payload = b"".join(chunks)
    require(len(payload) == info.file_size, "Bundle member size mismatch")
    return payload


def _get_member(bundle, name):
    try:
        return bundle.getinfo(name)
    except KeyError as exc:
        raise ValueError("Missing archive member") from exc


def _parse_anim_header(header):
    require(isinstance(header, dict), "Invalid animation header")
    counts = header.get("counts")
    require(isinstance(counts, dict), "Invalid animation header")
    frame_count = counts.get("frame")
    require(type(frame_count) is int, "Invalid animation frames")
    fps_raw = header.get("fps")
    require(not isinstance(fps_raw, bool), "Unsourced clip frame rate")
    try:
        fps = float(fps_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Unsourced clip frame rate") from exc
    require(np.isfinite(fps) and 0 < fps <= 144.0, "Unsourced clip frame rate")
    return fps, frame_count


def _source_digests(files):
    digests = {}
    for name, info in files.items():
        require(isinstance(info, dict) and isinstance(info.get("sha256"), str), "Invalid member metadata")
        digests[name] = info["sha256"]
    return digests


def checked_member(bundle, directory, info, max_bytes=MAX_FILE_BYTES):
    require(isinstance(info, dict), "Invalid member descriptor")
    basename = info.get("filename")
    size = info.get("size")
    digest = info.get("sha256")
    require(isinstance(basename, str) and type(size) is int and isinstance(digest, str), "Invalid member metadata")
    file = PurePosixPath(basename)
    valid_file = file.name == basename and len(file.parts) == 1 and basename not in (".", "..")
    require(valid_file, "Unexpected member path")
    member = _get_member(bundle, str(directory / file))
    require(not member.is_dir() and member.file_size == size <= MAX_FILE_BYTES, "Unexpected member size")
    data = _read_bounded_member(bundle, member, min(MAX_FILE_BYTES, max_bytes))
    found = hashlib.sha256(data).hexdigest()
    require(found == digest, "Native asset does not match its descriptor")
    return data


def descriptor(bundle, name, max_bytes=MAX_DESCRIPTOR_BYTES):
    require(isinstance(name, str), "Provide the owner descriptor")
    path = PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts, "Use explicit in-archive safe member")
    require(name.endswith("_owner_rig_descriptor.json"), "Provide the owner descriptor")
    entry = _get_member(bundle, name)
    require(128 <= entry.file_size <= MAX_DESCRIPTOR_BYTES, "Unexpected descriptor size")
    data = _read_bounded_member(bundle, entry, min(MAX_DESCRIPTOR_BYTES, max_bytes))
    try:
        record = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid descriptor JSON") from exc
    require(isinstance(record, dict), "Descriptor root must be an object")
    require(isinstance(record.get("source_files"), dict), "Descriptor source_files must be an object")
    require(path.parent.name == record.get("character"), "Wrong directory for descriptor")
    return path.parent, record, hashlib.sha256(data).hexdigest()


def load(path, entry):
    remaining = MAX_TOTAL_EXTRACTED
    with zipfile.ZipFile(path, "r") as bundle:
        directory, record, checksum = descriptor(bundle, entry, max_bytes=min(MAX_DESCRIPTOR_BYTES, remaining))
        remaining -= _get_member(bundle, entry).file_size
        files = record["source_files"]
        for name in ("bone", "mesh", "anim"):
            require(name in files, "Absent sibling asset")
        bone = checked_member(bundle, directory, files["bone"], max_bytes=min(MAX_FILE_BYTES, remaining))
        remaining -= len(bone)
        mesh = checked_member(bundle, directory, files["mesh"], max_bytes=min(MAX_FILE_BYTES, remaining))
        remaining -= len(mesh)
        clip = checked_member(bundle, directory, files["anim"], max_bytes=min(MAX_FILE_BYTES, remaining))
        remaining -= len(clip)
    model = read_surface(mesh)
    require(len(bone) >= 8 and len(clip) >= 8, "Truncated FE126 binary payload")
    try:
        bones, parents, inverse, inspection = skeleton(bone, record["skeleton"], clip)
        header = record["animation"]["parsed_anim"]
        arrays, masks, tracks = animation(clip, header, bones)
    except (struct.error, IndexError, KeyError, TypeError) as exc:
        raise ValueError("Invalid native skeleton or animation payload") from exc
    require(model.has_skin and 0 <= int(model.bones.min()) <= int(model.bones.max()) < len(bones), "Unbound mesh")
    fps, frame_count = _parse_anim_header(header)
    source_sha = _source_digests(files)
    skin = pose(parents, *arrays) @ inverse
    require(skin.shape[0] == frame_count and np.isfinite(skin).all(), "Invalid animation frames")
    inspection.update(descriptorSha256=checksum, sourceSha256=source_sha,
                      fps=fps, frames=len(skin), boundBones=len(model.bones), animatedVectors=len(tracks),
                      dynamicTrackKeys=[int(np.count_nonzero(mask)) for mask in masks])
    return Motion(model, skin, tuple(bone["name"] for bone in bones), fps, inspection)


def posed(surface, transforms):
    if not surface.has_skin or transforms.ndim != 3 or transforms.shape[1:] != (4, 4):
        raise ValueError("Expected a verified skinned source and transform per bone")
    if surface.bones.max() >= len(transforms) or surface.bones.min() < 0:
        raise ValueError("Unresolved palette")
    if not np.isfinite(surface.positions).all():
        raise ValueError("Expected finite mesh positions")
    bound = transforms[surface.bones]
    if not np.isfinite(surface.weights).all() or not np.isfinite(bound).all():
        raise ValueError("Expected finite skin pose matrices")
    with np.errstate(over="ignore"):
        current = surface.weights @ bound.reshape(len(surface.bones), 16)
    matrices = current.reshape(len(surface.positions), 4, 4)
    if not np.isfinite(matrices).all():
        raise ValueError("Expected finite skin pose matrices")
    if not np.allclose(matrices[:, 3], [0, 0, 0, 1], rtol=0, atol=1e-6):
        raise ValueError("Nonaffine skin pose")
    linear = matrices[:, :3, :3]
    with np.errstate(over="ignore"):
        points = np.einsum("nji,ni->nj", linear, surface.positions) + matrices[:, :3, 3]
    if not np.isfinite(points).all():
        raise ValueError("Expected finite posed positions")
    try:
        rotate = np.swapaxes(np.linalg.inv(linear), 1, 2)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Singular skin pose matrix") from exc
    normals = unit(np.einsum("nji,ni->nj", rotate, surface.normals))
    return replace(surface, positions=points, normals=normals)


def mesh_at(motion, frame, surface=None):
    if type(frame) is not int or not 0 <= frame < len(motion.skin):
        raise ValueError("Frame outside verified clip")
    return posed(motion.source if surface is None else surface, motion.skin[frame])
