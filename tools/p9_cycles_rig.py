# 【模块职责】测量角色绑定姿态、生成各 LOD 的比较图板。
# 【上游入口与下游输出】从已选择的网格、骨架与场景读取数据，输出测量和图板。
# 【线程模型与不变量】角色姿态测量局限于当前场景，不能缓存到另外一次作业。
# 【安全修改指南（供人类与轻量 AI 阅读）】检查骨骼空间、顶点归属和 LOD 切换；无 Blender 时仅声明组件验证。
"""Author pose/LOD measurements and panel rendering.

Uses the shared Cycles scene and the same first-party data as the original job.
"""

from p9_cycles_scene import (
    b,
    camera,
    colour,
    hashlib,
    init,
    json,
    label,
    lights,
    line,
    mesh,
    np,
    save,
    struct,
)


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


def draw_native_lod_row(run, row, key, scene, paper, frame, caption, ink, info):
    d = run.root / key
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


def native_lod(run):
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
        draw_native_lod_row(run, row, key, scene, paper, frame, caption, ink, info)
    lights(5)
    camera((0, -8, 0), (0, 0, 0), 6.77)
    save(run, "p9_r2_native_characters_lod_showcase", info)
