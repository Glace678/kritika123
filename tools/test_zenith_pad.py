# 【模块职责】穷举手柄槽位、扳机交换、输入失焦、重复消息、镜头与移动的边界。
# 【上游入口与下游输出】直接调用生产 Pad 与 Seat，分别检验原始按压、动作序号和练习室投影。
# 【线程模型与不变量】每例自有输入状态，不模拟系统设备，不需要原版程序或玩家库。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留突发、抖动、无技能、无目标、双扳机与取消的反例。

import math
from unittest import TestCase, main

from zenith_pad import Pad, DEAD, radial, smooth
from zenith_pad_practice import Seat, point_at, update
from zenith_pad_sdl import ADDED, DOWN, UP, REMOVED, REMAPPED, Disconnected, translate
import struct

KEYS = "x y a b up right down left".split()
SKILLS = tuple(53 * k + 12 for k in range(16))


def trigger(controller, mask):
    controller.axis("lt", 32767 * int(mask & 1 != 0))
    controller.axis("rt", 32767 * int(mask & 2 != 0))


class PadCases(TestCase):
    def test_edges_preserve_original_chord(self):
        for origin in (1, 2):
            for later in (0, 1, 2, 3):
                self.exercise(origin, later)

    def exercise(self, origin, later):
        pad = Pad(SKILLS)
        for index, name in enumerate(KEYS):
            trigger(pad, origin)
            down, = pad.button(name, True)
            slot = (origin - 1) * 8 + index
            self.assertEqual((down.slot, down.skill), (slot + 1, SKILLS[slot]))
            trigger(pad, later)
            self.assertFalse(pad.button(name, True))
            up, = pad.button(name, False)
            self.assertEqual(up, down.end("up"))
            self.assertFalse(pad.button(name, False))

    def test_conflict_requires_a_new_press(self):
        pad = Pad(SKILLS)
        trigger(pad, 3)
        self.assertFalse(pad.button("x", True))
        trigger(pad, 1)
        self.assertFalse(pad.button("x", True))
        self.assertFalse(pad.button("x", False))
        self.assertEqual(pad.button("x", True)[0].slot, 1)
        self.assertEqual(pad.conflicts, 1)

    def test_trigger_hysteresis(self):
        pad = Pad(SKILLS)
        for axis, expected in [(19659, 0), (19660, 9), (19659, 9), (13107, 9), (13106, 0), (15000, 0)]:
            pad.axis("rt", axis)
            self.assertEqual(pad.button("x", True)[0].slot, expected)
            pad.button("x", False)

    def test_no_trigger(self):
        pad = Pad(SKILLS)
        names = ["jump", "dodge", "attack", "lift"]
        self.assertEqual([pad.button(k, True)[0].action for k in "abxy"], names)

    def test_neutral_barrier(self):
        pad = Pad(SKILLS)
        trigger(pad, 1)
        pad.axis("lx", 30000)
        held = pad.button("a", True)
        self.assertEqual(pad.focus(False), (held[0].end("cancel"),))
        self.assertFalse(pad.focus(False))
        self.assertFalse(pad.button("x", True))
        self.assertFalse(pad.focus(True))
        self.assertEqual(pad.sample().x, 0)
        trigger(pad, 0)
        pad.button("a", False)
        pad.button("x", False)
        self.assertFalse(pad.armed)
        pad.axis("lx", 0)
        self.assertTrue(pad.armed)
        self.assertEqual(pad.button("a", True)[0].action, "jump")

    def test_spurious_messages(self):
        pad = Pad(SKILLS)
        for event in [("axis", "lx", True), ("button", "a", 1), ("axis", "lt", -1),
                      ("axis", "ry", 32768), ("axis", "y", 7), ("focus", None), ("button", "r4", False)]:
            with self.assertRaises(ValueError):
                update(pad, event)
        self.assertTrue(pad.neutral())
        self.assertEqual(pad.serial, 0)

    def test_binding_table(self):
        for invalid in [SKILLS[:-1], SKILLS + (5,), [1] * 16, (True, *SKILLS[1:]), (0, *SKILLS[1:])]:
            with self.assertRaises(ValueError):
                Pad(invalid)

    def test_sample_preserves_second_action(self):
        seat = Seat(SKILLS)
        batch = [["button", name, down] for name, down in (("x", True), ("x", False), ("b", True))]
        first, info = seat.take(None, batch)
        self.assertEqual((first, info["pending"], info["projected_request"]), (16, 1, 1))
        second, info = seat.take(None, [])
        self.assertEqual((second, info["pending"], info["projected_request"]), (32, 0, 2))
        self.assertEqual(seat.take(None, [])[0], 0)

    def test_cancellation_also_discards_buffer(self):
        seat = Seat(SKILLS)
        word, details = seat.take(None, [["button", "b", True], ["button", "x", True], ["focus", False]])
        self.assertEqual(word, 0)
        self.assertEqual(details["cancelled_inputs"], [1, 2])
        self.assertEqual(details["pending"], 0)

    def test_queue_overflow_fails_closed(self):
        seat = Seat(SKILLS)
        batch = [["button", "x", True], ["button", "x", False]] * 65
        with self.assertRaises(ValueError):
            seat.take(None, batch)


