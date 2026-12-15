# 【模块职责】用三维 Bridson 环壳提议、断开域重新播种和八米体素约束控制环境补全密度。
# 【上游入口与下游输出】输入有真实依据的候选球支撑域与原生发射器；给出按入选顺序排列的 float32 实例。
# 【线程模型与不变量】所有拒绝判据在单精度落地后重算；原有对象不动，同类零熵体素也不可占用。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改半径或生态档预算请复跑 test_zenith_effects.py，核对逐对距离和每一视角的片元上界。

from dataclasses import dataclass
from itertools import product
import math
from random import Random
from struct import pack, unpack

from zenith_effect_map import cell


@dataclass(frozen=True)
class Support:
    slot: int
    center: tuple
    radius: float
    family: str
    template: int


@dataclass(frozen=True)
class Instance:
    support: Support
    xyz: tuple


def rounded(point):
    if len(point) != 3 or any(not math.isfinite(x) or abs(x) > 1e6 for x in point):
        raise ValueError("out of scene")
    return unpack("<3f", pack("<3f", *point))


def offsets(point, step, count):
    center = tuple(math.floor(value / step) for value in point)
    for delta in product(range(-count, count + 1), repeat=3):
        yield tuple(value + shift for value, shift in zip(center, delta))


def shell(rng, center, inner, outer):
    # 体积元素是 r² dr dcosθ dφ，不能直接把半径、俯仰角均匀随机。
    radius = (inner**3 + rng.random() * (outer**3 - inner**3)) ** (1.0 / 3.0)
    y = rng.uniform(-1.0, 1.0)
    angle = math.tau * rng.random()
    flat = math.sqrt(max(0.0, 1.0 - y * y))
    axis = (math.cos(angle) * flat, y, math.sin(angle) * flat)
    return rounded(tuple(pos + radius * shift for pos, shift in zip(center, axis)))


class Spacing:
    def __init__(self, minimum, existing):
        if not 6.0 <= minimum <= 1000.0:
            raise ValueError("minimum spacing")
        self.minimum = minimum
        self.cells = set()
        self.points = {}
        for xyz in existing:
            self.add(rounded(xyz))

    def add(self, xyz):
        self.cells.add(cell(xyz))
        index = next(offsets(xyz, self.minimum, 0))
        self.points.setdefault(index, []).append(xyz)

    def clear(self, xyz):
        if cell(xyz) in self.cells:
            return False
        for index in offsets(xyz, self.minimum, 1):
            for point in self.points.get(index, ()):
                if math.dist(point, xyz) < self.minimum:
                    return False
        return True


class SampleCloud:
    def __init__(self, candidates, existing, seed, minimum=6.0):
        self.spacing = Spacing(minimum, existing)
        self.rng = Random(seed)
        self.used = set()
        self.sites = sorted(candidates, key=lambda s: s.slot)
        self.groups = {}
        self.accepted = []
        self.active = []
        self.from_shell = 0
        self.validate_and_index(minimum)

    def validate_and_index(self, step):
        if len({s.slot for s in self.sites}) != len(self.sites):
            raise ValueError("duplicate anchor")
        for site in self.sites:
            if not 0 <= site.radius <= step:
                raise ValueError("invalid support radius")
            rounded(site.center)
            index = next(offsets(site.center, step, 0))
            self.groups.setdefault(index, []).append(site)

    def accept(self, site, xyz):
        if site.slot in self.used or math.dist(xyz, site.center) > site.radius:
            return False
        if not self.spacing.clear(xyz):
            return False
        self.spacing.add(xyz)
        self.used.add(site.slot)
        self.accepted.append(Instance(site, xyz))
        self.active.append(xyz)
        return True

    def grow(self, origin):
        step = self.spacing.minimum
        xyz = shell(self.rng, origin, step, 2 * step)
        if not step <= math.dist(origin, xyz) < 2 * step:
            return False
        for index in offsets(xyz, step, 1):
            for site in self.groups.get(index, ()):
                if self.accept(site, xyz):
                    self.from_shell += 1
                    return True
        return False

    def fill_component(self, attempts):
        while self.active:
            i = self.rng.randrange(len(self.active))
            if any(self.grow(self.active[i]) for unused in range(attempts)):
                continue
            self.active[i] = self.active[-1]
            self.active.pop()

    def sample(self, attempts=30):
        if type(attempts) is not int or not 1 <= attempts <= 128:
            raise ValueError("attempt bound")
        # 火盆等局部表面通常不连通。按随机次序重新播种，仍用同一个排斥网格。
        seeds = self.sites.copy()
        self.rng.shuffle(seeds)
        for site in seeds:
            if site.slot in self.used:
                continue
            if self.accept(site, rounded(site.center)):
                self.fill_component(attempts)
        return list(self.accepted)


def eco_subset(instances, frames, fragments):
    # 上界按片元重画次数相加，不能把同一像素上的重叠层折叠成一次。
    if not frames or any(type(n) is not int or n <= 0 for n in frames):
        raise ValueError("explicit framebuffer sizes required")
    limit = len(instances) // 4
    draw = [0] * len(frames)
    keep = []
    for item in instances:
        if len(keep) >= limit:
            break
        counts = fragments[item.support.slot]
        if len(counts) != len(frames) or any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("partial view coverage")
        cost = [previous + added for previous, added in zip(draw, counts)]
        if all(value * 25 < pixels for value, pixels in zip(cost, frames)):
            draw = cost
            keep.append(item)
    return keep, draw
