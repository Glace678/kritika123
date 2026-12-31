# 【模块职责】将世界镜头的投影位置和明确的像素边界送入客户端标签布局器。
# 【上游入口与下游输出】physics labels 从 JSON 接收同帧活跃标签，输出原顺序中心、实际尺寸、渐变和角标信息。
# 【线程模型与不变量】同一视口的每轮迭代按固定帧序执行，不插入虚构时间，不漏掉未排好的标签。
# 【安全修改指南（供人类与轻量 AI 阅读）】坐标、字号与寿命由调用者给出，排不下须返回失败，不改可见字数。
import ctypes as ct

from zenith_physics import integer, number, vector
from zenith_physics_camera import Real, Word, fields


Pair = Real * 2


class Label(ct.Structure):
    _fields_ = [
        ("anchor", Pair), ("center", Pair), ("size", Pair), ("age", Real),
        ("lifetime", Real), ("scale", Real), ("serial", Word), ("style", Word),
        ("placed", Word), ("top", Word), ("bottom", Word), ("outline", Word),
    ]


Wide = ct.c_uint64


class Sprite(ct.Structure):
    _fields_ = [
        ("rect", Real * 4), ("uv", Real * 4), ("top", Word), ("bottom", Word),
        ("outline", Word), ("glyph", Word), ("serial", Word),
    ]


def batch(native, active, values):
    count = len(active)
    if not count or count != len(values):
        raise ValueError("missing label value")
    capacity = count * 21
    output = (Sprite * capacity)()
    numbers = (Wide * count)(*values)
    size = native.kpu_hud_batch(active, numbers, count, output, capacity)
    if size <= 0:
        raise ValueError(f"batch rejected with code {size}")
    return [fields(item) for item in output[:size]]


CAPTION_VIEWPORT = (1920, 1080)
DUEL_CAPTION_LIFETIME = .6

def duel_caption_age(tick, created):
    return (tick - created) / 60.


class DuelHud:
    """只从双人时间轴的 HP 差量生成普通白字，不据请求次数猜测结果。"""

    def __init__(self, native, viewport):
        self.native = native
        configure(native)
        self.width, self.height = vector(viewport, 2)
        self.safe = None
        self.history = [None] * 12
        self.history[0] = (0, (10000, 10000), ())
        self.latest = 0

    def use_camera_safe_area(self):
        # 与双焦点镜头相同的框架：水平 .16–.84，竖直 .18–.82。
        self.safe = (.16 * self.width, .18 * self.height, .68 * self.width, .64 * self.height)

    def _area(self):
        return self.safe or (0., 0., self.width, self.height)

    def place(self, tick, active, values, frame):
        origin_x, origin_y, width, height = self._area()
        result = self.native.kpu_hud_relax(active, len(active), width, height)
        if result == -2 and self.safe is not None:
            frame["hudSafeCrowded"] = True
            return []
        if result != 1:
            raise ValueError(f"duel label step {tick} rejected with code {result}")
        sprites = batch(self.native, active, values)
        if self.safe is not None:
            for item in sprites:
                left, top, right, bottom = item["rect"]
                item["rect"] = [left + origin_x, top + origin_y, right + origin_x, bottom + origin_y]
        return sprites

    def visible(self, tick, live, frame):
        origin_x, origin_y, _, _ = self._area()
        items = []
        sizes = []
        values = []
        for created, seat, amount, saved in live:
            age = duel_caption_age(tick, created)
            if age >= DUEL_CAPTION_LIFETIME:
                continue
            label = Label.from_buffer_copy(saved)
            label.age = age
            if frame["status"] == 1:
                x, y = frame["primary" if seat == 0 else "secondary"]
                label.anchor = Pair(x * self.width - origin_x, y * self.height - origin_y - age * 60.)
            items.append((created, seat, amount))
            sizes.append(label)
            values.append(amount)
        active = (Label * len(sizes))(*sizes)
        if self.safe is not None:
            frame["hudSafeArea"] = self.safe
        if sizes and frame["status"] == 1:
            frame["sprites"] = self.place(tick, active, values, frame)
        else:
            frame["sprites"] = []
        return tuple((*item, bytes(label)) for item, label in zip(items, active, strict=True))

    def submit(self, tick, snapshot, frame):
        index = (tick - 1) % len(self.history)
        prior = self.history[index]
        if not 1 <= tick <= self.latest + 1 or prior is None or prior[0] != tick - 1:
            raise RuntimeError("label correction outside saved timeline")
        _, before, records = prior
        current = tuple(actor["fields"]["hp"] for actor in snapshot["actors"])
        live = list(records)
        for seat in (0, 1):
            loss = before[seat] - current[seat]
            if loss <= 0:
                continue
            label = Label()
            label.serial = 2 * tick + seat
            label.lifetime = DUEL_CAPTION_LIFETIME
            label.size = Pair(17. * len(str(loss)), 26.)
            live.append((tick, seat, loss, bytes(label)))
        replay = self.visible(tick, live, frame)
        self.history[tick % len(self.history)] = (tick, current, replay)
        self.latest = tick


def configure(native):
    native.kpu_hud_atlas.restype = ct.c_int
    native.kpu_hud_atlas.argtypes = [ct.POINTER(ct.c_uint8), Word]
    native.kpu_hud_batch.restype = ct.c_int
    native.kpu_hud_batch.argtypes = [ct.POINTER(Label), ct.POINTER(Wide), Word, ct.POINTER(Sprite), Word]
    native.kpu_hud_relax.restype = ct.c_int
    native.kpu_hud_relax.argtypes = [ct.POINTER(Label), Word, Real, Real]


def record(item):
    age = number(item.get("age", 0))
    lifetime = number(item["lifetime"])
    anchor = vector(item["anchor"], 2)
    center = vector(item.get("center", item["anchor"]), 2)
    size = vector(item["size"], 2)
    serial = integer(item["serial"], 1, 2**32 - 1)
    style = integer(item.get("style", 0), 0, 31)
    return Label(anchor, center, size, age, lifetime, 1., serial, style, int("center" in item))


def next_frame(active, values, seconds):
    survivors = []
    amounts = []
    for label, value in zip(active, values, strict=True):
        label.age += seconds
        if label.age < label.lifetime:
            survivors.append(label)
            amounts.append(value)
    if len(survivors) == len(active):
        return active, values
    return (Label * len(survivors))(*survivors), amounts


def labels(api, data):
    native = api.library
    configure(native)
    width, height = vector(data["viewport"], 2)
    count = integer(len(data["labels"]), 1, 64)
    ticks = integer(data.get("steps", 1), 1, 240)
    fps = integer(data.get("fps", 60), 15, 480)
    active = (Label * count)(*(record(item) for item in data["labels"]))
    values = [integer(item["value"], 0, 2**64 - 1) for item in data["labels"]]
    history = []
    for tick in range(1, ticks + 1):
        if not active:
            history.append(dict(tick=tick, labels=[], sprites=[]))
            continue
        result = native.kpu_hud_relax(active, len(active), width, height)
        if result != 1:
            raise ValueError(f"label step {tick} rejected with code {result}")
        sprites = batch(native, active, values)
        history.append(dict(tick=tick, labels=[fields(item) for item in active], sprites=sprites))
        active, values = next_frame(active, values, 1. / fps)
    return dict(fps=fps, frames=history)
