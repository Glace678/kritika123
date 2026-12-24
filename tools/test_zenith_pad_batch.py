# 【模块职责】复现失焦后瞬时全零导致串键，以及同帧交换两个扳机时错误投影为普通动作。
# 【上游入口与下游输出】对照 60 Hz 练习座位和 SDL2 自有无显示窗口，只写本进程创建的虚拟设备。
# 【线程模型与不变量】主线程，每帧至多投影一个通用动作；取消时清空待消费队列。
# 【安全修改指南（供人类与轻量 AI 阅读）】只运行在隔离测试进程，不能据此断言真机、Wayland 或其他窗口通过。

import ctypes as ct
import os
import struct
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from test_zenith_pad_sdl import attached
from zenith_pad import CHORD
from zenith_pad_live_input import StartEdges, course_neutral_epoch, live, released_branch_controls
from zenith_pad_practice import RESTART, Seat
from zenith_pad_sdl import Disconnected, bind, runtime
from zenith_pad_window import capture, CLOSE, GAINED, LOST, screen, WINDOW

KEYS = list(range(1, 17))
DROP, GAIN = ("focus", False), ("focus", True)


def axis(side, down):
    return "axis", side, int(down) * 32767


def key(name, down):
    return "button", name, down


def event(window, kind, identity=None):
    if identity is None:
        identity = window.identity
    return struct.pack("=IIIB51x", WINDOW, 0, identity, kind)


@contextmanager
def local_video():
    key = "SDL_VIDEODRIVER"
    before = os.environ.get(key)
    os.environ[key] = "dummy"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = before


class SampleFocus:
    def __init__(self):
        self.active = True
        self.focus_epoch = self.last_focus_gained_epoch = 1

    def focused(self):
        return self.active

    def regain(self):
        self.focus_epoch += 2
        self.last_focus_gained_epoch = self.focus_epoch

    def state(self):
        return [DROP, axis("lt", False), ("restart", False), ("focus", self.active)]


class FocusHandoff(unittest.TestCase):
    def seats(self, window, second):
        return (SimpleNamespace(state=lambda _: window.state()), SimpleNamespace(state=second))

    def test_mid_read_loss_keeps_both_start_edges_held(self):
        window = SampleFocus()
        def lose(_):
            window.active = False
            return window.state()
        seats = self.seats(window, lose)
        edges = StartEdges(seats)
        self.assertIsNone(released_branch_controls(seats, window, edges, {}))
        self.assertEqual(edges.held, [True, True])

    def test_mid_read_regain_requires_a_whole_new_neutral_sample(self):
        window = SampleFocus()
        def regain(_):
            window.regain()
            return window.state()
        seats = self.seats(window, regain)
        edges = StartEdges(seats)
        self.assertIsNone(released_branch_controls(seats, window, edges, {}))
        self.assertEqual(edges.held, [True, True])
        neutral = self.seats(window, lambda _: window.state())
        self.assertIsNotNone(released_branch_controls(neutral, window, edges, {}))
        self.assertEqual(edges.held, [False, False])

    def test_one_unfocused_seat_cannot_consume_neutral_handoff(self):
        window = SampleFocus()
        seats = self.seats(window, lambda _: [DROP, ("restart", False), DROP])
        edges = StartEdges(seats)
        self.assertIsNone(released_branch_controls(seats, window, edges, {}))
        self.assertEqual(edges.held, [True, True])

    def test_course_epoch_changes_during_physical_start_read(self):
        window = SampleFocus()
        def sample_start(*_):
            window.regain()
            return 0
        lib = SimpleNamespace(SDL_GameControllerGetButton=sample_start)
        device = SimpleNamespace(lib=lib, handle=1, state=lambda _: window.state())
        self.assertIsNone(course_neutral_epoch(device, window, {}))
        lib.SDL_GameControllerGetButton = lambda *_: 0
        self.assertEqual(course_neutral_epoch(device, window, {}), window.focus_epoch)


class NormalRestart(unittest.TestCase):
    def record(self, at_restart, complete=False):
        window = SampleFocus()
        window.focus_lost = window.closed = False
        window.frame_data = ["existing"]
        window.tick = lambda *_: None
        polls = iter([False, True])
        window.collect_seats = lambda _: ([("restart", next(polls))], [])
        first = SimpleNamespace(state=lambda _: window.state())
        reads = iter([lambda w: w.state(), at_restart])
        second = SimpleNamespace(state=lambda w: next(reads)(w))
        result = {"restartOnStart": True, "complete_local_match": complete}
        with patch("zenith_pad_live_input.poll_devices"), patch("zenith_pad_live_input.scheduled_frames", range):
            frames = list(live(first, 2, window, result, opponent=second))
        return frames, window.frame_data, result

    def test_confirmed_both_seats_restart_once(self):
        frames, history, _ = self.record(lambda w: w.state())
        self.assertEqual(sum(a is RESTART for a, _ in frames), 1)
        self.assertEqual(history, [])

    def test_focus_changed_during_second_seat_snapshot(self):
        def regain(window):
            window.regain()
            return window.state()
        frames, history, _ = self.record(regain)
        self.assertFalse(any(a is RESTART for a, _ in frames))
        self.assertEqual(frames[-1], ([DROP], [DROP]))
        self.assertEqual(history, ["existing"])

    def test_disconnect_while_reading_second_seat_cancels_both(self):
        def unplug(_):
            raise Disconnected("second seat disconnected")
        frames, history, result = self.record(unplug)
        self.assertFalse(any(a is RESTART for a, _ in frames))
        self.assertEqual(frames[-1], ([DROP], [DROP]))
        self.assertEqual(history, ["existing"])
        self.assertEqual(result["stopped"], "controller-disconnected-or-remapped")
        with self.assertRaisesRegex(ValueError, "no tape or score"):
            self.record(unplug, complete=True)


