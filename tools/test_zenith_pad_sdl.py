# 【模块职责】在独立 Linux 进程用 SDL2 虚拟控制器经过真实事件泵，验证两侧触发、串键隔离、取消与热拔出。
# 【上游入口与下游输出】只接受脚本自己创建的虚拟设备；可导出供 pad --input 复跑的本地输入。
# 【线程模型与不变量】单线程，创建后立即检查设备类型和身份。仅向虚拟实例写测试值，不触碰物理设备。
# 【安全修改指南（供人类与轻量 AI 阅读）】真实手柄、窗口焦点、原生游戏和物理反馈另验，不把虚拟测试当作实机。

import argparse
from contextlib import contextmanager
import ctypes as ct
import json
from pathlib import Path
from unittest import TestCase

from zenith_pad import Pad
from zenith_pad_practice import update
from zenith_pad_sdl import bind, Disconnected, open_device, runtime


class Virtual:
    def __init__(self, lib):
        self.lib = lib
        value, ptr = ct.c_int, ct.c_void_p
        bind(lib, "JoystickAttachVirtual", value, value, value, value, value)
        bind(lib, "JoystickDetachVirtual", value, value)
        bind(lib, "JoystickIsVirtual", value, value)
        bind(lib, "JoystickGetDeviceInstanceID", value, value)
        bind(lib, "NumJoysticks", value)
        bind(lib, "JoystickSetVirtualAxis", value, ptr, value, ct.c_int16)
        bind(lib, "JoystickSetVirtualButton", value, ptr, value, ct.c_uint8)
        self.index = lib.SDL_JoystickAttachVirtual(1, 6, 15, 0)
        if self.index < 0 or not lib.SDL_JoystickIsVirtual(self.index):
            raise RuntimeError("could not create a virtual controller")
        self.id = lib.SDL_JoystickGetDeviceInstanceID(self.index)
        self.joy = None
        if self.id < 0:
            raise RuntimeError("invalid virtual device identity")

    def attach(self, device):
        if device.identity != self.id:
            raise RuntimeError("wrong controller instance")
        self.joy = self.lib.SDL_GameControllerGetJoystick(device.handle)

    def detach(self):
        for index in range(self.lib.SDL_NumJoysticks()):
            if self.lib.SDL_JoystickGetDeviceInstanceID(index) == self.id:
                if not self.lib.SDL_JoystickIsVirtual(index):
                    raise RuntimeError("virtual identity changed")
                if self.lib.SDL_JoystickDetachVirtual(index) != 0:
                    raise RuntimeError("could not release test controller")
                self.joy = None
                return
        raise RuntimeError("virtual device missing")

    def axis(self, code, raw):
        if self.joy is None or self.lib.SDL_JoystickSetVirtualAxis(self.joy, code, raw) != 0:
            raise RuntimeError("virtual axis rejected")
        self.lib.SDL_PumpEvents()

    def press(self, code, state):
        if self.joy is None or self.lib.SDL_JoystickSetVirtualButton(self.joy, code, state) != 0:
            raise RuntimeError("virtual button rejected")
        self.lib.SDL_PumpEvents()


@contextmanager
def attached(lib):
    pad = Virtual(lib)
    try:
        with open_device(lib, pad.index) as device:
            pad.attach(device)
            yield pad, device
    finally:
        if pad.joy is not None:
            pad.detach()


def cycle(source, device, other):
    yield device.initial()
    source.axis(1, -32768)
    source.press(8, True)
    source.press(8, False)
    yield device.events()
    for _ in range(20):
        yield device.events()
    source.axis(1, 0)
    yield device.events()
    for axis in (4, 5):
        source.axis(axis, 32767)
        for key in (2, 3, 0, 1, 11, 14, 12, 13):
            other.press(0, True)
            source.press(key, True)
            source.press(key, False)
            other.press(0, False)
            yield device.events()
            for _ in range(10):
                yield device.events()
        source.axis(axis, -32768)
        yield device.events()
    source.axis(4, 32767)
    source.axis(5, 32767)
    source.press(0, True)
    source.axis(5, -32768)
    source.press(0, False)
    source.axis(4, -32768)
    yield device.events()
    source.axis(5, 32767)
    source.press(1, True)
    source.axis(5, -32768)
    source.axis(4, 32767)
    source.press(1, False)
    source.axis(4, -32768)
    yield device.events()
    source.press(1, True)
    source.press(1, False)
    yield device.events()


def evaluate(batches):
    pad = Pad(list(range(1, 17)))
    events = []
    for group in batches:
        for event in group:
            events.extend(update(pad, event))
    begin = [edge for edge in events if edge.phase == "down"]
    end = [edge for edge in events if edge.phase == "up"]
    expected = [0, *range(1, 17), 12, 0]
    if [e.slot for e in begin] != expected or [e.end("up") for e in begin] != end:
        raise ValueError("SDL2 chord mismatch")
    if pad.conflicts != 1 or begin[0].action != "lock" or end[-1].action != "dodge":
        raise ValueError("control action mismatch")
    if pad.owner or not pad.neutral():
        raise ValueError("held control after release")


def run():
    with runtime() as (lib, version), attached(lib) as (first, device), attached(lib) as (second, _):
        batches = list(cycle(first, device, second))
        evaluate(batches)
        second.detach()
        device.events()
        first.detach()
        try:
            device.events()
        except Disconnected:
            return version, [dict(events=items, second=0) for items in batches]
        raise AssertionError("detached controller still accepted")


class VirtualControls(TestCase):
    def test_virtual_gamepads(self):
        version, rows = run()
        self.assertEqual(version[0], 2)
        self.assertGreater(len(rows), 200)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    revision, trace = run()
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(trace, out, separators=(",", ":"))
    print(json.dumps(dict(sdl2=revision, frames=len(trace), slots=16, disconnected=True, hardware=False)))
