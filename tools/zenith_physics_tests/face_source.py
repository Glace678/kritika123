# 【模块职责】复核用户授权的面部原件、双解析网格、面部局部蒙皮和头部关节轨迹，再构造可复算镜位。
# 【上游入口与下游输出】两个受限清单、原件散列凭证和解析器目录，输出仅在内存使用的顶点和投影。
# 【线程模型与不变量】严格按原帧读取；只用同一角色和同一次动作。不得推测完整头部、道具或其它姿态。
# 【安全修改指南（供人类与轻量 AI 阅读）】相机位置使用训练地形和合成墙。不得导出几何、图像和逐骨变换。
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

from verify import ROOT, sha

sys.path[:0] = (str(ROOT / "tools"), str(ROOT), str(ROOT / "model_viewer_upgrade"))
from zenith.mesh.face_capture import FACE_BONE, FACE_CLIP, FACE_MESH, HEAD, capture_list
from zenith.mesh.face_rig import reconstruct
from zenith.mesh.rig import mesh_at
from zenith_physics import dispatch, register
from zenith_physics_camera import surface
from zenith_physics_capture import capture, joints, payload, require, selected
from face_brake import compare, wall
from face_gl import HEIGHT, WIDTH


GAPS = (.01, .37, .53, .66, .79, .87, 1.)
SUBJECT = FACE_BONE.removesuffix(".bone")
GROUND = "RgEvent_Training05.exportedmap"


def local_inputs(args):
    records, _ = selected(args.selection, (SUBJECT,))
    bone = payload(args.selection.parent, records[SUBJECT])
    assets, checks = capture_list(args.capture, (FACE_MESH, FACE_CLIP))
    stamps = dict(mesh=checks[FACE_MESH], clip=checks[FACE_CLIP], bone=records[SUBJECT]["sha256"])
    reference = json.loads(args.identity.read_bytes())["faceSourceSha256"]
    require(stamps == reference, "subject bundle differs from owner preview")
    require(FACE_MESH.startswith(SUBJECT + "_") and FACE_CLIP.startswith(SUBJECT + "_"), "owner")
    return assets[FACE_MESH], bone, assets[FACE_CLIP], stamps


def verify_mesh(directory, raw, motion):
    sys.path.insert(0, str(directory))
    import kritika_parser

    path = directory / "kritika_parser.py"
    require(Path(kritika_parser.__file__).resolve() == path, "parser source changed")
    decoded = kritika_parser.parse_mesh_bytes(raw)
    source = motion.source
    require(np.array_equal(source.positions, decoded["positions"]), "source positions")
    require(np.array_equal(source.faces.ravel(), decoded["indices"]), "source indices")
    require(source.has_skin and decoded["format"] == "0x000FE126", "unsupported pose")
    edges = Counter()
    for a, b, c in source.faces:
        for u, v in ((a, b), (b, c), (c, a)):
            edges[min(u, v), max(u, v)] += 1
    return dict(
        vertices=len(source.positions), triangles=len(source.faces), parser=sha(path),
        unpaired=sum(count == 1 for count in edges.values()), closed_head_verified=False,
    )


def observed(args):
    raw, bone, clip, identity = local_inputs(args)
    motion = reconstruct(raw, bone, clip, HEAD)
    model = verify_mesh(args.parser, raw, motion)
    labels, world, meta = capture(clip, joints(bone))
    frames = meta["frames"]
    require(motion.fps == meta["fps"] and frames == len(motion.skin), "frame origin")
    positions = np.asarray([mesh_at(motion, tick).positions for tick in range(frames)])
    head = world[:, labels.index(HEAD), :3, 3]
    require(np.isfinite(positions).all() and np.isfinite(head).all(), "nonfinite sampled subject")
    radii = np.linalg.norm(positions - head[:, None], axis=2).max(axis=1)
    fields = motion.report
    meta.update(
        identity=identity, model=model, head_radius_upper=float(radii.max()),
        max_vertex_motion=float(np.max(np.linalg.norm(positions - positions[0], axis=2))),
        face_dependencies=fields["faceDependencyBones"], weighted=fields["weightedBones"],
        nonfinite_outside_face=sum(item["components"] for item in fields["nonfiniteOutsideFace"]),
        bind_error=fields["bindResidual"], posed_sha256=hashlib.sha256(positions.astype("<f8")).hexdigest(),
    )
    terrain = args.selection.parent / "maps" / GROUND
    field, meta["map_sha256"] = surface(terrain)
    samples, width, height, dx, dz = field
    require((width, height) == (121, 101), "unexpected training field")
    origin = np.array((60 * dx, samples[50 * width + 60], 50 * dz))
    return meta, head + origin, positions + origin, radii, motion.source.faces, terrain


def command(api, terrain):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(required=True))
    options = ("physics", "camera", "--map", str(terrain), "--library", api.library._name)
    return parser.parse_args(options)


def trajectory(api, terrain, head, fps, gap, material=True):
    x, y = head[0, :2]
    barrier = float(head[:, 2].min()) - .28 - gap
    data = wall(x, y, barrier)
    data["frames"] = []
    if material:
        data["self_fade"] = dict(origin="bottom-left", height=HEIGHT)
    for i, point in enumerate(head):
        data["frames"].append(dict(
            first=point.tolist(), yaw=.15 * math.sin(.074 * i), pitch=-.06 + .06 * math.cos(.042 * i),
            length=2., minimum=.015, maximum=4., aspect=WIDTH / HEIGHT, fov_x=1.35, seconds=1. / fps,
        ))
    output = dispatch(api, data, command(api, terrain))
    require(output["terrain_sha256"] == sha(terrain) and output["explicit_triangles"] == 2, "native scene")
    return output["frames"], barrier


def regularity(rows, barrier, radii, fps):
    result = Counter()
    error = 0.
    margin = math.inf
    near = math.inf
    for tick, (row, radius) in enumerate(zip(rows, radii, strict=True)):
        pose, image = row["pose"], row["image"]
        result["hard"] += bool(image["flags"] & 4)
        result["inverse"] += bool(image["flags"] & 64)
        result["closes"] += not image["fade_mask"]
        result["opaque"] += image["fade_mask"] == (1 << 64) - 1
        if tick:
            error = max(error, compare(rows[tick - 1]["pose"], pose, image["limit"], 1 / fps))
        # 整个三角面位于所有顶点的凸包，径向误差以最远点保守上界核算。
        lower = pose["length"] - float(radius) - .28
        if image["fade_mask"]:
            margin = min(margin, lower)
        result["close_sphere"] += lower <= 0
        near = min(near, pose["eye"][2] - barrier)
    return dict(
        **result, arm_error=error, min_wall=near,
        min_visible_margin=margin if math.isfinite(margin) else None,
    )
