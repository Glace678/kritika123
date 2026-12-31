# 【模块职责】Windows/Linux 独立练习进程的 SDL2 手柄事件桥，只读指定设备，不抓键盘、不向其他窗口发送按键。
# 【上游入口与下游输出】显式打开本次选择的设备索引，启动后仅按实例编号取事件，返回标准轴和按键值。
# 【线程模型与不变量】在主线程独占 SDL 事件泵。宿主已有 SDL 时直接调用翻译函数，不创建第二个事件泵。
# 【安全修改指南（供人类与轻量 AI 阅读）】按官方 SDL2 事件布局解释；虚拟回归和物理手柄验收分开记录。

from contextlib import contextmanager
import ctypes as ct
import os
from pathlib import Path
import struct
import sys
import threading

from zenith_pad import AXES
from zenith_physics import integer

CONTROLLERS = 0x2000
AXIS, DOWN, UP, ADDED, REMOVED, REMAPPED = range(0x650, 0x656)
START = 6  # SDL_CONTROLLER_BUTTON_START
RIGHT_SHOULDER = 10  # SDL_CONTROLLER_BUTTON_RIGHTSHOULDER
KEYS = {0: "a", 1: "b", 2: "x", 3: "y", 8: "r3", 11: "up", 12: "down", 13: "left", 14: "right"}


class Disconnected(RuntimeError):
    """本次设备绑定失效，需由玩家重新选择。"""


def bind(lib, name, result, *args):
    endpoint = getattr(lib, "SDL_" + name)
    endpoint.argtypes = args
    endpoint.restype = result
    return endpoint


def controller_library():
    if sys.platform.startswith("linux"):
        return ct.CDLL("libSDL2-2.0.so.0")
    if sys.platform == "win32":
        bundled = Path(__file__).resolve().parent / "native" / "SDL2.dll"
        path = Path(os.environ.get("KRITIKA_SDL2_DLL", bundled))
        if not path.is_absolute() or not path.is_file():
            raise RuntimeError("set KRITIKA_SDL2_DLL to the absolute path of the matching official SDL2.dll")
        # Resolve this copy's own dependencies and Windows system DLLs, not the working directory.
        return ct.CDLL(str(path), winmode=0x00000100 | 0x00000800)
    raise RuntimeError("standalone adapter requires Windows or Linux with SDL2")


def api():
    if ct.sizeof(ct.c_void_p) not in (4, 8):
        raise RuntimeError("unsupported SDL2 pointer size")
    lib = controller_library()
    ptr, value, flags = ct.c_void_p, ct.c_int, ct.c_uint32
    version = (ct.c_uint8 * 3)()
    bind(lib, "GetVersion", None, ptr)(ct.byref(version))
    if version[0] != 2 or tuple(version) < (2, 0, 14):
        raise RuntimeError("SDL 2.0.14 or later in the SDL2 line required")
    bind(lib, "WasInit", flags, flags)
    bind(lib, "InitSubSystem", value, flags)
    bind(lib, "QuitSubSystem", None, flags)
    bind(lib, "IsGameController", value, value)
    bind(lib, "GameControllerOpen", ptr, value)
    bind(lib, "GameControllerClose", None, ptr)
    bind(lib, "GameControllerGetJoystick", ptr, ptr)
    bind(lib, "JoystickInstanceID", value, ptr)
    bind(lib, "GameControllerGetAttached", value, ptr)
    bind(lib, "GameControllerGetAxis", ct.c_int16, ptr, value)
    bind(lib, "GameControllerGetButton", ct.c_uint8, ptr, value)
    bind(lib, "PollEvent", value, ptr)
    bind(lib, "PumpEvents", None)
    return lib, tuple(version)


def translate(raw, identity, restart=False, parry=False):
    if not isinstance(raw, bytes) or len(raw) < 20:
        raise ValueError("incomplete SDL2 event")
    kind, _, owner = struct.unpack_from("=IIi", raw)
    if owner != identity or kind == ADDED:
        return None
    if kind in (REMOVED, REMAPPED):
        raise Disconnected("controller removed or remapped")
    key = raw[12]
    if kind == AXIS and key < len(AXES):
        return "axis", AXES[key], struct.unpack_from("=h", raw, 16)[0]
    if restart and kind in (DOWN, UP) and key == START:
        if raw[13] != int(kind == DOWN):
            raise ValueError("SDL2 Start event state mismatch")
        return "restart", kind == DOWN
    if parry and kind in (DOWN, UP) and key == RIGHT_SHOULDER:
        if raw[13] != int(kind == DOWN):
            raise ValueError("SDL2 shoulder state mismatch")
        return "parry", kind == DOWN
    if kind in (DOWN, UP) and key in KEYS:
        if raw[13] != int(kind == DOWN):
            raise ValueError("SDL2 event state mismatch")
        return "button", KEYS[key], kind == DOWN
    return None


