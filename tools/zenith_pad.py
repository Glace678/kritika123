# 【模块职责】把标准手柄事件转成单一归属的按下和释放；两侧扳机各八个槽，摇杆按圆形死区连续映射。
# 【上游入口与下游输出】SDL 或宿主依事件顺序调用 axis、button；每个 60 Hz 步调用 sample 更新方向和视角。
# 【线程模型与不变量】单输入线程。按下瞬间确定所属动作，跨扳机释放时不重新解释，取消不视作重新按下。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持双扳机互锁、重新聚焦中立屏障和计数；实际技能授权属于宿主。

from contextlib import contextmanager
from dataclasses import dataclass
import math

from zenith_physics import integer, number

AXES = ("lx", "ly", "rx", "ry", "lt", "rt")
CHORD = ("x", "y", "a", "b", "up", "right", "down", "left")
NORMAL = ("attack", "lift", "jump", "dodge", "ui_up", "ui_right", "ui_down", "ui_left")
BUTTONS = (*CHORD, "r3")
TRIGGER_ON = 19660
TRIGGER_OFF = 13106
DEAD = .18
SPRINT_ON = .91
SPRINT_OFF = .78
CENTER = (0.0, 0.0)
VIEW_STEP = -math.expm1(-1 / (60 * .045))
LOCK_STEP = -math.expm1(-1 / (60 * .07))
UPPER_PITCH = math.radians(65)


def smooth(radius):
    if radius <= DEAD:
        return 0.0
    if radius >= 1:
        return 1.0
    phase = (radius - DEAD) / (1 - DEAD)
    return phase * phase * (3 - 2 * phase)


def channel(value):
    integer(value, -32768, 32767)
    if value < 0:
        return value / 32768
    return value / 32767


def radial(horizontal, vertical):
    x, z = channel(horizontal), -channel(vertical)
    radius = math.hypot(x, z)
    if radius <= DEAD:
        return CENTER
    scale = smooth(radius) / radius
    return x * scale, z * scale


def shortest(angle):
    return math.remainder(angle, math.tau)


class Camera:
    def __init__(self):
        self.yaw = self.pitch = 0.0
        self.cancel()

    def cancel(self):
        self.toggled = False
        self.vel = CENTER

    def look(self, right, offset):
        if self.toggled and offset is not None:
            x, y, z = map(number, offset)
            ground = math.hypot(x, z)
            if ground > 1e-8 and math.isfinite(ground):
                self.follow(math.atan2(x, z), math.atan2(y, ground))
                return
        self.toggled = False
        vx, vy = self.vel
        vx += VIEW_STEP * (right[0] - vx)
        vy += VIEW_STEP * (right[1] - vy)
        self.vel = vx, vy
        self.rotate(vx * math.pi / 60, vy * math.pi / 120)

    def follow(self, yaw, pitch):
        self.vel = CENTER
        self.rotate(LOCK_STEP * shortest(yaw - self.yaw), LOCK_STEP * (pitch - self.pitch))

    def rotate(self, delta, tilt):
        self.yaw = shortest(self.yaw + delta)
        self.pitch = max(-UPPER_PITCH, min(UPPER_PITCH, self.pitch + tilt))


@dataclass(frozen=True)
class Edge:
    serial: int
    key: str
    action: str
    slot: int
    skill: int
    phase: str

    def end(self, phase):
        return Edge(self.serial, self.key, self.action, self.slot, self.skill, phase)


@dataclass(frozen=True)
class View:
    x: float
    z: float
    yaw: float
    pitch: float
    locked: bool
    sprint: bool


def bindings(values, *, allow_tail=False):
    if not isinstance(values, (list, tuple)) or len(values) != 16:
        raise ValueError("sixteen local slots required")
    count = len(values)
    if allow_tail:
        while count and values[count - 1] is None:
            count -= 1
    enabled = tuple(integer(x, 1, 0xFFFFFFFF) for x in values[:count])
    if not enabled or len(set(enabled)) != count:
        raise ValueError("empty or ambiguous local binding")
    return enabled + (None,) * (16 - count)


