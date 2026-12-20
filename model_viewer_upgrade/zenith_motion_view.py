"""【模块职责】把有机主描述的真实动画帧以短期内存会话提供给本机查看器的定格面板。
【上游入口与下游输出】p9_workshop 从显式选择的本地 ZIP 接收两种预览槽；不得访问文件路径或导出私有数据。
【线程模型与不变量】工坊串行调度；只缓存两个刚验证会话，证书失效会明确拒绝。
【安全修改指南（供人类与轻量 AI 阅读）】保持只读、短期缓存和同代描述验算；普通动作不称为表情。
"""

from collections import OrderedDict
from io import BytesIO
import re
import secrets
import time
import zipfile

import numpy as np
from numpy import array_equal

from zenith.mesh.dqs import deform, rigid_palette
from zenith.mesh.face_capture import FACE_BONE, FACE_CLIP, FACE_MESH, HEAD, capture_list
from zenith.mesh.face_rig import reconstruct
from zenith.mesh.loose import calibrate, loose_motion, read_selected, selected_assets
from zenith.mesh.refine import refine
from zenith.mesh.rig import load, mesh_at, require

MAX_ZIP = 8 * 1024 * 1024
ID = re.compile(r"^/zenith/pose/([0-9a-f]{32})/([0-9]{1,3})(?:/(lbs|dqs|dqs-life))?$")
LIFETIME = 1200
ATTACHMENTS = ("/zenith/motion/0", "/zenith/motion/1", "/zenith/motion/author-flat")


class MissingMotion(ValueError):
    pass


class MotionCache:
    """Budget resident array payloads, not Python metadata or transient workspace."""

    def __init__(self, limit=None):
        self.limit = limit
        self.sessions = OrderedDict()
        self.bytes = 0

    def evict(self, token):
        self.bytes -= self.sessions.pop(token)[4]

    def clear_old(self):
        now = time.monotonic()
        for token, entry in list(self.sessions.items()):
            if now >= entry[0]:
                self.evict(token)

    def retain(self, motion, refined, audit):
        cost = resident_bytes(motion, refined) if self.limit is not None else 0
        require(self.limit is None or cost <= self.limit, "Motion exceeds retained array budget")
        self.clear_old()
        while len(self.sessions) >= 2 or self.over_budget(cost):
            self.evict(next(iter(self.sessions)))
        token = secrets.token_hex(16)
        self.sessions[token] = (time.monotonic() + LIFETIME, motion, refined, audit, cost)
        self.bytes += cost
        return token

    def over_budget(self, extra):
        return self.limit is not None and self.bytes + extra > self.limit

    def get(self, token):
        self.clear_old()
        if token not in self.sessions:
            raise MissingMotion("Verified motion session expired")
        return self.sessions[token]


ARRAY_FIELDS = ("positions", "normals", "faces", "uv", "weights", "bones", "materials")


def resident_bytes(motion, refined):
    buffers = {}
    arrays = [motion.skin]
    for surface in (motion.source, refined):
        arrays.extend(getattr(surface, key) for key in ARRAY_FIELDS)
    if "authorLife" in motion.report:
        arrays.append(motion.report["authorLife"][0])
    for array in arrays:
        while isinstance(array.base, np.ndarray):
            array = array.base
        buffers[id(array)] = array.nbytes
    return sum(buffers.values())


DEFAULT = MotionCache()
SESSIONS = DEFAULT.sessions  # Legacy local smoke helpers clear only the unmetered cache.


def cache_for(server):
    return getattr(server, "zenith_motion_cache", DEFAULT)


def model(blob, choice, cache=DEFAULT):
    require(0 < len(blob) <= MAX_ZIP, "Choose a bounded local ZIP")
    with zipfile.ZipFile(BytesIO(blob)) as archive:
        if choice == 2:
            from zenith_author_flat import load as load_author

            return open_session(load_author(archive), cache)
        entries = archive.namelist()
        require(len(entries) <= 512 and len(entries) == len(set(entries)), "Ambiguous ZIP")
        choices = sorted(name for name in entries if name.endswith("_owner_rig_descriptor.json"))
        require(0 <= choice < len(choices) <= 2, "No such verified descriptor")
    return open_session(load(BytesIO(blob), choices[choice]), cache)


def authority(selection, reference, mesh, bone, clip):
    calibration = calibrate(reference)
    directory, entries = selected_assets(selection)
    motion = loose_motion(directory, entries, mesh, bone, clip)
    return motion, calibration


def face_authority(selection, reference, capture):
    calibration = calibrate(reference)
    directory, entries = selected_assets(selection)
    bone = read_selected(directory, entries[FACE_BONE], ".bone")
    assets, checks = capture_list(capture, (FACE_MESH, FACE_CLIP))
    motion = reconstruct(assets[FACE_MESH], bone, assets[FACE_CLIP], HEAD)
    motion.report["sourceSha256"] = {"mesh": checks[FACE_MESH], "clip": checks[FACE_CLIP],
                                     "bone": entries[FACE_BONE]["sha256"]}
    return motion, calibration


def open_session(motion, cache=DEFAULT):
    require(len(motion.source.positions) <= 12000 and len(motion.source.faces) <= 20000, "Preview shape bound")
    refined, audit = refine(motion.source)
    return cache.retain(motion, refined, audit)