def on_main():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("the controller event pump belongs to the main thread")


@contextmanager
def runtime():
    on_main()
    lib, version = api()
    if lib.SDL_WasInit(0):
        raise RuntimeError("do not take over an active SDL host")
    if lib.SDL_InitSubSystem(CONTROLLERS) != 0:
        raise RuntimeError("could not start standalone controller input")
    try:
        yield lib, version
    finally:
        lib.SDL_QuitSubSystem(CONTROLLERS)


class Device:
    def __init__(self, lib, handle):
        joystick = lib.SDL_GameControllerGetJoystick(handle)
        if not joystick:
            raise Disconnected("controller has no joystick")
        self.identity = lib.SDL_JoystickInstanceID(joystick)
        if self.identity < 0:
            raise Disconnected("invalid controller identity")
        self.lib = lib
        self.handle = handle
        self.buffer = (ct.c_uint64 * 8)()
        self.restart_enabled = self.parry_enabled = False

    def require_live(self):
        on_main()
        if self.handle is None or not self.lib.SDL_GameControllerGetAttached(self.handle):
            raise Disconnected("controller no longer attached")

    def initial(self, surface=None):
        # 丢弃选中前的事件；从当前物理按住状态建立屏障，不将热插拔误认成一次按键。
        self.events(surface)
        return self.state(surface)

    def state(self, surface=None):
        self.require_live()
        samples = [("focus", False)]
        for index, key in enumerate(AXES):
            samples.append(("axis", key, self.lib.SDL_GameControllerGetAxis(self.handle, index)))
        for index, key in KEYS.items():
            state = self.lib.SDL_GameControllerGetButton(self.handle, index)
            samples.append(("button", key, bool(state)))
        if self.restart_enabled:
            samples.append(("restart", bool(self.lib.SDL_GameControllerGetButton(self.handle, START))))
        if self.parry_enabled:
            samples.append(("parry", bool(self.lib.SDL_GameControllerGetButton(self.handle, RIGHT_SHOULDER))))
        self.require_live()
        return samples + [("focus", surface is None or surface.focused())]

    def events(self, surface=None):
        return poll_devices((self,), surface)[0]


def poll_devices(devices, surface=None):
    lib = devices[0].lib
    buffer = devices[0].buffer
    by_identity = {device.identity: [] for device in devices}
    restart = {device.identity for device in devices if device.restart_enabled}
    parry = {device.identity for device in devices if device.parry_enabled}
    if len(by_identity) != len(devices):
        raise ValueError("choose two different SDL controller instances")
    for device in devices:
        device.require_live()
    lib.SDL_PumpEvents()
    for _ in range(4096):
        if not lib.SDL_PollEvent(ct.byref(buffer)):
            break
        raw = bytes(buffer)
        owner = struct.unpack_from("=i", raw, 8)[0]
        if owner in by_identity:
            event = translate(raw, owner, owner in restart, owner in parry)
            if event is not None:
                by_identity[owner].append(event)
                continue
        if surface is None:
            continue
        event = surface.translate(raw)
        if event is None:
            continue
        for batch in by_identity.values():
            batch.append(event)
    else:
        raise RuntimeError("controller queue overflow; stop rather than skip input")
    for device in devices:
        device.require_live()
    return tuple(by_identity[device.identity] for device in devices)


@contextmanager
def open_device(lib, index):
    on_main()
    integer(index, 0, 65535)
    if not lib.SDL_IsGameController(index):
        raise ValueError("select one mapped SDL2 controller index")
    handle = lib.SDL_GameControllerOpen(index)
    if not handle:
        raise Disconnected("cannot open selected controller")
    device = None
    try:
        device = Device(lib, handle)
        yield device
    finally:
        if device is not None:
            device.handle = None
        lib.SDL_GameControllerClose(handle)
