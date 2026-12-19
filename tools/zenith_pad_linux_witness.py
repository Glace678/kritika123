"""【模块职责】用真正 SDL2 虚拟手柄验证 Linux 本机练习事件和手柄弦按状态。
【上游入口与下游输出】仅打开本进程 SDL dummy 窗口和两台虚拟手柄，调用正常练习循环。
【线程模型与不变量】主线程独占泵；所有手柄和窗口只在本进程内存在，不接管真实游戏或键盘。
【安全修改指南】不能用软件虚拟手柄证明 Steam Deck 物理硬件或 Wine 游戏已接入。
"""
import ctypes as ct
from hashlib import sha256
import json
import math
import os
import sys
import struct
from types import SimpleNamespace
from pathlib import Path

from zenith_pad import CHORD
from zenith_pad_command import live
from zenith_pad_practice import practice
from zenith_pad_sdl import KEYS, bind, open_device, runtime
from zenith_pad_window import screen
from zenith_physics import bind as open_native
from zenith_physics_duel import configure

P, I = ct.c_void_p, ct.c_int
STICK = ((0, 0), (5898, 0), (5899, 0), (6000, 0), (12000, 0), (30000, 0),
         (8000, -8000), (16000, -16000), (0, 0))


def detach(pad):
    assert bind(pad.lib, "JoystickDetachVirtual", I, I)(pad.index) == 0


class Virtual:
    def __init__(self, lib, index, device):
        self.lib, self.index = lib, index
        self.handle = lib.SDL_GameControllerGetJoystick(device.handle)
        self.axes = bind(lib, "JoystickSetVirtualAxis", I, P, I, ct.c_int16)
        self.buttons = bind(lib, "JoystickSetVirtualButton", I, P, I, ct.c_uint8)
        self.by_name = {value: key for key, value in KEYS.items()}

    def key(self, name, held=True):
        assert self.buttons(self.handle, self.by_name[name], held) == 0

    def set(self, axis, value):
        assert self.axes(self.handle, axis, value) == 0

    def trigger(self, side, held):
        self.set(4 + side, 32767 if held else -32768)


def actions(pad, other, window):
    yield lambda: None
    for side in (0, 1):
        yield lambda: pad.trigger(side, True)
        for key in CHORD:
            yield lambda: pad.key(key)
            yield lambda: pad.key(key)  # repeated held state must not produce another edge
            yield lambda: pad.key(key, False)
        yield lambda: pad.trigger(side, False)

    yield lambda: other.key("x")
    yield lambda: other.key("x", False)
    yield lambda: (pad.trigger(0, True), pad.trigger(1, True))
    yield lambda: pad.key("x")
    yield lambda: pad.trigger(0, False)
    yield lambda: pad.key("x", False)
    yield lambda: pad.trigger(1, False)

    yield lambda: (pad.trigger(0, True), pad.key("x"))
    yield lambda: bind(pad.lib, "HideWindow", None, P)(window.handle)
    yield lambda: (pad.key("y"), pad.key("x", False))
    yield lambda: bind(pad.lib, "ShowWindow", None, P)(window.handle)
    yield lambda: pad.key("y", False)
    yield lambda: pad.trigger(0, False)

    for x, y in STICK:
        yield lambda: (pad.set(0, x), pad.set(1, y))
    yield lambda: (pad.trigger(0, True), pad.key("b"))
    yield lambda: (pad.trigger(0, False), pad.trigger(1, True))
    yield lambda: pad.key("b", False)
    yield lambda: pad.trigger(1, False)
    yield lambda: detach(pad)


class History:
    """把真实 DUL1 回读旁录，不产生或改写本机状态。"""
    def __init__(self, library):
        configure(library)
        self.library = library
        self.rows = []
        self.kpu_duel_history = lambda room, tick, pointer, size: self.readback(room, tick, pointer, size)

    def __getattr__(self, name):
        return getattr(self.library, name)

    def readback(self, room, tick, pointer, size):
        count = self.library.kpu_duel_history(room, tick, pointer, size)
        if count == size:
            self.rows.append(bytes(pointer).hex())
        return count


