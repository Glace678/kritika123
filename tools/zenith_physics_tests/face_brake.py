# 【模块职责】以独立闭式转移矩阵验证移动观察点遇墙前的臂长与末速，同时保留无解和瞬移保护。
# 【上游入口与下游输出】调用当前相机 C 桥，核对任意种子、固定步率、平面几何及时序切换。
# 【线程模型与不变量】每个样本独立启动，不跳过被拒帧或把硬限制归入平滑过渡；不读取未来标记。
# 【安全修改指南（供人类与轻量 AI 阅读）】离散端点加球扫并非任意外部相机插值曲线的连续碰撞证明。
import math
import random

from camera_oracle import require
from zenith_physics_camera import Control, Frame, Pose, Triplet, geometry


def solution(length, velocity, target, dt):
    # 从 [偏差, 速度] 的二维状态转移矩阵按区间推进；切换点后使用另一常数。
    gap = length - target
    inward = gap > 0. or (gap == 0. and velocity > 0.)
    omega = 42. if inward else 5.5
    slope = velocity + omega * gap
    crossing = -gap / slope if slope else math.inf
    if 0. < crossing < dt:
        gap = 0.
        velocity = slope * math.exp(-omega * crossing)
        dt -= crossing
        omega = 5.5 if inward else 42.
    scale = math.exp(-omega * dt)
    x = dt * omega
    position = scale * ((1 + x) * gap + dt * velocity)
    speed = scale * (-omega * x * gap + (1 - x) * velocity)
    return target + position, speed


def compare(before, after, target, dt):
    length, speed = solution(before["length"], before["velocity"], target, dt)
    return max(abs(after["length"] - length), abs(after["velocity"] - speed))


def wall(x, y, z):
    points = []
    for i, j in ((-8, -2), (8, -2), (8, 7), (-8, 7)):
        points.append([float(x + i), float(y + j), float(z)])
    return dict(positions=points, triangles=((0, 1, 2), (0, 2, 3)))


def initial(native, room, seed):
    rng = random.Random(seed)
    length = rng.uniform(1.3, 3.4)
    dt = 1. / (30, 60, 120, 144, 240)[seed % 5]
    point = Triplet(0., 1., .283 + length)
    entry = Control(point, point, 0, 0, 6., .02, 8., 1.35, 1.5, 0., dt, 0.)
    pose = Pose()
    image = Frame()
    require(native.kpu_camera_step(room, entry, pose, image) == 1, "base wall")
    require(abs(pose.length - length) < 1.e-12, "first clearance")
    return entry, pose, image


def test(native, room, seed):
    control, pose, frame = initial(native, room, seed)
    first = bytes(pose)
    start = pose.length
    x = 42. * control.seconds
    drop = .45 * (start - .002) * (1. - (1. + x) * math.exp(-x))
    control.first[2] -= drop
    require(native.kpu_camera_step(room, control, pose, frame) == 1, "moving anchor rejected")
    require(not (frame.flags & 4) and frame.flags & 64, "missed braking step")
    length, speed = solution(start, 0., frame.limit, control.seconds)
    require(frame.limit > 0 and pose.eye[2] >= .28, "plane crossed")
    error = max(abs(pose.length - length), abs(pose.velocity - speed))
    require(abs(pose.length - (start - drop - .003)) < 1.e-11, "wrong inward endpoint")
    control.first[2] = .1
    old = bytes(pose), bytes(frame)
    require(native.kpu_camera_step(room, control, pose, frame) == -2, "initial overlap accepted")
    require(old == (bytes(pose), bytes(frame)), "rejection committed")
    control.first[2] = .29
    pose = Pose.from_buffer_copy(first)
    require(native.kpu_camera_step(room, control, pose, frame) == 1, "no emergency stop")
    require(frame.flags & 4 and not frame.flags & 64 and pose.eye[2] > .28, "lost emergency flag")
    return error, speed


def series(native):
    room = native.kpu_camera_create(geometry(wall(0., 0., 0.)))
    require(room, "wall geometry")
    errors = []
    rates = []
    try:
        for seed in range(10000):
            error, rate = test(native, room, seed)
            errors.append(error)
            rates.append(rate)
    finally:
        native.kpu_camera_release(room)
    return dict(
        cases=len(errors), overlaps=len(errors), emergency=len(errors),
        max_error=max(errors), max_end_speed=max(rates), min_end_speed=min(rates),
    )
