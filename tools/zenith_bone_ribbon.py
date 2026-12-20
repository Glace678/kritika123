# 【模块职责】用实际首方动画骨骼挂点驱动原生 240Hz 双边刀光，供离线 Blender 成片使用。
# 【上游入口与下游输出】显式本地 GLB、骨骼名和局部点；输出当前角色和同坐标系原生带状网格。
# 【线程模型与不变量】单进程只读输入；不写动画，不猜原版挂点，不把根节点位置当作挂点。
# 【安全修改指南】保留独立摘要与内嵌 GLB 限制；此视觉结果不是碰撞或游戏运行证明。

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import struct

import bpy
from mathutils import Vector
import numpy as np

from zenith_physics import bind
from zenith_physics_motion import trajectory


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned(path, expected, limit):
    require(path.is_file() and not path.is_symlink(), "expected explicit local file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit and sha256(data).hexdigest() == expected, "local input identity")
    return data


def internal_glb(raw):
    header, version, size, length, kind = struct.unpack_from("<4sIII4s", raw)
    require(header == b"glTF" and version == 2 and size == len(raw), "expected GLB 2")
    require(kind == b"JSON" and 0 < length <= min(2 << 20, size - 20), "GLB JSON range")
    manifest = json.loads(raw[20:20 + length])
    entries = manifest.get("images", []) + manifest.get("buffers", [])
    require(all("uri" not in entry for entry in entries), "only self-contained GLB data allowed")


def subject(path, expected, bone):
    internal_glb(pinned(path, expected, 8 << 20))
    prior = set(bpy.data.objects)
    result = bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    require("FINISHED" in result, "could not import authorized character")
    internal_glb(pinned(path, expected, 8 << 20))
    imported = set(bpy.data.objects) - prior
    rigs = [obj for obj in imported if obj.type == "ARMATURE"]
    require(len(rigs) == 1, "expected one character armature")
    rig = rigs[0]
    joint = rig.pose.bones.get(bone)
    require(joint is not None and joint.parent is not None, "select a real non-root joint")
    meshes = [obj for obj in imported if obj.type == "MESH"]
    require(bool(meshes) and all(any(mod.type == "ARMATURE" and mod.object == rig
                                    for mod in obj.modifiers) for obj in meshes), "character skin binding differs")
    animation = rig.animation_data
    require(animation is not None and animation.action is not None, "no active rig animation")
    return rig, animation.action


def sampling(scene, rig, bone, socket, action):
    fps = scene.render.fps / scene.render.fps_base
    require(fps in (24, 30, 40, 48, 60, 80, 120), "source rate must divide 240")
    start, stop = (round(point) for point in action.frame_range)
    require(all(abs(frame - exact) <= 1e-4 for frame, exact in zip((start, stop), action.frame_range)),
            "action must have integer source frames")
    require(3 <= stop - start + 1 <= 241, "need 3–241 source frames")
    result, origin = [], []
    for frame in range(start, stop + 1):
        scene.frame_set(frame)
        actual = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
        point = actual.matrix_world @ actual.pose.bones[bone].matrix @ socket
        require(all(isfinite(axis) and abs(axis) <= 1000 for axis in point), "invalid socket trajectory")
        result.append(list(point))
        origin.append(list(actual.matrix_world.translation))
    return result, origin, int(fps)


def options(args):
    parser = ArgumentParser(description="Render explicit authored character and bone-socket ribbon")
    for role in ("glb", "library"):
        parser.add_argument("--" + role, type=Path, required=True)
        parser.add_argument("--" + role + "-sha256", required=True)
    parser.add_argument("--bone", required=True)
    parser.add_argument("--offset", nargs=3, type=float, required=True)
    parser.add_argument("--source-fps", choices=(24, 30, 40, 48, 60, 80, 120), type=int, required=True)
    parser.add_argument("--groove-output", type=Path, help="write 240 Hz socket trace for the owned snow plane")
    parser.add_argument("--groove-plane", type=float, nargs=4, metavar=("X", "Y", "Z", "RADIUS"),
                        help="owned flat ground center and square half-side in Blender world")
    return parser.parse_args(args)


def export_groove(opt, samples):
    require(opt.groove_plane is not None and opt.groove_output.suffix == ".json",
            "Choose a new .json output and explicit author plane")
    x, y, z, radius = opt.groove_plane
    require(all(isfinite(v) and abs(v) <= 1000 for v in (x, y, z)) and 1 <= radius <= 12,
            "Author plane bounds")
    points = [[row.center[0] - x, row.center[2] - z, y - row.center[1]] for row in samples]
    require(len(points) <= 1025 and all(abs(v) <= 1024 for point in points for v in point), "Trace bounds")
    payload = dict(schema="zenith-owned-socket-groove-v1", fps=240, radius=radius, samples=points,
                   sourceSha256=opt.glb_sha256, nativeSha256=opt.library_sha256, bone=opt.bone)
    with opt.groove_output.open("x", encoding="utf-8") as target:
        json.dump(payload, target, allow_nan=False)


def render(args, studio):
    opt = options(args)
    require(all(isfinite(axis) and abs(axis) <= 10 for axis in opt.offset), "socket offset out of scope")
    native_before = pinned(opt.library, opt.library_sha256, 8 << 20)
    native = bind(opt.library).library
    require(pinned(opt.library, opt.library_sha256, 8 << 20) == native_before, "native artifact changed")
    studio["init"](512, 384, 4)
    scene = bpy.context.scene
    scene.render.fps = opt.source_fps
    rig, action = subject(opt.glb, opt.glb_sha256, opt.bone)
    points, origin, fps = sampling(scene, rig, opt.bone, Vector(opt.offset), action)
    intervals = (len(points) - 1) * (240 // fps)
    samples = trajectory(native, points, [0., 0., 1.], 240, intervals, .026, fps)
    if opt.groove_output is not None:
        export_groove(opt, samples)
        return
    vertices = []
    for sample in samples:
        vertices.extend((tuple(sample.left), tuple(sample.right)))
    quads = [(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2) for i in range(intervals)]
    material = studio["colour"]("240 Hz authored socket", (1., .14, .018), emit=4.)
    obj = studio["mesh"]("Native ribbon", vertices, quads, material)
    expected_vertices = 2 * (intervals + 1)
    require(len(obj.data.polygons) == intervals and len(obj.data.vertices) == expected_vertices,
            "ribbon geometry not created")
    extent = np.asarray(vertices)
    target = Vector((extent.max(0) + extent.min(0)) * .5)
    offset = Vector((0., -4., 2.6))
    studio["lights"](3.2)
    studio["camera"](target + offset, target, max(1., float(np.linalg.norm(np.ptp(extent, axis=0))) * 1.5))
    studio["save"]("p14_bone_ribbon", dict(
        scope="owned character and attachment only", assetSha256=opt.glb_sha256,
        nativeSha256=opt.library_sha256, bone=opt.bone, sourceRate=fps, nativeRate=240, socket=opt.offset,
        sourcePoints=points, objectOrigins=origin, nativeSamples=len(samples), quads=len(obj.data.polygons)))