def active(raw, previous):
    # 触发与释放使用不同整数阈值，不把微小抖动当作新一轮选择。
    if previous:
        return raw > TRIGGER_OFF
    return raw >= TRIGGER_ON


class Pad:
    def __init__(self, skills):
        self.skills = bindings(skills, allow_tail=True)
        self.view = Camera()
        self.values = dict.fromkeys(AXES, 0)
        self.latched = {"lt": False, "rt": False}
        self.pressed = set()
        self.owner = {}
        self.sprint = False
        self.enabled = True
        self.armed = True
        self.serial = 0
        self.unbound = 0
        self.conflicts = 0
        self.suppressed = 0
        self.in_batch = False

    def neutral(self):
        return (not self.pressed and not any(self.latched.values())
                and radial(self.values["lx"], self.values["ly"]) == CENTER
                and radial(self.values["rx"], self.values["ry"]) == CENTER)

    @contextmanager
    def batch(self):
        # 失焦后只在完整事件批的末端确认中立。不在 LT 归零、RT 尚未到达的夹缝中重新授权。
        if self.in_batch:
            raise RuntimeError("nested controller frames")
        self.in_batch = True
        try:
            yield
        finally:
            self.in_batch = False
        self.rearm()

    def rearm(self):
        if not self.in_batch and self.enabled and not self.armed and self.neutral():
            self.armed = True

    def focus(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("invalid focus state")
        if self.enabled == enabled:
            return ()
        self.enabled = enabled
        self.armed = False
        self.sprint = False
        self.view.cancel()
        releases = tuple(edge.end("cancel") for edge in self.owner.values())
        self.owner.clear()
        self.rearm()
        return releases

    def axis(self, key, value):
        if key not in AXES:
            raise ValueError("unknown controller axis")
        if key in self.latched:
            integer(value, 0, 32767)
            self.latched[key] = active(value, self.latched[key])
        else:
            integer(value, -32768, 32767)
        self.values[key] = value
        self.rearm()

    def button(self, key, down, *, swapping=False):
        if key not in BUTTONS or type(down) is not bool:
            raise ValueError("unknown controller key or polarity")
        if key in self.pressed:
            if down:
                return ()
            self.pressed.remove(key)
            edge = self.owner.pop(key, None)
            self.rearm()
            if edge is None:
                return ()
            return (edge.end("up"),)
        if not down:
            return ()
        self.pressed.add(key)
        if not self.armed:
            self.suppressed += 1
            return ()
        if swapping and key in CHORD:
            self.conflicts += 1
            return ()
        return self._press(key)

    def _press(self, key):
        if key != "r3" and self.latched["lt"] and self.latched["rt"]:
            # 双扳机重叠不裁决成某侧。该物理键须抬起才可能再次分配。
            self.conflicts += 1
            return ()
        if key == "r3":
            self.view.toggled = not self.view.toggled
            action, slot, skill = "lock", 0, 0
        elif self.latched["lt"] or self.latched["rt"]:
            slot = 1 + CHORD.index(key) + 8 * int(self.latched["rt"])
            action, skill = "skill", self.skills[slot - 1]
        else:
            action, slot, skill = NORMAL[CHORD.index(key)], 0, 0
        if skill is None:
            self.unbound += 1
            return ()
        self.serial += 1
        edge = Edge(self.serial, key, action, slot, skill, "down")
        self.owner[key] = edge
        return (edge,)

    def sample(self, target_offset=None):
        if not self.armed:
            return View(0.0, 0.0, self.view.yaw, self.view.pitch, False, False)
        values = self.values
        left = radial(values["lx"], values["ly"])
        right = radial(values["rx"], values["ry"])
        self.view.look(right, target_offset)
        angle = self.view.yaw
        c, s = math.cos(angle), math.sin(angle)
        x = c * left[0] + s * left[1]
        z = c * left[1] - s * left[0]
        threshold = SPRINT_ON
        if self.sprint:
            threshold = SPRINT_OFF
        self.sprint = math.hypot(*left) >= threshold
        return View(x, z, angle, self.view.pitch, self.view.toggled, self.sprint)