class FrameBoundary(unittest.TestCase):
    def test_video_restore_on_nested_error(self):
        key = "SDL_VIDEODRIVER"
        original = os.environ.get(key)
        with local_video():
            os.environ[key] = "owned-test"
            with self.assertRaisesRegex(RuntimeError, "abort"):
                with local_video():
                    self.assertEqual(os.environ[key], "dummy")
                    raise RuntimeError("abort")
            self.assertEqual(os.environ[key], "owned-test")
        self.assertEqual(os.environ.get(key), original)

    def test_recover_needs_full_neutral_batch(self):
        for old, new in (("lt", "rt"), ("rt", "lt")):
            for name in CHORD:
                seat = Seat(KEYS)
                seat.take(None, [axis(old, True), DROP])
                seat.take(None, [GAIN])
                bad = [axis(old, False), axis(new, True), key(name, True)]
                word, row = seat.take(None, bad)
                self.assertFalse(word or row["armed"] or row["events"])
                seat.take(None, [key(name, False), axis(new, False), key(name, True)])
                self.assertFalse(seat.pad.armed)
                seat.take(None, [key(name, False)])
                self.assertTrue(seat.pad.armed)
                self.assertEqual(seat.take(None, [axis(new, True), key(name, True)])[0], 16)

    def check_gap(self, old, new, name, close, start):
        seat = Seat(KEYS)
        seat.take(None, [axis(old, True)])
        word, row = seat.take(None, [close, key(name, True), start, key(name, False)])
        self.assertFalse(word or row["events"] or seat.pad.owner)
        self.assertEqual(seat.pad.conflicts, 1)
        word, row = seat.take(None, [key(name, True), key(name, False)])
        self.assertEqual(word, 16)
        self.assertEqual(row["events"][0]["slot"], 1 + CHORD.index(name) + 8 * int(new == "rt"))

    def test_gap_and_overlap_cannot_inject_a_base_action(self):
        for old, new in (("lt", "rt"), ("rt", "lt")):
            for name in CHORD:
                release, press = axis(old, False), axis(new, True)
                self.check_gap(old, new, name, release, press)
                self.check_gap(old, new, name, press, release)

    def test_completed_transfer_and_release_are_distinct(self):
        for old, new in (("lt", "rt"), ("rt", "lt")):
            for name in CHORD:
                seat = Seat(KEYS)
                seat.take(None, [axis(old, True)])
                batch = [axis(old, False), axis(new, True), key(name, True), axis(new, False)]
                word, row = seat.take(None, batch)
                self.assertEqual(word, 16)
                down = row["events"][0]
                self.assertEqual(down["slot"], 1 + CHORD.index(name) + 8 * int(new == "rt"))
                _, release = seat.take(None, [key(name, False)])
                self.assertEqual(release["events"], [dict(down, phase="up")])

    def test_release_then_base_still_works(self):
        seat = Seat(KEYS)
        seat.take(None, [axis("lt", True)])
        word, report = seat.take(None, [axis("lt", False), key("b", True)])
        self.assertEqual((word, report["events"][0]["action"]), (32, "dodge"))

    def test_device_unplug_with_owned_controls(self):
        with runtime() as (lib, _), attached(lib) as (controller, device):
            seat = Seat(KEYS)
            seat.take(None, device.initial())
            controller.press(1, True)
            controller.press(2, True)
            word, receipt = seat.take(None, device.events())
            self.assertEqual((word, receipt["pending"]), (32, 1))
            controller.detach()
            self.verify_unplug(lib, device, seat)

    def verify_unplug(self, lib, device, seat):
        info = {}
        with local_video(), screen(lib) as surface:
            word, receipt = seat.take(None, capture(surface, device, info))
        self.assertEqual(info["stopped"], "controller-disconnected-or-remapped")
        self.assertFalse(word or receipt["armed"] or receipt["pending"])
        self.assertEqual(receipt["cancelled_inputs"], [2])
        self.assertEqual([edge["phase"] for edge in receipt["events"]], ["cancel", "cancel"])

    def test_owned_window_events(self):
        with local_video(), runtime() as (lib, _), screen(lib) as window:
            with attached(lib) as (_, device):
                device.events(window)
                self.check_focus_events(window, device, lib)

    def check_focus_events(self, window, device, lib):
        send = bind(lib, "PushEvent", ct.c_int, ct.c_void_p)
        window.tick(1, 10)
        for raw in (event(window, CLOSE, window.identity + 1), event(window, LOST), event(window, GAINED)):
            self.assertEqual(send(ct.create_string_buffer(raw)), 1)
        self.assertEqual(device.events(window), [DROP, GAIN])
        self.assertFalse(window.closed)
        self.assertEqual(send(ct.create_string_buffer(event(window, CLOSE))), 1)
        descriptor = {}
        self.assertEqual(capture(window, device, descriptor), [DROP])
        self.assertEqual(descriptor, {"stopped": "window-closed"})


if __name__ == "__main__":
    unittest.main()
