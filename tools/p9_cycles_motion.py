# 【模块职责】为动作影片选帧、导入姿态及生成镜头。
# 【上游入口与下游输出】入口传入运行参数，姿态和场景组件为各镜头提供只读输入。
# 【线程模型与不变量】按本次帧区间顺序工作；不得把预览报告当真实影片。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整范围后验证首尾边界与角色姿态，用 Blender 实机区分渲染结果。
"""Motion-film frame selection, import and rendering.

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
    math,
    mesh,
    np,
    save,
)


def film_range(run):
    start, end = (int(x) for x in run.argv[3:5]) if len(run.argv) >= 5 else (1, 120)
    assert 1 <= start <= end <= 240
    return range(start, end + 1)


def import_pose_rig(run, s, row, key, ivory):
    meta = json.loads((run.root / key / "rig-audit.json").read_text())
    name = meta["clip"]
    file = run.root / key / (name + "_LOD0.glb")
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


def render_pose_frame(run, s, bodies, frame):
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
    save(run, f"pose_{frame:04d}", report)


def real_pose_film(run):
    init(1280, 720, 6)
    s = b.context.scene
    s.render.fps = 60
    ivory = colour("White", (0.58, 0.91, 1), emit=1.22)
    base = colour("Static backdrop", (0.008, 0.017, 0.029), 0.92)
    line_mat = colour("Divider", (0.063, 0.184, 0.261), 0.46, 0.33, 0.42)
    mesh("Rear plane", [(-6, 2, -4), (6, 2, -4), (6, 2, 4), (-6, 2, 4)], [(0, 1, 2, 3)], base)
    bodies = []
    for row, key in enumerate(("M_Warrior", "F_Rogue")):
        bodies.append(import_pose_rig(run, s, row, key, ivory))
    line([(0, -0.76, -0.84), (0, -0.76, 0.84)], line_mat, 0.002)
    lights(3.4)
    camera((0, -6, 0), (0, 0, 0), 3.65)
    for frame in film_range(run):
        render_pose_frame(run, s, bodies, frame)
