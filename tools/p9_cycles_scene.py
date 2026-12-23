# 【模块职责】创建本次 Blender 场景、相机、材质与基本几何。
# 【上游入口与下游输出】Cycles 演示作业共享本次运行上下文，只向本次指定路径输出。
# 【线程模型与不变量】不持久缓存上次的帧范围或目标目录；保持场景资源归属。
# 【安全修改指南（供人类与轻量 AI 阅读）】更动单位、相机或颜色时分别核对几何输入和生成参数。
"""Common Cycles session, camera, geometry and provenance.

Loaded by the existing Blender --python entry; command arguments and output paths are unchanged.
"""

from pathlib import Path
import bpy as b
import json, sys, math, struct, hashlib
from mathutils import Vector, Quaternion
import numpy as np

pi = math.pi


def init(width, height, samples=8):
    b.ops.wm.read_factory_settings(use_empty=True)
    s = b.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = samples
    s.cycles.max_bounces = 3
    s.cycles.sample_clamp_indirect = 3.0
    s.cycles.use_denoising = False
    s.cycles.use_adaptive_sampling = False
    s.cycles.seed = 613
    s.render.resolution_x = width
    s.render.resolution_y = height
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGB"
    s.world = b.data.worlds.new("Slate")
    s.world.color = (0.022, 0.034, 0.055)
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"


def colour(name, rgb, rough=0.32, metal=0, emit=0):
    t = b.data.materials.new(name)
    t.use_nodes = True
    t.diffuse_color = (*rgb, 1)
    bs = t.node_tree.nodes["Principled BSDF"].inputs
    for k, v in [
        ("Base Color", (*rgb, 1)),
        ("Metallic", metal),
        ("Roughness", rough),
        ("Emission Color", (*rgb, 1)),
        ("Emission Strength", emit),
    ]:
        bs[k].default_value = v
    return t


def mesh(name, v, f, t, smooth=False):
    data = b.data.meshes.new(name)
    data.from_pydata(v, [], f)
    data.update()
    data.materials.append(t)
    obj = b.data.objects.new(name, data)
    b.context.collection.objects.link(obj)
    if smooth:
        data.polygons.foreach_set("use_smooth", np.ones(len(f), dtype=bool))
    return obj


def ball(p, r, mat):
    b.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=18, location=p)
    ob = b.context.object
    ob.scale = r
    ob.data.materials.append(mat)
    for f in ob.data.polygons:
        f.use_smooth = True
    return ob


def line(pts, m, r=0.008):
    c = b.data.curves.new("filament", "CURVE")
    c.dimensions = "3D"
    c.bevel_depth = r
    c.bevel_resolution = 1
    path = c.splines.new("POLY")
    path.points.add(len(pts) - 1)
    for pt, p in zip(path.points, pts):
        pt.co = (*p, 1)
    ob = b.data.objects.new("filament", c)
    b.context.collection.objects.link(ob)
    c.materials.append(m)
    return ob


def face(o, at=(0, 0, 0)):
    o.rotation_euler = (Vector(at) - o.location).to_track_quat("-Z", "Y").to_euler()


def label(p, txt, m, size=0.075, rotation=(pi / 2, 0, 0), anchor="CENTER"):
    data = b.data.curves.new("specimen", "FONT")
    data.body = txt
    data.size = size
    data.space_character = 1.14
    data.align_x = anchor
    data.align_y = "CENTER"
    ob = b.data.objects.new("legend", data)
    b.context.collection.objects.link(ob)
    ob.location = p
    ob.rotation_euler = rotation
    ob.data.materials.append(m)
    return ob


def lights(scale):
    for pos, t, pow, size in [
        ((-0.65, -0.7, 1), (0.79, 0.93, 1), 450, 1.3),
        ((0.56, 0.57, 0.57), (0.14, 0.69, 1), 640, 0.6),
        ((0.92, -0.23, 0.07), (1, 0.47, 0.26), 350, 0.9),
    ]:
        b.ops.object.light_add(type="AREA", location=[x * scale for x in pos])
        o = b.context.object
        o.data.shape = "DISK"
        o.data.size = size * scale
        o.data.color = t
        o.data.energy = pow * (scale / 3) ** 2
        face(o, (0, 0, 0.6))


def camera(pos, target, ortho):
    b.ops.object.camera_add(location=pos)
    c = b.context.object
    b.context.scene.camera = c
    face(c, target)
    c.data.type = "ORTHO"
    c.data.ortho_scale = ortho


def save(run, name, info):
    s = b.context.scene
    p = run.out / (name + ".png")
    s.render.filepath = str(p)
    b.ops.render.render(write_still=True)
    info.update(
        engine=s.render.engine,
        device=s.cycles.device,
        samples=s.cycles.samples,
        blender=b.app.version_string,
        width=s.render.resolution_x,
        height=s.render.resolution_y,
        sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
    )
    (run.out / (name + ".json")).write_text(json.dumps(info, indent=2) + "\n")


def diamonds(v, r, m):
    v = np.asarray(v)
    if not len(v):
        return
    unit = np.array([[1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0], [0, 0, 1.25], [0, 0, -1.25]])
    faces = np.array([[j, (j + 1) % 4, 4] for j in range(4)] + [[(j + 1) % 4, j, 5] for j in range(4)])
    points = (v[:, None, :] + unit[None, :, :] * np.asarray(r).reshape(-1, 1, 1)).reshape(-1, 3)
    links = (faces[None, :, :] + (np.arange(len(v)) * 6)[:, None, None]).reshape(-1, 3)
    mesh("Droplets", points.tolist(), links.tolist(), m)
