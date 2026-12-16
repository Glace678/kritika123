# 【模块职责】验证两侧扳机、八键任意子集、失焦取消和释放顺序的组合边界。
# 【上游入口与下游输出】穷举固定初始和后续扳机组合；每一例核对逐键身份、释放、焦点和再次按压。
# 【线程模型与不变量】只调用单线程本地状态机，合成输入不投递系统，请勿把状态覆盖等同设备实测。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留独立键表、长按重发、死区两侧和跨阈值确认。

import itertools
import math
import unittest
from zenith_pad import Pad

KEYS = ("x", "y", "a", "b", "up", "right", "down", "left")
BASE = ("attack", "lift", "jump", "dodge", "ui_up", "ui_right", "ui_down", "ui_left")
SKILLS = tuple((1 << 31) + k + 1 for k in range(16))


def require(condition):
    if not condition:
        raise AssertionError("chord ownership changed")


def triggers(pad, layer):
    pad.axis("lt", 32767 * (layer & 1))
    pad.axis("rt", 32767 * (layer >> 1))


def trace(pad, subset, layer):
    pressed = {}
    for i, key in enumerate(KEYS):
        if not subset & (1 << i):
            continue
        edges = pad.button(key, True)
        if layer == 3:
            require(not edges)
            continue
        edge, = edges
        require(edge.phase == "down" and edge.key == key)
        if layer == 0:
            require((edge.action, edge.slot, edge.skill) == (BASE[i], 0, 0))
        else:
            slot = (layer - 1) * 8 + i
            require((edge.action, edge.slot, edge.skill) == ("skill", slot + 1, SKILLS[slot]))
        pressed[key] = edge
    return pressed


def combination(mask, before, after, cancelled, reverse):
    pad = Pad(SKILLS)
    triggers(pad, before)
    active = trace(pad, mask, before)
    triggers(pad, after)
    order = KEYS
    if reverse:
        order = KEYS[::-1]
    if cancelled:
        expected = tuple(e.end("cancel") for e in active.values())
        require(pad.focus(False) == expected)
        require(not pad.focus(True))
    for key in order:
        if mask & (1 << KEYS.index(key)):
            require(not pad.button(key, True))
        released = pad.button(key, False)
        if cancelled or key not in active:
            require(not released)
        else:
            require(released == (active[key].end("up"),))
        require(not pad.button(key, False))
    require(not pad.owner and not pad.pressed and pad.serial == len(active))
    triggers(pad, 0)
    require(pad.armed and pad.neutral())
    require(pad.button("x", True)[0].action == "attack")


class Stress(unittest.TestCase):
    def test_chords(self):
        masks = itertools.product(range(256), range(4), range(4), (False, True), (False, True))
        count = 0
        for case in masks:
            try:
                combination(*case)
            except AssertionError as cause:
                raise AssertionError(case) from cause
            count += 1
        self.assertEqual(count, 16384)

    def test_trigger_ramps(self):
        for side in ("lt", "rt"):
            pad = Pad(SKILLS)
            for value in range(32768):
                pad.axis(side, value)
                self.assertEqual(pad.latched[side], value >= 19660)
            for value in reversed(range(32768)):
                pad.axis(side, value)
                self.assertEqual(pad.latched[side], value > 13106)

    def test_axes_rotating(self):
        pad = Pad(SKILLS)
        pad.axis("rx", 32767)
        for level in (5000, 12000, 23100, 32000):
            for sample in range(360):
                angle = math.radians(sample)
                pad.axis("lx", round(math.sin(angle) * level))
                pad.axis("ly", round(-math.cos(angle) * level))
                view = pad.sample()
                measured = math.hypot(view.x, view.z)
                phase = max(0.0, (level / 32768 - .18) / .82)
                self.assertAlmostEqual(measured, phase ** 2 * (3 - 2 * phase), delta=.0002)
                if measured:
                    deviation = math.remainder(math.atan2(view.x, view.z) - view.yaw - angle, math.tau)
                    self.assertLess(abs(deviation), .00015)


if __name__ == "__main__":
    unittest.main()