class Poll:
    """记录真实前缀；返回值和内存完全由 SDL_PollEvent 本身提供。"""
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.events = []

    def __call__(self, pointer):
        result = self.endpoint(pointer)
        if result:
            data = ct.string_at(pointer, 20)
            kind, = struct.unpack_from("=I", data)
            if kind in (0x200, 0x650, 0x651, 0x652, 0x654):
                self.events.append(data.hex())
        return result


def drive(device, window, plan, descriptor, poll, raw):
    event_stream = live(device, 600, window, descriptor)
    for callback in plan:
        poll.events.clear()
        callback()
        batch, seat2 = next(event_stream)
        raw.append({"sdl": poll.events.copy(), "batch": batch})
        yield batch, seat2


def collect(lib, version, window, path):
    attach = bind(lib, "JoystickAttachVirtual", I, I, I, I, I)
    first, second = attach(1, 6, 15, 0), attach(1, 6, 15, 0)
    assert first >= 0 and second > first
    descriptor = {"source": "sdl2", "version": version, "controller_only": True}
    with open_device(lib, first) as chosen, open_device(lib, second) as ignored:
        own = Virtual(lib, first, chosen)
        other = Virtual(lib, second, ignored)
        descriptor["identity"] = chosen.identity
        descriptor["foreign"] = ignored.identity
        descriptor["window_id"] = window.identity
        poll = Poll(lib.SDL_PollEvent)
        lib.SDL_PollEvent = poll
        raw = []
        history = History(open_native(path).library)
        stream = drive(chosen, window, actions(own, other, window), descriptor, poll, raw)
        try:
            result = practice(SimpleNamespace(library=history), [101, 102], tuple(range(4001, 4017)), stream)
        finally:
            lib.SDL_PollEvent = poll.endpoint
        return result, descriptor, raw, history.rows


def analog_expected(x, y):
    value = x / 32767, -y / 32768
    length = math.hypot(*value)
    if length <= .18:
        return 0., 0.
    progress = (length - .18) / .82
    scale = progress * progress * (3. - 2. * progress) / length
    return tuple(axis * scale for axis in value)


def verify(run, descriptor):
    obs = run["observations"]
    assert len(obs) == 80
    batch = []
    for row in obs:
        batch.extend(row["events"])
    assert all(e["action"] == "skill" for e in batch)
    assert [e["slot"] for e in batch if e["phase"] == "down"] == [*range(1, 17), 1, 4]
    assert [e["slot"] for e in batch if e["phase"] == "up"] == [*range(1, 17), 4]
    assert [e["serial"] for e in batch if e["phase"] == "cancel"] == [17]
    assert [e["serial"] for e in batch if e["phase"] == "up"] == [*range(1, 17), 18]
    assert all(e["skill"] == 4000 + e["slot"] for e in batch)
    assert [r["projected_request"] for r in obs if r["projected_request"] is not None] == list(range(1, 19))
    assert not any(r["armed"] for r in obs[61:65]) and obs[65]["armed"]
    assert run["simultaneous_trigger_rejections"] == run["inactive_rejections"] == 1
    assert not run["unbound_rejections"] and not run["unprojected_at_end"]
    assert descriptor["stopped"] == "controller-disconnected-or-remapped" and not obs[-1]["armed"]
    analog = [(o["view"]["x"], o["view"]["z"]) for o in obs[66:75]]
    for (x, y), expected in zip(analog, map(lambda v: analog_expected(*v), STICK), strict=True):
        assert math.dist((x, y), expected) < 1e-12
    return {"sticks": analog, "requested_slots": 16, "no_duplicate_or_cross_key": True,
            "focus_cancels": 1, "foreign_actions_emitted": 0, "native_ticks": len(obs)}


def main():
    path = Path(sys.argv[1])
    with runtime() as (lib, version), screen(lib) as window:
        assert window.focused(), "SDL dummy driver failed to create local focused window"
        raw, descriptor, polls, states = collect(lib, version, window, path)
    print(json.dumps(dict(run=raw, report=verify(raw, descriptor), source=descriptor, pid=os.getpid(),
                          polls=polls, states=states, challenge=sys.argv[2],
                          nativeSha256=sha256(path.read_bytes()).hexdigest()), sort_keys=True))


if __name__ == "__main__":
    main()
