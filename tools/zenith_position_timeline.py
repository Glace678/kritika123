# 【模块职责】将真实练习状态投到延后显示时间；四时间戳估计偏置与抖动，三次 Hermite 再投影至地表。
# 【上游入口与下游输出】DuelCamera 传入米、米每秒、毫秒四元组和地图三角形高程；输出仅用于远端镜头。
# 【线程模型与不变量】每个时刻只用已到达的观测；视觉帧可回滚，历史事件不改变模拟、结算或本地操控。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止把片段演算冒充线上时钟。切换坐标系要重核地形边界与剖分。
import math

from zenith_physics import integer, number, vector
from zenith_duel_axes import world_xyz


HZ = 60
FRAME_MS = 1000. / HZ
MAX_DELAY = 75.
MAX_BACKSTEP = 9
SAMPLES = MAX_BACKSTEP + math.ceil(MAX_DELAY / FRAME_MS) + 3


class Clock:
    """C0、S1、S2、C3 分别是本端发出、远端收到、远端发出、本端收到的毫秒时间。"""

    def __init__(self):
        self.previous = None
        self.offset = 0.
        self.variance = 0.
        self.mean = 0.
        self.scatter = 0.

    def observe(self, stamps, generated):
        sent, remote, reply, arrived = vector(stamps, 4)
        if max(abs(t) for t in (sent, remote, reply, arrived, generated)) > 1e14:
            raise ValueError("clock millisecond magnitude")
        elapsed = arrived - sent
        propagation = elapsed - (reply - remote)
        if reply < remote or propagation < -1e-6 or not 0 <= elapsed <= 2000:
            raise ValueError("invalid clock observation")
        if self.previous is not None and arrived < self.previous:
            raise ValueError("observations must be in arrival order")
        if reply < generated - 1e-6 or reply - generated > 2000:
            raise ValueError("observation detached from game clock")
        offset = ((remote - sent) + (reply - arrived)) * .5
        delay = max(0., propagation * .5)
        noise = max(.25, delay) ** 2
        if self.previous is None:
            self.offset = offset
            self.variance = noise
            self.mean = delay
        else:
            self.update(offset, delay, noise, arrived - self.previous)
        self.previous = arrived
        jitter = math.sqrt(self.scatter)
        buffer_ms = max(25., min(MAX_DELAY, jitter * 2.2))
        return dict(offset_ms=self.offset, jitter_ms=jitter, delay_ms=buffer_ms,
                    arrival_ms=arrived, offset_variance_ms2=self.variance)

    def update(self, observation, delay, noise, elapsed):
        # 50 ppm 的本地漂移模型；Joseph 标量更新避免相近方差相减。
        predicted = self.variance + (.00005 * elapsed) ** 2
        gain = predicted / (predicted + noise)
        self.offset += gain * (observation - self.offset)
        self.variance = (1. - gain) ** 2 * predicted + gain * gain * noise
        delta = delay - self.mean
        self.mean += delta / 8.
        self.scatter = .875 * (self.scatter + .125 * delta * delta)


def timeline(options, count):
    first = number(options["first_server_tick_ms"])
    samples = options["timestamps_ms"]
    if not isinstance(samples, list) or len(samples) != count:
        raise ValueError("one clock observation per presentation tick")
    model = Clock()
    cursor = 1.
    values = []
    for i, sample in enumerate(samples):
        now = first + i * FRAME_MS
        state = model.observe(sample, now)
        estimate = state["arrival_ms"] + state["offset_ms"]
        # 已收到该帧即证明它已经生成。不可倒退，不可提前访问未来的权威状态。
        target = (max(now, estimate) - first - state["delay_ms"]) / FRAME_MS + 1.
        cursor = max(cursor, min(i + 1., target))
        state["target_tick"] = cursor
        values.append(state)
    return values


def hermite(p0, v0, p1, v1, u, duration):
    if not 0 <= u <= 1 or not duration > 0:
        raise ValueError("invalid presentation span")
    v = 1. - u
    p = (1. + 2. * u) * v * v
    q = (1. + 2. * v) * u * u
    left = duration * u * v * v
    right = -duration * u * u * v
    return [p * a + left * b + q * c + right * d for a, b, c, d in zip(p0, v0, p1, v1, strict=True)]


def terrain(ground, x, z):
    samples, width, rows, dx, dz = ground
    u = x / dx
    v = z / dz
    if not (0 <= u <= width - 1 and 0 <= v <= rows - 1):
        raise ValueError("remote presentation coordinate outside terrain")
    i = min(width - 2, int(u))
    j = min(rows - 2, int(v))
    sx = u - i
    sz = v - j
    offset = j * width + i
    b = samples[offset + 1]
    c = samples[offset + width]
    if sx + sz <= 1.:
        return (1. - sx - sz) * samples[offset] + sx * b + sz * c
    return (sx + sz - 1.) * samples[offset + width + 1] + (1. - sz) * b + (1. - sx) * c


class RemotePresentation:
    def __init__(self, options, ground, count):
        if not isinstance(options, dict) or ground is None:
            raise ValueError("presentation requires timing data and terrain")
        self.seat = integer(options.get("remote_seat", 1), 0, 1)
        self.clock = timeline(options, count)
        self.ground = ground
        self.ring = [None] * SAMPLES

    def point(self, tick):
        data = self.ring[tick % SAMPLES]
        if not data or data[0] != tick:
            raise ValueError("missing corrected display history")
        return data[1], data[2]

    def project(self, tick, snapshot, positions):
        state = self.clock[tick - 1]
        # 镜头已转换位置；这里仅把快照速度转换到相同的世界坐标。
        velocity = world_xyz(snapshot["actors"][self.seat]["velocity"])
        self.ring[tick % SAMPLES] = (tick, positions[self.seat], velocity)
        target = state["target_tick"]
        start = math.floor(target)
        stop = math.ceil(target)
        point, v0 = self.point(start)
        if start != stop:
            next_point, v1 = self.point(stop)
            point = hermite(point, v0, next_point, v1, target - start, 1. / HZ)
        x, y, z = point
        floor = terrain(self.ground, x, z)
        positions[self.seat] = [x, max(y, floor), z]
        return dict(**state, remote_seat=self.seat, sampled=positions[self.seat],
                    floor=floor, clipped=y < floor)
