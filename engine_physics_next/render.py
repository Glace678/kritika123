# 【模块职责】用 Blender 渲染自制布料及水面诊断场景。
# 【上游入口与下游输出】读取离线帧快照，在指定目录渲染程序化模型和照明。
# 【线程模型与不变量】Blender 主场景顺序配置，不加载商业游戏模型，不替代物理数值测量。
# 【安全修改指南（供人类与轻量 AI 阅读）】更改场景后用现有离线快照另目录重渲染，对比帧号及边界。
"""blender -b --factory-startup -t 5 -P render.py -- snapshots renders
Original procedural test diorama. No closed-game capture or model required.
"""

from pathlib import Path
import bpy as b
from mathutils import Vector
import sys
import array
import json
import math
from hashlib import sha256

options = sys.argv[sys.argv.index("--") + 1 :]
data_root, out = map(Path, options[:2])
out.mkdir(exist_ok=True, parents=True)
receipts = []


def material(name, c, metal=0, rough=0.4, glow=0.0):
    mat = b.data.materials.new(name)
    mat.use_nodes = True
    node = mat.node_tree.nodes["Principled BSDF"]
    node.inputs["Base Color"].default_value = (*c, 1)
    node.inputs["Roughness"].default_value = rough
    node.inputs["Metallic"].default_value = metal
    node.inputs["Emission Color"].default_value = (*c, 1)
    node.inputs["Emission Strength"].default_value = glow
    return mat


def mesh(name, pos, faces, mat, smooth=True):
    block = b.data.meshes.new(name)
    block.from_pydata(pos, [], faces)
    block.update()
    obj = b.data.objects.new(name, block)
    b.context.collection.objects.link(obj)
    block.materials.append(mat)
    if smooth:
        for p in block.polygons:
            p.use_smooth = True
    return obj


def ball(p, scale, mat):
    b.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, location=p)
    obj = b.context.object
    obj.scale = scale
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def box(p, scale, mat, bevel=0.035):
    b.ops.mesh.primitive_cube_add(size=2, location=p)
    obj = b.context.object
    obj.scale = scale
    b.ops.object.transform_apply(location=False, rotation=False, scale=True)
    mod = obj.modifiers.new("Edge highlights", "BEVEL")
    mod.width = bevel
    mod.segments = 3
    obj.data.materials.append(mat)


def tube(path, mat, radius=0.007):
    cv = b.data.curves.new("thread", "CURVE")
    cv.dimensions = "3D"
    cv.bevel_depth = radius
    cv.bevel_resolution = 2
    line = cv.splines.new("POLY")
    line.points.add(len(path) - 1)
    for point, p in zip(line.points, path):
        point.co = (*p, 1)
    o = b.data.objects.new("filament", cv)
    cv.materials.append(mat)
    b.context.collection.objects.link(o)


