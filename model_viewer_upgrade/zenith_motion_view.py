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

from zenith.mesh.dqs import deform
from zenith.mesh.face_capture import FACE_BONE, FACE_CLIP, FACE_MESH, HEAD, capture_list
from zenith.mesh.face_rig import reconstruct
from zenith.mesh.loose import calibrate, loose_motion, read_selected, selected_assets
from zenith.mesh.refine import refine
from zenith.mesh.rig import load, mesh_at, require

SESSIONS = OrderedDict()
MAX_ZIP = 8 * 1024 * 1024
ID = re.compile(r"^/zenith/pose/([0-9a-f]{32})/([0-9]{1,3})(?:/(lbs|dqs|dqs-life))?$")
LIFETIME = 1200
ATTACHMENTS = ("/zenith/motion/0", "/zenith/motion/1", "/zenith/motion/author-flat")


def clear_old():
    now = time.monotonic()
    for key, value in list(SESSIONS.items()):
        if now >= value[0]:
            del SESSIONS[key]


def model(blob, choice):
    require(0 < len(blob) <= MAX_ZIP, "Choose a bounded local ZIP")
    with zipfile.ZipFile(BytesIO(blob)) as archive:
        if choice == 2:
            from zenith_author_flat import load as load_author

            return open_session(load_author(archive))
        entries = archive.namelist()
        require(len(entries) <= 512 and len(entries) == len(set(entries)), "Ambiguous ZIP")
        choices = sorted(name for name in entries if name.endswith("_owner_rig_descriptor.json"))
        require(0 <= choice < len(choices) <= 2, "No such verified descriptor")
    return open_session(load(BytesIO(blob), choices[choice]))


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


def open_session(motion):
    require(len(motion.source.positions) <= 12000 and len(motion.source.faces) <= 20000, "Preview shape bound")
    refined, audit = refine(motion.source)
    token = secrets.token_hex(16)
    clear_old()
    while len(SESSIONS) >= 2:
        SESSIONS.popitem(last=False)
    SESSIONS[token] = (time.monotonic() + LIFETIME, motion, refined, audit)
    return token


def life_skin(motion, frame, mode):
    transforms = motion.skin[frame]
    if mode != "dqs-life":
        return transforms, 0
    require("authorLife" in motion.report, "No authorized author life track")
    pivot, poses = motion.report["authorLife"]
    combat, breath, gaze = poses[frame]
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
    return transforms @ changes, 1


def preview(token, frame, geometry, reference_frame, mode="lbs"):
    clear_old()
    if token not in SESSIONS:
        raise ValueError("Verified motion session expired")
    _, motion, refined, audit = SESSIONS[token]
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
    return {"source": geometry(body, reference), "refined": geometry(transformed, reference),
            "scope": scope, "audit": audit,
            "motion": {"token": token, "fps": motion.fps, "frame": frame,
                       "frames": motion.report["frames"], "method": mode, "faceOnly": face_only,
                       "authorDyeSource": dye_source, "authorLife": "authorLife" in motion.report,
                       "authorLifeWeight": life_weight}}



def temporal_subject(token):
    clear_old()
    entry = SESSIONS.get(token)
    require(entry is not None, "Temporal face session expired")
    motion = entry[1]
    require("faceDependencyBones" in motion.report, "Temporal photograph requires the authorized original face")
    return motion


def shutter_frame(token, frame, method, version):
    clear_old()
    entry = SESSIONS.get(token)
    require(entry is not None, "Verified motion session expired")
    _, motion, refined, _ = entry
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
