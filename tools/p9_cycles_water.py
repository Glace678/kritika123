# 【模块职责】把单帧水面、布料与断裂几何组织成展示场景。
# 【上游入口与下游输出】从作业选择的模拟帧读取顶点与索引，通过场景组件输出图像。
# 【线程模型与不变量】帧与输出目录随本次 StudioRun；不修改模拟数据。
# 【安全修改指南（供人类与轻量 AI 阅读）】检查帧号、坐标轴和拓扑是否一致，实际画质需 Blender 渲染。
"""Water, cloth and fracture geometry.

Uses the shared Cycles scene and the same first-party data as the original job.
"""

import struct

from mathutils import Quaternion

from p9_cycles_scene import (
    Vector,
    b,
    ball,
    camera,
    colour,
    diamonds,
    face,
    hashlib,
    init,
    lights,
    line,
    math,
    mesh,
    np,
    pi,
    save,
)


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


def read_hydro_frame(run, frame):
    path = run.root / f"ultra_{frame:04d}.bin"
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


def water(run, frame):
    if run.job == "hydro-film":
        init(1152, 648, 5)
    else:
        init(960, 540, 36)
    raw, S, surf, rain, p, hair, centers, rot, byte = read_hydro_frame(run, frame)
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
    if run.job == "hydro-film":
        cam = b.context.scene.camera
        cam.location.x = 2.50 - 3.45 * ((frame - 1) / 120)
        face(cam, (0, 0.0, 0.95))
        cam.data.ortho_scale = 4.72 + 0.37 * math.cos((frame - 1) / 119 * pi)
    save(run,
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
