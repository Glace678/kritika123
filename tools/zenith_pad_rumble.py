# 【模块职责】将已核验本地练习反馈送到显式选择的 SDL2 控制器。
# 【上游入口与下游输出】pad --device ... --rumble 传真实练习反馈；不发送键盘或跨进程事件。
# 【线程模型与不变量】SDL 主线程专用；非零脉冲至多50ms，失焦或结束立刻清理且不复播。
# 【安全修改指南】不代替实机马达测量；检查 capability、离焦、断开及时限，不默认驱动设备。

from contextlib import contextmanager
import ctypes as ct

from zenith_pad_sdl import Disconnected, bind, on_main

PULSE_MS = 50


class Rumble:
    def __init__(self, device, window):
        self.device = device
        self.window = window
        self.active = False
        self.accepted = 0
        self.stops = 0
        self.stop_unavailable = 0
        try:
            has = bind(device.lib, "GameControllerHasRumble", ct.c_int, ct.c_void_p)
            self.send = bind(device.lib, "GameControllerRumble", ct.c_int,
                             ct.c_void_p, ct.c_uint16, ct.c_uint16, ct.c_uint32)
        except AttributeError as missing:
            raise RuntimeError("controller rumble requires SDL2 2.0.18 or later") from missing
        device.require_live()
        if not has(device.handle):
            raise RuntimeError("the selected SDL2 controller does not support rumble")

    def frame(self, motors):
        on_main()
        if not self.window.focused() or motors is None:
            self.stop()
            return
        left, right, duration = (motors[key] for key in ("left_u16", "right_u16", "duration_ms"))
        if not (left or right) or duration < 1:
            self.stop()
            return
        self.device.require_live()
        if self.send(self.device.handle, left, right, min(duration, PULSE_MS)) != 0:
            raise RuntimeError("SDL2 rejected the selected controller's rumble")
        self.active = True
        self.accepted += 1

    def stop(self):
        on_main()
        if not self.active:
            return
        try:
            self.device.require_live()
            if self.send(self.device.handle, 0, 0, 0) != 0:
                self.stop_unavailable += 1
            else:
                self.stops += 1
        except Disconnected:
            # A physically detached device cannot receive a stop; no request exceeds PULSE_MS.
            self.stop_unavailable += 1
        finally:
            self.active = False

    def report(self):
        return dict(api="SDL_GameControllerRumble", accepted=self.accepted,
                    explicit_stops=self.stops, unavailable_stops=self.stop_unavailable,
                    max_request_ms=PULSE_MS, physical_motor_verified=False)


@contextmanager
def rumble_output(device, window):
    output = Rumble(device, window)
    try:
        yield output
    finally:
        output.stop()
