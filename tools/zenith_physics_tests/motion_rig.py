# 【模块职责】只读复算已核定的手部和头部轨迹，分别测量世界法向变化、绕切线扭转和控制帧误差。
# 【上游入口与下游输出】加载两对 FE126 骨架、动作文件，通过原生轨迹接口计算后只保留统计与哈希。
# 【线程模型与不变量】同一组原始帧既用于 240 Hz 也用于 480 Hz，不用插值后的姿态冒充原始采样点。
# 【安全修改指南（供人类与轻量 AI 阅读）】这些为局部身体标记，不等同于装备节点或真实客户端显示。
import hashlib
import numpy as np

from zenith_physics_motion import trajectory
from zenith_physics_rig import load_rig


def dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def measure(native, track, source_hz, rate):
    stride = rate // source_hz
    intervals = stride * (len(track) - 1)
    rows = trajectory(native, track.tolist(), [0., 0., 1.], rate, intervals, .025, source_hz)
    center = np.array([r.center[:] for r in rows])
    tangent = np.array([r.tangent[:] for r in rows])
    normal = np.array([r.normal[:] for r in rows])
    a = normal[:-1]
    b = normal[1:]
    turn = dot(tangent[:-1], tangent[1:])
    factor = dot(a, tangent[1:]) / (1 + turn)
    reference = a - factor[:, None] * (tangent[:-1] + tangent[1:])
    twist = np.arctan2(dot(tangent[1:], np.cross(reference, b)), dot(reference, b))
    angular = np.rad2deg(np.arccos(np.clip(dot(a, b), -1., 1.)))
    delta = np.linalg.norm(track - center[::stride], axis=1)
    if not np.isfinite(twist).all() or max(delta) >= 1.e-10:
        raise ArithmeticError("unmatched source cadence or singular rotation")
    return dict(
        source_hz=source_hz, rate=rate, samples=len(rows), distance=rows[-1].distance,
        maximum_world_angle_deg=float(np.max(angular)),
        maximum_axial_twist_deg=float(np.max(abs(np.rad2deg(twist)))),
        keyframe_error=float(max(delta)), sample_sha256=hashlib.sha256(bytes(rows)).hexdigest(),
    )


def motion_stats(native, path):
    reports = []
    for index in (0, 1):
        labels, world, checks = load_rig(path, index)
        if checks["source_hz"] != 30:
            raise ValueError("unexpected source cadence")
        rows = []
        for name in ("Bip01 L Hand", "Bip01 R Hand", "Bip01 Head"):
            points = world[:, labels.index(name), :3, 3]
            for rate in (240, 480):
                rows.append(dict(marker=name, **measure(native, points, 30, rate)))
        reports.append(dict(checks=checks, marker_tracks=rows))
    return reports
