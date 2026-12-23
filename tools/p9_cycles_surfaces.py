# 【模块职责】生成面部距离场与作者制作的元素粒子展示。
# 【上游入口与下游输出】Cycles 作业分派调用表面组件，使用当前场景的几何、光照与材质。
# 【线程模型与不变量】临时取样仅用于当前帧，不更新原始模型与材质数据。
# 【安全修改指南（供人类与轻量 AI 阅读）】改变取样、晶体或着色时检查镜头坐标及材质绑定。
"""Signed-distance face and authored particle panels.

Uses the shared Cycles scene and the same first-party data as the original job.
"""

from p9_cycles_scene import (
    Vector,
    b,
    ball,
    camera,
    colour,
    diamonds,
    init,
    json,
    label,
    lights,
    line,
    math,
    mesh,
    np,
    pi,
    save,
)


def draw_sdf_projection(run, item, k, x, z):
    if not (run.root / item["path"]).is_file():
        raise ValueError("mask")
    tex = b.data.images.load(str(run.root / item["path"]))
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


def sdf(run):
    init(2304, 1440, 24)
    info = json.loads((run.root / "sdf.json").read_text())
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
        draw_sdf_projection(run, item, k, x, z)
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
    save(run,
        "p9_r2_anime_face_sdf_360",
        dict(source="Original demonstration geometry", views=info["maps"]["512"]),
    )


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


def effects(run):
    init(2560, 1440, 20)
    a = np.load(run.root / "display.npz")
    report = json.loads((run.root / "vfx.json").read_text())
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
    save(run, "p9_r2_vfx_curl_ribbon_elements", report)
