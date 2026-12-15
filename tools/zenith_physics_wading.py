# 【模块职责】将指定地图、分层水域、足底线段与质量转换为原生水步进输入，并回传每步反冲量。
# 【上游入口与下游输出】water-zones 的 --sources 可同时给初始动量与分时足迹，后者输出动力和显示采样。
# 【线程模型与不变量】每层最多八个足迹流；连续流按同一名义轨迹累计水平方向回馈，不改原动画。
# 【安全修改指南（供人类与轻量 AI 阅读）】世界原点按层平移一次。角色驱动器默认不接管，不猜测骨骼所属楼层。
from collections import defaultdict
import ctypes as ct
import math

from zenith_physics import WaterPointer, integer, number, vector


Real = ct.c_double
Word = ct.c_uint32
Pair = Real * 2
Triple = Real * 3


class Path(ct.Structure):
    _fields_ = [("start", Triple), ("finish", Triple), ("radius", Real), ("mass", Real)]


class Exchange(ct.Structure):
    _fields_ = [
        ("wet_seconds", Real), ("covered_seconds", Real), ("water_impulse", Pair), ("body_impulse", Pair),
        ("drag_loss", Real), ("vertical_budget", Real), ("radial_work", Real), ("probe", Triple),
        ("normal", Triple), ("depth", Real), ("weber", Real), ("froude", Real),
        ("contacts", Word), ("spray", Word),
    ]

    def show(self, origin):
        data = {}
        for key, _ in self._fields_:
            value = getattr(self, key)
            data[key] = value[:] if isinstance(value, ct.Array) else value
        if self.contacts:
            data["probe"] = [origin[k] + self.probe[k] for k in range(3)]
        else:
            data["probe"] = None
        return data


def stride_entry(api):
    if ct.sizeof(Path) != 64 or ct.sizeof(Exchange) != 152:
        raise RuntimeError("incompatible wading layout")
    execute = api.library.kpu_water_stride
    execute.argtypes = (
        WaterPointer, Word, Word, Real, Real, WaterPointer, Word, ct.POINTER(ct.c_uint8),
        ct.POINTER(Path), Word, ct.POINTER(Exchange), Word,
    )
    execute.restype = ct.c_int
    return execute


def segment(item, origin):
    if not isinstance(item, dict) or set(item) - {"start", "finish", "mass", "radius", "stream"}:
        raise ValueError("invalid sole fields")
    start = vector(item["start"], 3)
    finish = vector(item["finish"], 3)
    path = Path(start, finish, number(item["radius"]), number(item["mass"]))
    for j in range(3):
        path.start[j] -= origin[j]
        path.finish[j] -= origin[j]
    return path, integer(item.get("stream", 0), 0, 8)


class Driver:
    def __init__(self):
        self.offset = [0., 0.]
        self.velocity = [0., 0.]
        self.previous = None

    def feed(self, tick, path, seconds):
        if self.previous is not None:
            stamp, finish, mass, radius = self.previous
            if tick != stamp + 1 or finish != path.start[:] or (mass, radius) != (path.mass, path.radius):
                raise ValueError("discontinuous wading input")
        self.previous = tick, path.finish[:], path.mass, path.radius
        for j, axis in enumerate((0, 2)):
            path.start[axis] += self.offset[j]
            self.offset[j] += seconds * self.velocity[j]
            path.finish[axis] += self.offset[j]

    def apply(self, result, path):
        for j in range(2):
            self.velocity[j] += result["body_impulse"][j] / path.mass
        result["offset"] = self.offset.copy()
        result["velocity"] = self.velocity.copy()


class Wading:
    def __init__(self, api, key, tiles, events, settings):
        self.entry = stride_entry(api)
        self.spacing = key[2]
        self.seconds = settings["seconds"]
        self.origin = min(x for x, _ in tiles) * key[2], key[1], min(z for _, z in tiles) * key[2]
        self.pulses = []
        self.frames = defaultdict(list)
        self.drivers = defaultdict(Driver)
        self.trace = []
        for event in events:
            self.schedule(event, settings["steps"])

    def schedule(self, event, count):
        if "sole" not in event:
            if "tick" in event:
                raise ValueError("initial impulses do not accept tick")
            self.pulses.append(event)
            return
        if set(event) != {"map", "surfaceY", "spacing", "tick", "sole"}:
            raise ValueError("ambiguous foot or pulse source")
        tick = integer(event["tick"], 0, count - 1)
        path, stream = segment(event["sole"], self.origin)
        scheduled = self.frames[tick]
        if len(scheduled) >= 8 or stream and any(stream == owner for _, owner in scheduled):
            raise ValueError("too many paths or repeated stream")
        scheduled.append((path, stream))

    def step(self, tick, width, height, cells, scratch, mask):
        scheduled = self.frames[tick]
        count = len(scheduled)
        paths = (Path * count)()
        values = (Exchange * count)()
        for j, (path, stream) in enumerate(scheduled):
            paths[j] = path
            if stream:
                self.drivers[stream].feed(tick, paths[j], self.seconds)
        ok = self.entry(
            cells, width, height, self.spacing, self.seconds, scratch, len(cells), mask,
            paths, count, values, ct.sizeof(values),
        )
        if not ok:
            return False
        for j, (_, stream) in enumerate(scheduled):
            item = values[j].show(self.origin)
            if stream:
                self.drivers[stream].apply(item, paths[j])
            item.update(tick=tick, stream=stream)
            self.trace.append(item)
        return True

    def report(self):
        return dict(
            traces=self.trace, wet=sum(v["contacts"] > 0 for v in self.trace),
            spray=sum(v["spray"] for v in self.trace), streams=len(self.drivers),
            drag_loss=math.fsum(v["drag_loss"] for v in self.trace),
            vertical_budget=math.fsum(v["vertical_budget"] for v in self.trace),
            radial_work=math.fsum(v["radial_work"] for v in self.trace),
        )