class Movement(TestCase):
    def test_circular_smooth_dead_zone(self):
        self.assertEqual(radial(4000, -4000), (0.0, 0.0))
        self.assertGreater(math.hypot(*radial(5600, -5600)), 0)
        self.assertEqual(radial(0, -32768), (0, 1))
        self.assertEqual(radial(-32768, 0), (-1, 0))
        for corner in (DEAD, 1.0):
            for sign in (-1, 1):
                delta = sign * 1e-7
                self.assertLess(abs((smooth(corner + delta) - smooth(corner)) / delta), 1e-6)

    def test_monotonic_across_signed_range(self):
        prior = -1.0
        for value in range(-32768, 32768):
            x, z = radial(value, 0)
            self.assertGreaterEqual(x, prior)
            self.assertEqual(z, 0)
            self.assertLessEqual(math.hypot(*radial(value, 29999)), 1 + 2e-15)
            prior = x

    def test_run_and_return(self):
        pad = Pad(SKILLS)
        for value, sprint in [(20000, False), (32767, True), (27400, True), (21000, False)]:
            pad.axis("lx", value)
            self.assertEqual(pad.sample().sprint, sprint)

    def test_target_uses_height_not_depth(self):
        first = dict(position=(0, 2, 1))
        last = dict(position=(4, 5, 2), fields=dict(hp=5))
        target = point_at([first, last])
        self.assertEqual(target, (4, 1, 3))
        pad = Pad(SKILLS)
        pad.button("r3", True)
        for _ in range(120):
            view = pad.sample(target)
        self.assertTrue(view.locked)
        self.assertAlmostEqual(view.yaw, math.atan2(4, 3), 9)
        self.assertAlmostEqual(view.pitch, math.atan2(1, 5), 9)
        last["fields"]["hp"] = 0
        self.assertFalse(pad.sample(point_at([first, last])).locked)

    def test_minimum_yaw_arc(self):
        pad = Pad(SKILLS)
        pad.view.yaw = math.pi - .01
        pad.button("r3", True)
        self.assertGreater(pad.sample((-.01, 0., -1.)).yaw, math.pi - .01)
        pad.focus(False)
        self.assertFalse(pad.sample().locked)


class DeviceEdges(TestCase):
    def test_different_device_cannot_switch_lane(self):
        for kind in (DOWN, UP, ADDED, REMOVED, REMAPPED):
            packet = struct.pack("=IIiBB6x", kind, 3, 99, 0, int(kind == DOWN))
            self.assertIsNone(translate(packet, 34))
            if kind in (REMOVED, REMAPPED):
                with self.assertRaises(Disconnected):
                    translate(packet, 99)
            elif kind == ADDED:
                self.assertIsNone(translate(packet, 99))
            else:
                self.assertEqual(translate(packet, 99), ("button", "a", kind == DOWN))

    def test_partial_event(self):
        with self.assertRaises(ValueError):
            translate(bytes(19), 1)
        with self.assertRaises(ValueError):
            translate(struct.pack("=IIiBB6x", UP, 3, 1, 0, 1), 1)


