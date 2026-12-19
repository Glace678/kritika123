#!/usr/bin/env python3
"""Render actual P9 R2 QA outputs with Blender 4.3 Cycles, CPU-only, no HDRIs or outside assets."""

from pathlib import Path
import bpy as b
import json, sys, math, struct, hashlib
from mathutils import Vector, Quaternion
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1 :]
root = Path(argv[0]).resolve()
out = Path(argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
job = argv[2]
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


def save(name, info):
    s = b.context.scene
    p = out / (name + ".png")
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
    (out / (name + ".json")).write_text(json.dumps(info, indent=2) + "\n")


def diamonds(v, r, m):
    v = np.asarray(v)
    if not len(v):
        return
    unit = np.array([[1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0], [0, 0, 1.25], [0, 0, -1.25]])
    faces = np.array([[j, (j + 1) % 4, 4] for j in range(4)] + [[(j + 1) % 4, j, 5] for j in range(4)])
    points = (v[:, None, :] + unit[None, :, :] * np.asarray(r).reshape(-1, 1, 1)).reshape(-1, 3)
    links = (faces[None, :, :] + (np.arange(len(v)) * 6)[:, None, None]).reshape(-1, 3)
    mesh("Droplets", points.tolist(), links.tolist(), m)


def draw_hydro_cloth(p, hair, silk, gold, graphite, silver, bronze):
    # Separate display pedestals; the solver's positions are not overwritten.
    vertices = [(x - 1.03, z - 0.16, y) for x, y, z in p]

    def cloth_faces():
        result = []
        for i in range(32, 1024):
            for j in [i // 32 * 32 + (i + 1) % 32]:
                result.append((i, j, j - 32, i - 32))
        return result

    clothfaces = cloth_faces()
    mesh("XPBD", vertices, clothfaces, silk, True)
    for j in (0, 1, 29, 31):
        line(vertices[32 * j : 32 * j + 32] + [vertices[32 * j]], gold, 0.007)
    for j in range(0, 32, 4):
        line(vertices[j::32], gold, 0.0023)
    for j, chain in enumerate(hair):
        line([(x - 1.03, z - 0.16, y) for x, y, z in chain], gold if j % 6 == 0 else graphite, 0.012)
    ball((-1.03, -0.16, 1.36), (0.23, 0.16, 0.30), graphite)
    ball((-1.03, -0.16, 1.76), (0.168, 0.163, 0.218), silver)
    for x in (-1.29, -0.77):
        ball((x, -0.16, 1.46), (0.085, 0.08, 0.10), bronze)
    for x in (-1.16, -0.9):
        ball((x, -0.16, 0.52), (0.10, 0.093, 0.53), graphite)


def draw_hydro_fracture(frame, ox, oy, bronze, byte, raw, rot, centers, silver, jade, gold, local):
    if frame < 19:
        b.ops.mesh.primitive_cube_add(size=0.96, location=(ox, oy, 1.65))
        b.context.object.data.materials.append(bronze)
    else:
        for k in range(20):
            at = byte + k * (64 * 12 + 384 + 4 + 4 + 4 + 12 + 4)
            count, tris = struct.unpack_from("<ii", raw, at + 64 * 12 + 384)
            assert 4 <= count <= 64 and 4 <= tris <= 128, (k, count, tris)
            coords = np.frombuffer(raw, "<f4", count * 3, at).reshape(-1, 3)
            faces = np.frombuffer(raw, "u1", tris * 3, at + 768).reshape(-1, 3)[:, ::-1].tolist()
            q = Quaternion(rot[k + 1000])
            c = Vector(centers[1000 + k])
            body = mesh(
                "Shard",
                [local(c + q @ Vector(v)) for v in coords],
                faces,
                [silver, bronze, jade, gold][k % 4],
            )
            edge = body.modifiers.new("Beveled facets", "BEVEL")
            edge.width = 0.007
            edge.segments = 1


def read_hydro_frame(frame):
    path = root / f"ultra_{frame:04d}.bin"
    raw = path.read_bytes()
    assert struct.unpack_from("<I", raw)[0] == frame
    a = np.frombuffer(raw, "<f4", offset=8)
    S = 256**2
    surf = a[: 4 * S].reshape(4, 256, 256)
    rain = a[4 * S : 4 * S + 24000].reshape(3, -1).T
    i = 4 * S + 48000
    p = a[i : i + 3072].reshape(-1, 3)
    i += 6144
    hair = a[i : i + 1296].reshape(48, 9, 3)
    i += 2592
    B = 1020
    centers = a[i : i + 3 * B].reshape(3, -1).T
    i += 9 * B
    rot = a[i : i + 4 * B].reshape(-1, 4)
    byte = 8 + 4 * (i + 4 * B) + 4 * 12 * 52 + 5 * B + 16384 * 40
    return raw, S, surf, rain, p, hair, centers, rot, byte


def water(frame):
    if job == "hydro-film":
        init(1152, 648, 5)
    else:
        init(960, 540, 36)
    raw, S, surf, rain, p, hair, centers, rot, byte = read_hydro_frame(frame)
    bronze = colour("Ochre", (0.84, 0.27, 0.055), 0.26, 0.68, 0.05)
    silver = colour("Pewter", (0.21, 0.43, 0.6), 0.22, 0.86)
    gold = colour("Edge", (1, 0.5, 0.06), 0.3, 0.52, 0.28)
    jade = colour("Jade", (0.02, 0.45, 0.39), 0.24, 0.6)
    blue = colour("Wave", (0.023, 0.19, 0.245), 0.27, 0.61)
    glint = colour("Glint", (0.35, 0.85, 1), 0.26, 0.32, 0.52)
    froth = colour("Foam", (0.63, 0.9, 0.96), 0.31, 0.42, 0.15)
    silk = colour("Plum", (0.42, 0.023, 0.103), 0.27, 0.35)
    graphite = colour("Charcoal", (0.028, 0.034, 0.073), 0.29, 0.68)
    ox, oy = 0.77, 0.12

    def local(v):
        return (v[0] - 6.4 + ox, v[2] - 6.4 + oy, v[1])

    y, x = np.mgrid[:256, :256]
    pts = np.stack([(x - 128) * 0.05 + ox, (y - 128) * 0.05 + oy, 2.5 * surf[0]], axis=-1)
    indices = np.arange(S).reshape(256, 256)[:-1, :-1].reshape(-1)
    faces = indices[:, None] + [0, 1, 257, 256]
    obj = mesh("SWE 256 x 256", pts.reshape(-1, 3).tolist(), faces.tolist(), blue, True)
    obj.data.materials.append(froth)
    obj.data.polygons.foreach_set("material_index", (surf[3].ravel()[indices] > 0.063).astype("i"))
    draw_hydro_cloth(p, hair, silk, gold, graphite, silver, bronze)
    draw_hydro_fracture(frame, ox, oy, bronze, byte, raw, rot, centers, silver, jade, gold, local)
    drops = [local(v) for v in rain if abs(v[0] - 6.4) < 2.6 and abs(v[2] - 6.4) < 2.1 and v[1] < 2.3]
    diamonds(drops, 0.0085, glint)
    lights(4)
    camera((2.7, -7.7, 4.36), (0.0, 0.0, 0.95), 5.14)
    if job == "hydro-film":
        cam = b.context.scene.camera
        cam.location.x = 2.50 - 3.45 * ((frame - 1) / 120)
        face(cam, (0, 0.0, 0.95))
        cam.data.ortho_scale = 4.72 + 0.37 * math.cos((frame - 1) / 119 * pi)
    save(
        f"hydro_{frame:04d}",
        dict(
            frame=frame,
            source=hashlib.sha256(raw).hexdigest(),
            drawnDrops=len(drops),
            waveHeightScale=2.5,
            clothOffset=[-1.03, -0.16],
            waterOffset=[ox, oy],
            note="Rigid clutter hidden to reveal fracture.",
        ),
    )


if job == "physics":
    for n in (22, 15, 41, 64, 81, 109):
        water(n)


def measure_blender_pose(path, meta, scene):
    # Independently exercise Blender's real glTF armature/animation path and sample two poses.
    before = set(b.data.objects)
    b.ops.import_scene.gltf(filepath=str(path), import_shading="NORMALS")
    created = set(b.data.objects) - before
    body = next(
        ob for ob in created if ob.type == "MESH" and any(m.type == "ARMATURE" for m in ob.modifiers)
    )
    arm = next(ob for ob in created if ob.type == "ARMATURE")
    assert len(arm.data.bones) >= meta["bones"]

    def pose(t):
        scene.frame_set(t)
        obj = body.evaluated_get(b.context.evaluated_depsgraph_get())
        return np.array([tuple(obj.matrix_world @ k.co) for k in obj.data.vertices])

    pa = pose(0)
    pb = pose(6)
    displacement = float(np.linalg.norm(pb - pa, axis=1).max())
    assert np.isfinite(pa).all() and np.isfinite(pb).all() and displacement > 1e-4
    metrics = dict(
        bones=len(arm.data.bones),
        motionM=displacement,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    for ob in created:
        b.data.objects.remove(ob, do_unlink=True)
    return metrics


def draw_lod_panel(path, row, i, y, mat, ink, wire, paper):
    # Use bind coordinates for the grid, so every LOD and shell is directly comparable.
    raw = path.read_bytes()
    count = struct.unpack_from("<I", raw, 12)[0]
    data = json.loads(raw[20 : 20 + count])
    start = count + 28
    p = data["meshes"][0]["primitives"][0]

    def read(k, width=3, code="<f4"):
        acc = data["accessors"][k]
        offset = data["bufferViews"][acc["bufferView"]]["byteOffset"]
        return np.frombuffer(raw, code, acc["count"] * width, start + offset).reshape(-1, width)

    verts = read(p["attributes"]["POSITION"])
    normals = read(p["attributes"]["_SMOOTH_NORMAL"])
    faces = read(p["indices"], 1, "<u4").reshape(-1, 3)
    x = -2.40 + 1.60 * i
    origin = (verts.max(0) + verts.min(0)) * 0.5

    def transform(points):
        a = (points - origin) * [1.24, 1.63][row]
        return np.c_[x + a[:, 0], -a[:, 2], y - 0.08 + a[:, 1]]

    obj = mesh("LOD " + str(i), transform(verts).tolist(), faces.tolist(), mat, True)
    # Inverted hull with back-face culling by a geometry node and transparent shader.
    if not ink.get("ready"):
        node = ink.node_tree.nodes
        links = ink.node_tree.links
        mix = node.new("ShaderNodeMixShader")
        clear = node.new("ShaderNodeBsdfTransparent")
        geo = node.new("ShaderNodeNewGeometry")
        links.new(geo.outputs["Backfacing"], mix.inputs[0])
        links.new(clear.outputs[0], mix.inputs[1])
        links.new(node["Principled BSDF"].outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], node["Material Output"].inputs[0])
        ink["ready"] = True
    shell = mesh("Baked shell", transform(verts + 0.006 * normals).tolist(), faces.tolist(), ink)
    shell.visible_shadow = False
    edge = mesh("Triangulation", transform(verts + 0.0014 * normals).tolist(), faces.tolist(), wire)
    w = edge.modifiers.new("Triangle wire", "WIREFRAME")
    w.thickness = 0.0017
    w.use_even_offset = False
    label((x, -0.75, y - 0.62), f"LOD {i}    /    {len(faces)} TRI", paper, 0.084)


def draw_native_lod_row(row, key, scene, paper, frame, caption, ink, info):
    d = root / key
    meta = json.loads((d / "rig-audit.json").read_text())
    xy = np.array([0.65, -0.82])
    y = xy[row]
    name = meta["clip"]
    label((-3.19, -1, y + 0.56), name.upper().replace("_", "   /   "), paper, 0.105, anchor="LEFT")
    label(
        (3.17, -1, y + 0.56),
        str(meta["bones"]) + "  JOINTS     " + str(meta["frames"]) + "  FRAMES     /     SEEDED  UV  SEAMS",
        caption,
        0.064,
        anchor="RIGHT",
    )
    line([(-3.19, -0.8, y + 0.43), (3.2, -0.8, y + 0.43)], frame, 0.002)
    mat = colour("Velvet " + str(row), [(0.08, 0.29, 0.38), (0.51, 0.145, 0.117)][row], 0.29, 0.35)
    wire = colour("Wire " + str(row), [(0.3, 0.86, 0.95), (1, 0.53, 0.19)][row], 0.22, 0.26, 0.3)
    for i in range(4):
        path = d / (name + "_LOD" + str(i) + ".glb")
        info[path.name] = measure_blender_pose(path, meta, scene)
        draw_lod_panel(path, row, i, y, mat, ink, wire, paper)


def native_lod():
    import mathutils

    init(2560, 1440, 12)
    scene = b.context.scene
    cyan = colour("Archive", (0.25, 0.83, 0.96), emit=1.5)
    paper = colour("Ivory", (0.82, 0.91, 0.99), emit=1.4)
    caption = colour("Slate", (0.26, 0.48, 0.57), emit=1.1)
    ink = colour("Ink", (0.004, 0.009, 0.016), 0.91)
    frame = colour("Grid", (0.09, 0.22, 0.3), emit=0.65)
    label((-3.2, -1, 1.60), "KINETICS    /    NATIVE   CHARACTER    STUDIES", cyan, 0.135, anchor="LEFT")
    label(
        (3.2, -1, 1.60),
        "FE126     +     GLTF  2.0    /    UPPER   MESHES",
        caption,
        0.068,
        anchor="RIGHT",
    )
    info = {}
    for row, key in enumerate(("M_Warrior", "F_Rogue")):
        draw_native_lod_row(row, key, scene, paper, frame, caption, ink, info)
    lights(5)
    camera((0, -8, 0), (0, 0, 0), 6.77)
    save("p9_r2_native_characters_lod_showcase", info)


if job == "rig":
    native_lod()


def draw_sdf_projection(item, k, x, z):
    if not (root / item["path"]).is_file():
        raise ValueError("mask")
    tex = b.data.images.load(str(root / item["path"]))
    tex.colorspace_settings.name = "Non-Color"
    skin = colour("Band " + str(k), (0.99, 0.61, 0.48))
    nds = skin.node_tree.nodes
    con = skin.node_tree.links
    img = nds.new("ShaderNodeTexImage")
    img.image = tex
    ramp = nds.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.47
    ramp.color_ramp.elements[1].position = 0.53
    ramp.color_ramp.elements[0].color = (0.40, 0.087, 0.125, 1)
    ramp.color_ramp.elements[1].color = (1, 0.67, 0.39, 1)
    con.new(img.outputs["Color"], ramp.inputs["Fac"])
    glow = nds.new("ShaderNodeEmission")
    con.new(ramp.outputs["Color"], glow.inputs["Color"])
    con.new(glow.outputs[0], nds["Material Output"].inputs[0])
    # UV-mapped front shell; projection and vertical convention match the generated EDT texture.
    u, v = np.meshgrid(np.arange(121) / 120 * 2 * pi, np.arange(59) / 58 * 0.995)
    xx = np.sin(u) * v * 0.83 * (1 - 0.13 * np.maximum(0, np.cos(u) * v))
    zz = -np.cos(u) * 0.96 * v
    yy = -0.245 * np.sqrt(1 - v * v) - 0.035 * np.exp(-((xx / 0.08) ** 2 + ((zz + 0.19) / 0.18) ** 2))
    vertex = np.column_stack([x + 0.394 * xx.ravel(), yy.ravel(), z + 0.394 * zz.ravel()])
    j = np.arange(xx.size).reshape(xx.shape)[:-1, :-1].ravel()
    shell = mesh("Face", vertex.tolist(), (j[:, None] + [0, 1, 122, 121]).tolist(), skin, True)
    layer = shell.data.uv_layers.new(name="Projection")
    l = np.empty(len(shell.data.loops), dtype="i")
    shell.data.loops.foreach_get("vertex_index", l)
    uv = (np.c_[xx.ravel()[l], zz.ravel()[l]] * 0.5 + 0.5).astype("f")
    layer.data.foreach_set("uv", uv.ravel())


def draw_sdf_features(x, z, dark, ivory, mint, ink, text, rim):
    ball((x, 0.022, z + 0.024), (0.36, 0.105, 0.394), dark)
    ball((x, -0.13, z + 0.296), (0.282, 0.083, 0.104), dark)
    for side in (-1, 1):
        a = x + 0.135 * side
        ball((a, -0.231, z - 0.02), (0.066, 0.015, 0.079), ivory)
        ball((a, -0.246, z - 0.022), (0.044, 0.012, 0.065), mint)
        ball((a, -0.258, z - 0.014), (0.028, 0.009, 0.043), ink)
        ball((a - 0.014, -0.266, z + 0.011), (0.012, 0.005, 0.015), text)
        line(
            [
                (
                    a + side * (t - 0.5) * 0.16,
                    -0.258,
                    z + 0.042 + 0.021 * math.sin(t * pi) + t * 0.016,
                )
                for t in np.linspace(0, 1, 18)
            ],
            ink,
            0.009,
        )
        line(
            [
                (a + side * (t - 0.5) * 0.135, -0.228, z + 0.108 + math.sin(t * pi) * 0.02)
                for t in np.linspace(0, 1, 18)
            ],
            ink,
            0.005,
        )
        ball((x + side * 0.320, -0.115, z + 0.072), (0.048, 0.11, 0.25), dark)
        line(
            [
                (x + side * 0.325, -0.167, z + 0.16),
                (x + side * 0.361, -0.167, z - 0.04),
                (x + side * 0.303, -0.167, z - 0.17),
            ],
            rim,
            0.005,
        )
    line(
        [
            (x + (t - 0.5) * 0.115, -0.235, z - 0.152 - 0.018 * math.sin(pi * t))
            for t in np.linspace(0, 1, 20)
        ],
        ink,
        0.004,
    )
    for j in range(9):
        dx = (j - 4) * 0.061
        lenZ = 0.084 + 0.009 * (j % 3)
        ball((x + dx, -0.194, z + 0.258 - 0.07 * abs(j - 4) / 4), (0.058, 0.055, lenZ), dark)


def sdf():
    init(2304, 1440, 24)
    info = json.loads((root / "sdf.json").read_text())
    rim = colour("Rim", (0.22, 0.75, 0.76), emit=1.3)
    text = colour("Pearl", (0.9, 0.96, 0.99), emit=1.2)
    dark = colour("Marine", (0.011, 0.035, 0.09), 0.41, 0.12)
    ink = colour("Liner", (0.006, 0.004, 0.012), 0.3, 0)
    ivory = colour("White", (0.92, 0.91, 0.86), emit=0.4)
    mint = colour("Iris", (0.028, 0.51, 0.49), 0.23, 0.35, 0.3)
    label((-2.75, -0.75, 1.70), "SDF    /    360°   LIGHTING   STUDY", rim, 0.129, anchor="LEFT")
    label((2.75, -0.75, 1.70), "PROCEDURAL   HEAD     /     12   DIRECTIONS", text, 0.068, anchor="RIGHT")
    for i, item in enumerate(info["maps"]["512"]):
        x, z = (i % 4 - 1.5) * 1.43, 1.12 - 1.075 * (i // 4)
        k = item["degrees"]
        draw_sdf_projection(item, k, x, z)
        draw_sdf_features(x, z, dark, ivory, mint, ink, text, rim)
        label((x, -0.45, z - 0.505), ("%03d°" % k), text, 0.083)
        theta = math.radians(k)
        line(
            [
                (x + 0.44 * math.sin(a), 0.05, z + 0.44 * math.cos(a))
                for a in np.linspace(theta - 0.28, theta + 0.28, 18)
            ],
            rim,
            0.011,
        )
    lights(5)
    camera((0, -8, 0), (0, 0, 0), 5.85)
    save(
        "p9_r2_anime_face_sdf_360",
        dict(source="Original demonstration geometry", views=info["maps"]["512"]),
    )


if job == "face":
    sdf()


def draw_ice_crystals(x, gold):
    rng = np.random.default_rng(306)
    for _ in range(17):
        origin = Vector((x + rng.uniform(-0.56, 0.56), rng.uniform(-0.15, 0.3), -0.91))
        top = origin + Vector((rng.uniform(-0.33, 0.33), 0, rng.uniform(0.33, 1.95)))
        b.ops.mesh.primitive_cone_add(
            vertices=5,
            radius1=rng.uniform(0.048, 0.125),
            radius2=0,
            depth=(top - origin).length,
            location=(origin + top) * 0.5,
        )
        crystal = b.context.object
        crystal.rotation_euler = (top - origin).to_track_quat("Z", "X").to_euler()
        crystal.data.materials.append(gold)


def draw_element_sample(part, title, sub, rgb, bright, a, report, ink, dim):
    x = (part - 1.5) * 2.30
    gold = colour(title + " aura", rgb, 0.30, 0.67, 0.76)
    white = colour(title + " filament", bright, 0.18, 0.24, 3.25)
    dark = colour(title + " base", tuple(c * 0.23 for c in rgb), 0.19, 0.8, 0.07)
    select = a["kinds"] == part
    p = a["positions"][select].copy()
    age = a["age"][select]
    p[:, 0] += x
    p[:, 2] += 0.17
    valid = (abs(p[:, 0] - x) < 1.05) & (p[:, 2] > -0.94)
    pulse = 0.54 + 0.46 * np.cos((np.arange(len(p)) % 91) * 0.71)
    size = (0.004 + 0.009 * pulse) * (1 - age * 0.8)
    ring = np.arange(len(p)) % 4 == 1
    diamonds(p[valid & ring], size[valid & ring], white)
    diamonds(p[valid & ~ring], size[valid & ~ring], gold)
    if part == 1:
        draw_ice_crystals(x, gold)
    if part == 2:
        for i in range(report["lightningLines"]):
            path = a["bolt%d" % i] + [x, 0, 0.12]
            line(path, white, 0.012 if not i else 0.004)
    strip = a["ribbon"].copy() + [x, 0, 0.11]
    mesh(title + " transported strip", strip.reshape(-1, 3).tolist(), a["faces"].tolist(), gold, True)
    line(strip[:, 0], white, 0.007)
    line(strip[:, 1], white, 0.003)
    for r in (0.58, 0.74, 0.92):
        u = np.linspace(0, 2 * pi, 130)
        line(list(zip(x + r * np.cos(u), 0.49 * np.sin(u), -0.93 + 0.10 * np.sin(u))), gold, 0.005)
    ball((x, 0, -1.026), (0.923, 0.46, 0.065), dark)
    label((x, -1.3, -1.46), title, ink, 0.19)
    label((x, -1.3, -1.77), sub, gold, 0.105)
    if part < 3:
        line([(x + 1.15, -1.1, -1.79), (x + 1.15, -1.1, 1.57)], dim, 0.002)


def effects():
    init(2560, 1440, 20)
    a = np.load(root / "display.npz")
    report = json.loads((root / "vfx.json").read_text())
    bg = colour("Basalt", (0.012, 0.018, 0.035), 0.39, 0.32)
    ink = colour("Ivory", (0.77, 0.89, 1), 0.46, 0.0, 1.24)
    dim = colour("Grey", (0.19, 0.39, 0.51), 0.51, 0.1, 1.03)
    mesh("Night", [(-6, 0.9, -4), (6, 0.9, -4), (6, 0.9, 4), (-6, 0.9, 4)], [(0, 1, 2, 3)], bg)
    label((-4.51, -1.31, 2.16), "04   /   ELEMENTAL STUDIES", ink, 0.247, anchor="LEFT")
    label((4.5, -1.31, 2.12), "CURL FIELD     /     144 Hz", dim, 0.128, anchor="RIGHT")
    line([(-4.52, -1.28, 1.87), (4.52, -1.28, 1.87)], dim, 0.004)
    for part, (title, sub, rgb, bright) in enumerate(
        [
            ("WATER", "BALLISTICS", (0.02, 0.31, 0.84), (0.10, 0.82, 1)),
            ("ICE", "CRYSTAL", (0.04, 0.59, 0.62), (0.48, 1, 0.90)),
            ("STORM", "FRACTAL", (0.33, 0.06, 0.86), (0.83, 0.57, 1)),
            ("FIRE", "UPDRAFT", (0.97, 0.09, 0.012), (1, 0.59, 0.06)),
        ]
    ):
        draw_element_sample(part, title, sub, rgb, bright, a, report, ink, dim)
    line([(-4.52, -1.28, -2.025), (4.52, -1.28, -2.025)], dim, 0.004)
    label(
        (-4.52, -1.3, -2.28),
        "10,666 PARTICLES    /    144 RIBBON SEGMENTS    /    CATMULL-ROM",
        dim,
        0.107,
        anchor="LEFT",
    )
    label((4.52, -1.3, -2.28), "P9     R2    /    CPU", ink, 0.115, anchor="RIGHT")
    lights(4.2)
    camera((0, -9, 0), (0, 0, 0), 9.75)
    save("p9_r2_vfx_curl_ribbon_elements", report)


if job == "vfx":
    effects()


def film_range():
    start, end = (int(x) for x in argv[3:5]) if len(argv) >= 5 else (1, 120)
    assert 1 <= start <= end <= 240
    return range(start, end + 1)


def import_pose_rig(s, row, key, ivory):
    meta = json.loads((root / key / "rig-audit.json").read_text())
    name = meta["clip"]
    file = root / key / (name + "_LOD0.glb")
    prior = set(b.data.objects)
    b.ops.import_scene.gltf(filepath=str(file), import_shading="NORMALS")
    imported = set(b.data.objects) - prior
    g = next(o for o in imported if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers))
    skeleton = next(o for o in imported if o.type == "ARMATURE")
    action = skeleton.animation_data.action
    t0, t1 = action.frame_range
    assert t1 > t0
    for ob in imported:
        ob.hide_render = True
    s.frame_set(int(t0))
    ob = g.evaluated_get(b.context.evaluated_depsgraph_get())
    points = np.array([tuple(ob.matrix_world @ v.co) for v in ob.data.vertices])
    faces = [list(f.vertices) for f in ob.data.polygons]
    center = 0.5 * (points.max(0) + points.min(0))
    scale = 1.27 / max(np.ptp(points, axis=0))
    x = (-0.85, 0.85)[row]
    mat = colour("Ceramic " + key, [(0.04, 0.31, 0.41), (0.62, 0.126, 0.068)][row], 0.35, 0.5)
    glow = colour("Edge " + key, [(0.16, 0.86, 0.98), (1, 0.55, 0.18)][row], 0.25, 0.63, 0.48)
    drawn = mesh("Skin " + key, points.tolist(), faces, mat, True)
    edge = mesh("Cage " + key, points.tolist(), faces, glow)
    mod = edge.modifiers.new("Wire", "WIREFRAME")
    mod.thickness = 0.0017
    mod.use_even_offset = False
    body = (g, drawn, edge, x, t0, t1, center, scale)
    label((x, -1.28, -0.885), name.upper().replace("_", "  /  "), ivory, 0.047)
    label((x, -1.28, 0.89), str(meta["bones"]) + " JOINTS    /    NATIVE FE126", glow, 0.048)
    return body


def render_pose_frame(s, bodies, frame):
    p = (frame - 1) / 119
    report = {}
    for g, drawn, edge, x, t0, t1, center, scale in bodies:
        t = t0 + (t1 - t0) * p
        s.frame_set(int(t), subframe=t % 1)
        ob = g.evaluated_get(b.context.evaluated_depsgraph_get())
        pos = np.array([tuple(ob.matrix_world @ v.co) for v in ob.data.vertices])
        # Normalize framing, not the mesh deformation; display root motion in a small pedestal.
        delta = (pos.max(0) + pos.min(0)) * 0.5
        pos = (pos - 0.82 * delta - 0.18 * center) * scale
        yaw = 0.8 * (p - 0.5)
        pos = pos @ np.array(
            [[math.cos(yaw), -math.sin(yaw), 0], [math.sin(yaw), math.cos(yaw), 0], [0, 0, 1]]
        )
        pos[:, 0] += x
        assert np.isfinite(pos).all()
        for obj in (drawn, edge):
            obj.data.vertices.foreach_set("co", pos.astype("<f4").ravel())
            obj.data.update()
        report[drawn.name] = dict(
            sourceFrame=t, meshHash=hashlib.sha256(pos.astype("<f4").tobytes()).hexdigest()
        )
    save(f"pose_{frame:04d}", report)


def real_pose_film():
    init(1280, 720, 6)
    s = b.context.scene
    s.render.fps = 60
    ivory = colour("White", (0.58, 0.91, 1), emit=1.22)
    base = colour("Static backdrop", (0.008, 0.017, 0.029), 0.92)
    line_mat = colour("Divider", (0.063, 0.184, 0.261), 0.46, 0.33, 0.42)
    mesh("Rear plane", [(-6, 2, -4), (6, 2, -4), (6, 2, 4), (-6, 2, 4)], [(0, 1, 2, 3)], base)
    bodies = []
    for row, key in enumerate(("M_Warrior", "F_Rogue")):
        bodies.append(import_pose_rig(s, row, key, ivory))
    line([(0, -0.76, -0.84), (0, -0.76, 0.84)], line_mat, 0.002)
    lights(3.4)
    camera((0, -6, 0), (0, 0, 0), 3.65)
    for frame in film_range():
        render_pose_frame(s, bodies, frame)


if job == "pose-film":
    real_pose_film()
if job == "hydro-film":
    for frame in film_range():
        water(frame)


if job == "bone-ribbon":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from zenith_bone_ribbon import render
    render(argv[3:], globals())
