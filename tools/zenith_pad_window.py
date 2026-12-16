# 【模块职责】独占式 SDL2 手柄练习窗口；只消费本窗口的焦点与关闭事件。
# 【上游入口与下游输出】pad --device 启动；每帧把失焦、重聚焦和断连转为可审计的清空帧。
# 【线程模型与不变量】SDL 主线程，不读键盘，不接管外部窗口，不请求系统级捕获。
# 【安全修改指南（供人类与轻量 AI 阅读）】重新聚焦只同步物理按住状态，不重放积压动作；关窗后立即停止。

from contextlib import contextmanager
import ctypes as ct
import struct

from zenith_pad_sdl import bind, Disconnected, on_main

VIDEO = 0x20
SHOWN = 0x04
INPUT_FOCUS = 0x200
QUIT, WINDOW = 0x100, 0x200
HIDDEN, MINIMIZED, GAINED, LOST, CLOSE = 2, 7, 12, 13, 14
CENTERED = 0x2FFF0000


class Window:
    def __init__(self, lib, handle):
        self.lib = lib
        self.handle = handle
        self.identity = lib.SDL_GetWindowID(handle)
        if not self.identity:
            raise RuntimeError("invalid practice window")
        self.closed = False
        self.enabled = self.focused()

    def focused(self):
        return bool(self.lib.SDL_GetWindowFlags(self.handle) & INPUT_FOCUS) and not self.closed

    def translate(self, raw):
        if len(raw) < 13:
            raise ValueError("partial SDL window event")
        kind, _, owner, change = struct.unpack_from("=IIIB", raw)
        if kind == QUIT or (kind == WINDOW and owner == self.identity and change == CLOSE):
            self.closed = True
            return "focus", False
        if kind == WINDOW and owner == self.identity:
            if change in (LOST, HIDDEN, MINIMIZED):
                return "focus", False
            if change == GAINED and not self.closed:
                return "focus", True
        return None

    def tick(self, count, total):
        state = "Close to stop"
        if not self.enabled:
            state = "No input - focus this window"
        label = f"Local practice | {count}/{total} | {state}"
        self.lib.SDL_SetWindowTitle(self.handle, label.encode("utf-8"))

    def collect(self, device):
        changes = device.events(self)
        if self.closed:
            return [("focus", False)]
        actual = self.focused()
        if not actual:
            self.enabled = False
            return [("focus", False)]
        if not self.enabled or any(c[0] == "focus" for c in changes):
            self.enabled = True
            return device.state(self)
        return changes


def capture(window, device, result):
    try:
        events = window.collect(device)
        if window.closed:
            result["stopped"] = "window-closed"
        return events
    except Disconnected:
        result["stopped"] = "controller-disconnected-or-remapped"
        return [("focus", False)]


def video_api(lib):
    ptr, value, flags = ct.c_void_p, ct.c_int, ct.c_uint32
    bind(lib, "CreateWindow", ptr, ct.c_char_p, value, value, value, value, flags)
    bind(lib, "DestroyWindow", None, ptr)
    bind(lib, "GetWindowID", flags, ptr)
    bind(lib, "GetWindowFlags", flags, ptr)
    bind(lib, "SetWindowTitle", None, ptr, ct.c_char_p)


@contextmanager
def screen(lib):
    on_main()
    video_api(lib)
    if lib.SDL_InitSubSystem(VIDEO) != 0:
        raise RuntimeError("SDL display unavailable; use --input for offline replay")
    try:
        handle = lib.SDL_CreateWindow(b"Local controller practice", CENTERED, CENTERED, 600, 100, SHOWN)
        if not handle:
            raise RuntimeError("cannot create the local practice window")
        try:
            yield Window(lib, handle)
        finally:
            lib.SDL_DestroyWindow(handle)
    finally:
        lib.SDL_QuitSubSystem(VIDEO)