class ArenaCaptionCases(TestCase):
    def test_scene_note_changes_without_health_or_score_change(self):
        from types import SimpleNamespace
        from zenith_pad_window import ArenaView

        titles = []
        view = ArenaView.__new__(ArenaView)
        view.window = SimpleNamespace(handle=1, focused=lambda: True, focus_lost=False)
        view.api = SimpleNamespace(
            SDL_SetWindowTitle=lambda handle, title: titles.append(title.decode("utf-8")),
            SDL_RenderPresent=lambda renderer: None,
        )
        view.renderer = 2
        view.label = None
        view.style = ()
        view.ground_cue = False
        view.ghost_guide = ()
        view.frame_data = None
        view.bot = None
        view.strike_caption = ""
        for method in ("clear", "floor", "draw_ghost_guide", "color", "line", "box", "damage_labels"):
            setattr(view, method, lambda *args: None)
        view.locate = lambda *args: None
        view.draw_bot_warning = lambda *args: False
        snapshot = {"actors": [{"fields": {"hp": 8000}}, {"fields": {"hp": 9000}}],
                    "counts": {"scores": (1, 2)}, "tick": 1}
        view.paint(snapshot, None)
        first = titles[-1]
        view.paint(snapshot, None)
        self.assertEqual(len(titles), 1)
        view.paint(snapshot, {"sceneWire": []})
        self.assertEqual(len(titles), 2, "stale arena title after wire visibility changed")
        self.assertEqual(titles[-1], first + " | Authored x-ray wire")
        view.ground_cue = True
        view.paint(snapshot, {})
        self.assertEqual(titles[-1], first + " | Authored floor: warning time only")
        view.ground_cue = False
        view.paint(snapshot, None)
        self.assertEqual(titles[-1], first)
        view.paint(snapshot, None)
        self.assertEqual(len(titles), 4)


    def test_visual_focus_loss_precedes_delayed_window_flags(self):
        from types import SimpleNamespace
        from zenith_pad_window import ArenaView

        view = ArenaView.__new__(ArenaView)
        view.window = SimpleNamespace(handle=1, focused=lambda: True, focus_lost=True, closed=False)
        observations, warnings, titles = [], [], []
        view.mount = None
        view.frame_data = SimpleNamespace(take=lambda snapshot, focused: observations.append(focused))
        view.bot = SimpleNamespace(pending=object())
        view.warning_bounds = None
        view.ground_cue = False
        view.box = lambda *args: warnings.append(args)
        view.strike_caption = ""
        view.style = ()
        view.label = None
        view.api = SimpleNamespace(SDL_SetWindowTitle=lambda handle, title: titles.append(title.decode("utf-8")))
        snapshot = {"tick": 2}
        self.assertFalse(view.observe_display_state(snapshot), "reported lost focus as visible display")
        self.assertFalse(view.draw_bot_warning(snapshot, None))
        self.assertEqual((observations, warnings), ([False], []))
        view.update_caption((100, 200), (0, 0), None, "")
        self.assertTrue(titles[-1].endswith(" | Focus to play"))
        view.window.focus_lost = False
        self.assertTrue(view.observe_display_state(snapshot))
        self.assertTrue(view.draw_bot_warning(snapshot, None))
        self.assertEqual((observations, len(warnings)), ([False, True], 3))
        view.update_caption((100, 200), (0, 0), None, "")
        self.assertFalse(titles[-1].endswith(" | Focus to play"))
        view.pending_present = (snapshot, None)
        view.window.closed = True
        view.paint = lambda *args: self.fail("closed window painted queued frame")
        view.flush()
        self.assertIsNone(view.pending_present)


class FrameTrackCases(TestCase):
    def test_tracks_preserve_exact_pixels_and_coalesce_long_runs(self):
        from types import SimpleNamespace
        from zenith_pad_frame_data import FrameData, COLORS, STEPS

        data = FrameData()
        for count in (0, 1, STEPS):
            data.rows.clear()
            expected = set()
            for index in range(count):
                row = tuple(tuple((index // (lane + 1) + seat + lane) % 3 != 0
                                  for lane in range(5)) for seat in range(2))
                data.rows.append(row)
                for seat, start in enumerate((32, 488)):
                    expected.update((start + index * 2, 45 + lane * 8, COLORS[lane])
                                    for lane, active in enumerate(row[seat]) if active)
            painted, calls = set(), []
            def fill(x, y, width, height, color):
                if color not in COLORS:
                    return
                self.assertEqual(height, 6)
                self.assertEqual(width % 2, 0)
                calls.append((x, y, width, height, color))
                painted.update((px, y, color) for px in range(x, x + width, 2))
            data.draw(SimpleNamespace(box=fill))
            self.assertEqual(painted, expected)
            if count == STEPS:
                self.assertLess(len(calls), len(expected) // 2)


if __name__ == "__main__":
    main()
