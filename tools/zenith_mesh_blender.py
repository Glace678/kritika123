"""【模块职责】用 Blender 4.3.2 的 CPU Cycles 重建私有输入三角网并渲染同视图 A/B 对照。
【上游入口与下游输出】接收离线编译的两个私有 NPZ，输出原件与处理后的分栏 PNG 和真实几何统计。
【线程模型与不变量】使用固定 CPU 样本和固定相机；仅以可验证几何喂给 Blender，不加载外部插件或贴图。
【安全修改指南（供人类与轻量 AI 阅读）】面向本机证据，不提交模型或渲染；升级 Blender 后重测像素与时延。
"""

import hashlib
import json
import os
from pathlib import Path
import sys
import time

import bpy
from mathutils import Vector
import numpy as np


def require(value, message):
    if not value:
        raise ValueError(message)


def pack(source, name, center, offset):
    with np.load(source, allow_pickle=False) as record:
        points = record["positions"]
        faces = record["indices"]
        shading = record["normals"]
    require(points.ndim == 2 and points.shape[1] == 3 and len(points) <= 65535, "Unexpected point block")
    require(faces.ndim == 2 and faces.shape[1] == 3 and 0 < len(faces) <= 65535, "Unexpected index block")
    require(np.isfinite(points).all() and np.isfinite(shading).all(), "Nonfinite mesh")
    local = (points - center)[:, [0, 2, 1]]
    local[:, 1] *= -1
    shade = shading[:, [0, 2, 1]].copy()
    shade[:, 1] *= -1
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(local.tolist(), [], faces.tolist())
    require(not mesh.validate(verbose=False), "Blender corrected the input topology")
    mesh.update()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    mesh.normals_split_custom_set_from_vertices(shade.tolist())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location.x = offset
    material = bpy.data.materials.new(name + " clay")
    material.diffuse_color = (.20, .53, .62, 1)
    obj.data.materials.append(material)
    bounds = np.ptp(points, axis=0)
    return obj, {"points": len(mesh.vertices), "triangles": len(mesh.polygons),
                 "bboxExtentSourceUnits": bounds.tolist(), "meshInputSha256": digest(source),
                 "minFaceArea": min(face.area for face in mesh.polygons)}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def aim(obj, focus):
    obj.rotation_euler = (Vector(focus) - obj.location).to_track_quat("-Z", "Y").to_euler()


def lighting(position, power, size):
    bpy.ops.object.light_add(type="AREA", location=position)
    obj = bpy.context.object
    obj.data.energy = power
    obj.data.shape = "DISK"
    obj.data.size = size
    aim(obj, (0., 0., 0.))


def scene_control(diagonal, size):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.cycles.use_denoising = False
    scene.render.resolution_x, scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 1
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.world = bpy.data.worlds.new("Local neutral lighting")
    scene.world.color = (.25, .25, .25)
    bpy.ops.object.camera_add(location=(0., -diagonal * 4.2, diagonal * .55))
    camera = bpy.context.object
    aim(camera, (0., 0., 0.))
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = diagonal * 2.72
    lighting((0., -diagonal * 2.6, diagonal * 3.5), diagonal**2 * 270, diagonal * 2.8)
    lighting((diagonal, diagonal * 1.8, diagonal * 1.5), diagonal**2 * 220, diagonal * 2.5)
    return scene


def render(source, refined, output):
    require(bpy.app.version == (4, 3, 2), "Require Blender 4.3.2, not a stub or alternate version")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with np.load(source, allow_pickle=False) as record:
        points = record["positions"]
    bounds = points.max(axis=0) - points.min(axis=0)
    center = (points.max(axis=0) + points.min(axis=0)) * .5
    diagonal = float(np.linalg.norm(bounds))
    require(diagonal > 0, "Mesh is empty")
    scene = scene_control(diagonal, (1440, 780))
    first, base = pack(source, "Source geometry", center, -diagonal * .69)
    second, upgraded = pack(refined, "Refined geometry", center, diagonal * .69)
    require(upgraded["triangles"] > base["triangles"] and first != second, "Nothing to compare")
    scene.render.filepath = str(output)
    begin = time.perf_counter_ns()
    bpy.ops.render.render(write_still=True)
    duration = time.perf_counter_ns() - begin
    require(output.is_file() and output.stat().st_size > 1024, "Rendered file missing")
    return dict(scope="private authorized assets; CPU Cycles, geometry only", engine=scene.render.engine,
                version=bpy.app.version_string, pid=os.getpid(), source=base, rounded=upgraded,
                renderNs=duration, pngSha256=digest(output), dimensions=[1440, 780],
                samples=scene.cycles.samples, threads=scene.render.threads)


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    source, refined, output = map(Path, args)
    require(not output.exists(), "Do not overwrite an earlier run")
    result = render(source, refined, output)
    with output.with_suffix(".json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