def chest_pitch(pivot, angle):
    c, s = np.cos(angle), np.sin(angle)
    transform = np.eye(4)
    rotation = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    transform[:3, :3] = rotation
    transform[:3, 3] = pivot - rotation @ pivot
    return transform


def life_skin(motion, frame, mode):
    transforms = motion.skin[frame]
    if mode != "dqs-life":
        return transforms, 0
    require("authorLife" in motion.report, "No authorized author life track")
    pivots, poses = motion.report["authorLife"]
    pose = poses[frame]
    combat, breath, gaze = pose[:3]
    has_pitch = len(pose) == 4
    pivot = pivots[1] if has_pitch else pivots
    if combat:
        return transforms, 0
    w, x, y, z = gaze
    rotation = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    changes = np.repeat(np.eye(4)[None], 2, axis=0)
    lift = np.array([0, breath, 0])
    changes[0, :3, 3] = lift
    changes[1, :3, :3] = rotation
    changes[1, :3, 3] = pivot - rotation @ pivot + lift
    if has_pitch and pose[3]:
        changes = chest_pitch(pivots[0], pose[3]) @ changes
    return transforms @ changes, 1


def gpu_author_skin(source, skin, reference):
    # Uniforms operate in the same normalized preview space as the existing packed CPU result.
    center, size = reference
    transforms = skin[source.bones].copy()
    transforms[:, :3, 3] = (transforms[:, :3, :3] @ center + transforms[:, :3, 3] - center) / size
    real, dual, _ = rigid_palette(transforms)
    weights = source.weights
    # Stable ordering preserves the exact same strongest-bone reference and ties as CPU DQS.
    slots = np.argsort(-weights, axis=1, kind="stable")[:, :4]
    values = np.take_along_axis(weights, slots, axis=1)
    pad = ((0, 0), (0, 4 - slots.shape[1]))
    return dict(rest=((source.positions - center) / size).ravel().tolist(),
                normals=source.normals.ravel().tolist(), weights=np.pad(values, pad).ravel().tolist(),
                slots=np.pad(slots, pad).ravel().tolist(), real=real.ravel().tolist(),
                dual=dual.ravel().tolist())


def preview(token, frame, geometry, reference_frame, mode="lbs", cache=DEFAULT):
    _, motion, refined, audit, _ = cache.get(token)
    reference = reference_frame(motion.source.positions)
    face_only = "faceDependencyBones" in motion.report
    life_weight = 0
    if mode == "lbs":
        body = mesh_at(motion, frame)
        transformed = mesh_at(motion, frame, refined)
    elif mode in ("dqs", "dqs-life") and not face_only and 0 <= frame < len(motion.skin):
        skin, life_weight = life_skin(motion, frame, mode)
        body, _ = deform(motion.source, skin)
        transformed, _ = deform(refined, skin)
    else:
        raise ValueError("Motion mode or frame unsupported")
    if motion.report.get("authorFlat"):
        scope = "author-flat offline skinning; not original FE126 animation"
    elif face_only:
        scope = "verified dependencies for original face only; no full-body, game engine or authored lighting"
    else:
        scope = "verified offline skinning preview, not a change to the game"
    dye_source = None
    if motion.report.get("authorFlat") and mode == "dqs" and array_equal(body.faces, motion.source.faces):
        dye_source = motion.report["sourceSha256"]["mesh"]
    data = {"source": geometry(body, reference), "refined": geometry(transformed, reference),
            "scope": scope, "audit": audit,
            "motion": {"token": token, "fps": motion.fps, "frame": frame,
                       "frames": motion.report["frames"], "method": mode, "faceOnly": face_only,
                       "authorDyeSource": dye_source, "authorLife": "authorLife" in motion.report,
                       "authorLifeWeight": life_weight}}
    if dye_source and 0 < len(motion.source.bones) <= 16 and len(motion.source.positions) <= 4096:
        data["source"]["gpuAuthorSkin"] = gpu_author_skin(motion.source, skin, reference)
    if cache.limit is not None:
        data["motionCache"] = {"arrayBytes": cache.bytes, "maxArrayBytes": cache.limit,
                               "sessions": len(cache.sessions)}
    return data



def temporal_subject(token, cache=DEFAULT):
    motion = cache.get(token)[1]
    require("faceDependencyBones" in motion.report, "Temporal photograph requires the authorized original face")
    return motion


def shutter_frame(token, frame, method, version, cache=DEFAULT):
    _, motion, refined, _, _ = cache.get(token)
    require(0 <= frame < len(motion.skin), "Frame outside verified clip")
    require(version in ("source", "refined"), "Unsupported diagnostic mesh")
    require(method in ("lbs", "dqs"), "Unsupported diagnostic skinning")
    if method == "dqs":
        require("faceDependencyBones" not in motion.report, "Original face requires LBS")
    surface = motion.source
    if version == "refined":
        surface = refined
    require(len(surface.positions) <= 12000 and len(surface.faces) <= 20000, "Diagnostic mesh bound")
    # Freeze only this frame and the selected topology; do not retain the archive or full clip.
    return surface, motion.skin[frame].copy(), method, motion.source.positions.copy()