def look(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def softbox(pos, color, energy, size, target=(0, 0, 0)):
    b.ops.object.light_add(type="AREA", location=pos)
    light = b.context.object
    light.data.shape = "DISK"
    light.data.size = size
    light.data.color = color
    light.data.energy = energy
    look(light, target)


def cloth(values):
    start = 65536 * 5 + 24000

    def xyz(i):
        x, y, z = values[i : i + 3]
        return x, z, y

    p = [xyz(start + 3 * i) for i in range(512)]

    def surface_quads():
        result = []
        for r in range(1, 16):
            for x in range(32):
                result.append(
                    (r * 32 + x, r * 32 + (x + 1) % 32, (r - 1) * 32 + (x + 1) % 32, (r - 1) * 32 + x)
                )
        return result

    faces = surface_quads()
    coat = material("Mulberry silk", (0.58, 0.026, 0.16), 0.34, 0.33)
    edge = material("Bronze piping", (1, 0.45, 0.059), 0.55, 0.25, 0.08)
    base = material("Carbon blue", (0.022, 0.044, 0.093), 0.47, 0.29)
    mesh("512-node XPBD skirt", p, faces, coat)
    for i in (0, 13, 15):
        tube(p[32 * i : 32 * (i + 1)] + [p[32 * i]], edge, 0.008)
    for i in range(0, 32, 4):
        tube(p[i::32], edge, 0.003)
    tube([xyz(start + 3072 + 3 * i) for i in range(24)], edge, 0.023)
    # Mechanical torso capsule and belt; the cloth data is unaltered.
    ball((0, 0, 1.35), (0.255, 0.255, 0.37), base)
    ball((0, 0, 1.79), (0.142, 0.14, 0.16), edge)
    for x in (-0.11, 0.11):
        ball((x, 0, 0.48), (0.10, 0.097, 0.49), base)
    for x in (-0.34, 0.34):
        ball((x, 0, 1.5), (0.08, 0.087, 0.08), edge)
    box((0, 0, -0.105), (5, 5, 0.1), base)
    tube(
        [
            (1.05 * math.sin(i * 0.02 * math.pi), 1.05 * math.cos(i * 0.02 * math.pi), 0.005)
            for i in range(101)
        ],
        edge,
    )
    return (1.78, -2.6, 1.6), (0, 0, 0.95), 31


def water(values, style):
    colors = [(0.018, 0.22, 0.29), (0.09, 0.13, 0.16), (0.021, 0.07, 0.11), (0.033, 0.027, 0.157)]
    blue = material("Wave mesh", colors[style], 0.72, 0.16 if style != 2 else 0.245)
    foam = material("Mist", (0.2, 0.83, 1), 0.15, 0.24, 0.75 if style == 3 else 0.22)
    rock = material("Wet basalt", (0.068, 0.073, 0.082), 0.23, 0.29)
    brass = material("Ember", (1, 0.22, 0.04), 0.17, 0.19, 3.4 if style in (1, 3) else 0.4)
    # Convert engine Y-up to Blender Z-up. Vertical exaggeration is for legibility.
    pv = [
        ((i % 256 - 128) * 0.05, (i // 256 - 128) * 0.05, h * 3.2) for i, h in enumerate(values[:65536])
    ]
    faces = [(i, i + 1, i + 257, i + 256) for i in range(65280) if i % 256 != 255]
    mesh("Shallow wave 256 squared", pv, faces, blue)
    white = material("Glint", (0.32, 0.89, 1), 0.44, 0.16, 0.42)
    q, tri = [], []
    for i in range(4000):
        k = 65536 * 5 + 6 * i
        x, y, z = values[k : k + 3]
        x -= 6.4
        z -= 6.4
        if i >= 440 and (style != 2 and i % 9):
            continue
        r = 0.013 if i < 440 else 0.006
        length = r * (9 if style == 2 else 1.6)
        l = len(q)
        q.extend(
            [
                (x + r, z, y),
                (x, z + r, y),
                (x - r, z, y),
                (x, z - r, y),
                (x, z, y + length),
                (x, z, y - length),
            ]
        )
        for a in range(4):
            tri.extend([(l + a, l + (a + 1) % 4, l + 4), (l + a, l + 5, l + (a + 1) % 4)])
    mesh("Ballistic particles", q, tri, white)
    box((2.38, -1.27, 0.025), (0.195, 1.25, 0.21), rock)
    # Shore geometry supplies a consistent reference for specular motion across frames.
    for j in range(14):
        x = -3.9 + j * 0.6
        z = 2.55 + 0.17 * math.sin(j)
        box((x, z, 0.0), (0.29, 0.36, 0.13 + 0.074 * math.cos(0.91 * j)), rock)
        if j % 4 == 1:
            box((x, z, 0.3), (0.075, 0.075, 0.25), rock)
            box((x, z, 0.62), (0.087, 0.087, 0.119), brass)
            box((x, z, 0.76), (0.148, 0.148, 0.026), rock)
    for j in range(4):
        tube([(-2.26 + j * 0.07, -0.54, 0.05), (-2.05 + j * 0.065, -0.53, 0.44 + j * 0.07)], foam, 0.015)
    return (2.53, -3.94, 2.85), (0, 0.30, 0.15), 46


def render(group, number, frame, style):
    b.ops.wm.read_factory_settings(use_empty=True)
    scene = b.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces = 3
    scene.cycles.seed = 170
    scene.render.resolution_x = 720
    scene.render.resolution_y = 450
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.view_transform = "AgX"
    scene.world = b.data.worlds.new("Sky")
    scene.world.color = [
        (0.22, 0.32, 0.45),
        (0.27, 0.091, 0.065),
        (0.055, 0.092, 0.14),
        (0.037, 0.019, 0.1),
    ][style]
    source = (data_root / f"{frame:04d}.bin").read_bytes()
    a = array.array("f", source[8:])
    pos, target, lens = cloth(a) if group == "cloth" else water(a, style)
    b.ops.object.camera_add(location=pos)
    cam = b.context.object
    scene.camera = cam
    cam.data.lens = lens
    look(cam, target)
    theme = [
        ((1, 0.91, 0.72), (0.22, 0.77, 1), 740),
        ((1, 0.26, 0.065), (0.87, 0.17, 0.12), 610),
        ((0.35, 0.57, 0.86), (0.22, 0.6, 0.91), 285),
        ((0.98, 0.052, 0.44), (0.019, 0.46, 1), 540),
    ]
    key, rim, power = theme[style]
    softbox((-2, 3.2, 3.9), key, power, 1.9)
    softbox((2.6, 0.7, 1.9), rim, 0.6 * power, 2.0)
    softbox((-2, -2, 3), (0.59, 0.8, 0.99), 0.43 * power, 3.1)
    file = out / f"{group}_{number:02d}.png"
    scene.render.filepath = str(file)
    b.ops.render.render(write_still=True)
    receipts.append(
        dict(
            file=file.name,
            frame=frame,
            source_sha256=sha256(source).hexdigest(),
            sha256=sha256(file.read_bytes()).hexdigest(),
            width=720,
            height=450,
            scene=group,
            style=style,
            blender=b.app.version_string,
            engine="CYCLES",
            device="CPU",
            samples=32,
            vertical_water_scale=3.2,
            denoise=False,
        )
    )
    (out / "P9_CYCLES.json").write_text(json.dumps(receipts, indent=2))


def terrace_grid():
    rows = []
    for row in range(8):
        height = .75 * (row >= 3)
        rows.append([.45 * (column >= 5) + height for column in range(13)])
    return rows


def telegraph_scene():
    # 原创台地，分格与 GroundParticles 使用同一低/高三角约定。此分支不读取原版文件。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vfx_engine_next"))
    from zenith_ground_telegraph import attach, strips, surface

    b.ops.wm.read_factory_settings(use_empty=True)
    scene = b.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 2
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 256
    scene.render.resolution_y = 160
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.world = b.data.worlds.new("Zenith telegraph sky")
    scene.world.color = (.28, .28, .28)
    ground = list(surface(terrace_grid(), .85, .85))
    points = []
    for face in ground:
        points.extend(face)
    faces = [(i, i + 1, i + 2) for i in range(0, len(points), 3)]
    mesh("Triangular terraces", points, faces, material("Slate", (.07, .08, .13)), smooth=False)
    kinds = ("circle", "ring", "sector", "beam", "cross")
    positions = ((2., 2.), (5., 2.), (8., 2.), (3.7, 4.05), (6.8, 4.05))
    colors = ((1., .2, .05), (.15, 1., .2), (.2, .4, 1.), (.9, .12, 1.), (1., .8, .1))
    for index, (kind, center, color) in enumerate(zip(kinds, positions, colors)):
        vertices, faces = attach(ground, strips(kind, center, index * .28))
        if not faces:
            raise ArithmeticError("empty rendered telegraph")
        mesh(kind, vertices, faces, material(kind, color, glow=2.), smooth=False)
    b.ops.object.camera_add(location=(5.1, -4.6, 12.2))
    camera = b.context.object
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 11.9
    look(camera, (5.1, 2.8, .2))
    softbox((5, 1, 9), (1, 1, 1), 1100, 8)
    picture = out / "zenith_ground_telegraph.png"
    if picture.exists() or picture.is_symlink():
        raise FileExistsError(picture)
    scene.render.filepath = str(picture)
    b.ops.render.render(write_still=True)


if options[2:] == ["--zenith-telegraph"]:
    telegraph_scene()
elif options[2:]:
    raise ValueError("Unsupported optional scene")
else:
    for group, frames in [
        ("water", [6, 14, 25, 42, 60, 77]),
        ("cloth", [6, 60, 111]),
        ("weather", [42] * 4),
    ]:
        for i, frame in enumerate(frames):
            render(group, i, frame, i if group == "weather" else 0)
