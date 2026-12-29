# 【模块职责】独占式 SDL2 手柄练习窗口；只消费本窗口的焦点与关闭事件。
# 【上游入口与下游输出】pad --device 启动；每帧把失焦、重聚焦和断连转为可审计的清空帧。
# 【线程模型与不变量】SDL 主线程，不读键盘，不接管外部窗口，不请求系统级捕获。
# 【安全修改指南（供人类与轻量 AI 阅读）】重新聚焦只同步物理按住状态，不重放积压动作；关窗后立即停止。

from contextlib import contextmanager
import ctypes as ct
import struct

from zenith_duel_axes import world_xyz
from zenith_pad_camera import SEAT_DIGITS, glyph
from zenith_pad_ground_cue import draw as draw_ground_cue
from zenith_pad_projection import edges, visible_edges
from zenith_pad_strike_probe import paint_strike
from zenith_pad_sdl import bind, Disconnected, on_main, poll_devices

VIDEO = 0x20
SHOWN = 0x04
INPUT_FOCUS = 0x200
NOT_VISIBLE = 0x08 | 0x40  # SDL_WINDOW_HIDDEN and SDL_WINDOW_MINIMIZED
QUIT, WINDOW = 0x100, 0x200
HIDDEN, MINIMIZED, GAINED, LOST, CLOSE = 2, 7, 12, 13, 14
CENTERED = 0x2FFF0000


class Window:
    def __init__(self, lib, handle, arena_size=None):
        self.lib = lib
        self.handle = handle
        self.arena_size = arena_size
        self.identity = lib.SDL_GetWindowID(handle)
        if not self.identity:
            raise RuntimeError("invalid practice window")
        self.closed = False
        self.focus_lost = False
        self.focus_epoch = 0
        self.last_focus_gained_epoch = 0
        self.enabled = self.focused()

    def focused(self):
        flags = self.lib.SDL_GetWindowFlags(self.handle)
        return bool(flags & INPUT_FOCUS and not flags & NOT_VISIBLE) and not self.closed

    def translate(self, raw):
        if len(raw) < 13:
            raise ValueError("partial SDL window event")
        kind, _, owner, change = struct.unpack_from("=IIIB", raw)
        if kind == QUIT or (kind == WINDOW and owner == self.identity and change == CLOSE):
            self.closed = True
            return "focus", False
        if kind == WINDOW and owner == self.identity:
            if change in (LOST, HIDDEN, MINIMIZED):
                self.focus_lost = True
                self.focus_epoch += 1
                return "focus", False
            if change == GAINED and not self.closed:
                self.last_focus_gained_epoch = self.focus_epoch
                return "focus", True
        return None

    def tick(self, count, total):
        state = "Close to stop"
        if not self.enabled:
            state = "No input - focus this window"
        label = f"Local practice | {count}/{total} | {state}"
        self.lib.SDL_SetWindowTitle(self.handle, label.encode("utf-8"))

    def collect(self, device):
        return self.collect_seats((device,))[0]

    def collect_seats(self, devices):
        changes = poll_devices(devices, self)
        if not self.focused():
            self.enabled = False
            return neutral_seats(devices)
        if not self.enabled or any(change[0] == "focus" for change in changes[0]):
            self.enabled = True
            return tuple(device.state(self) for device in devices)
        return changes


def neutral_seats(devices):
    return tuple([("focus", False)] for device in devices)


def capture_seats(window, devices, result):
    try:
        changes = window.collect_seats(devices)
        if window.closed:
            result["stopped"] = "window-closed"
        return changes
    except Disconnected:
        result["stopped"] = "controller-disconnected-or-remapped"
        return neutral_seats(devices)


def capture(window, device, result):
    return capture_seats(window, (device,), result)[0]


def video_api(lib):
    ptr, value, flags = ct.c_void_p, ct.c_int, ct.c_uint32
    bind(lib, "CreateWindow", ptr, ct.c_char_p, value, value, value, value, flags)
    bind(lib, "DestroyWindow", None, ptr)
    bind(lib, "GetWindowID", flags, ptr)
    bind(lib, "GetWindowFlags", flags, ptr)
    bind(lib, "SetWindowTitle", None, ptr, ct.c_char_p)


@contextmanager
def screen(lib, arena=False, arena_size=None):
    on_main()
    video_api(lib)
    if lib.SDL_InitSubSystem(VIDEO) != 0:
        raise RuntimeError("SDL display unavailable; use --input for offline replay")
    try:
        width, height = (ARENA_WIDTH, ARENA_HEIGHT) if arena else (600, 100)
        if arena_size is not None:
            width, height = arena_size
        handle = lib.SDL_CreateWindow(b"Local controller practice", CENTERED, CENTERED, width, height, SHOWN)
        if not handle:
            raise RuntimeError("cannot create the local practice window")
        try:
            yield Window(lib, handle, arena_size)
        finally:
            lib.SDL_DestroyWindow(handle)
    finally:
        lib.SDL_QuitSubSystem(VIDEO)

class Rect(ct.Structure):
    _fields_ = [(name, ct.c_int) for name in ("x", "y", "w", "h")]


ARENA_WIDTH = 800
ARENA_HEIGHT = 450


def arena_api(lib):
    pointer, integer = ct.c_void_p, ct.c_int
    bind(lib, "CreateRenderer", pointer, pointer, integer, ct.c_uint32)
    bind(lib, "DestroyRenderer", None, pointer)
    bind(lib, "SetRenderDrawColor", integer, pointer, *(ct.c_uint8,) * 4)
    bind(lib, "RenderClear", integer, pointer)
    bind(lib, "RenderFillRect", integer, pointer, ct.POINTER(Rect))
    bind(lib, "RenderDrawLine", integer, pointer, *(integer,) * 4)
    bind(lib, "RenderPresent", None, pointer)


def set_letterbox(window, renderer):
    ptr, integer, real = ct.c_void_p, ct.c_int, ct.c_float
    lib = window.lib
    logical = bind(lib, "RenderSetLogicalSize", integer, ptr, integer, integer)
    output = bind(lib, "GetRendererOutputSize", integer, ptr, ct.POINTER(integer), ct.POINTER(integer))
    scale = bind(lib, "RenderGetScale", None, ptr, ct.POINTER(real), ct.POINTER(real))
    width, height = integer(), integer()
    ArenaView.check(output(renderer, ct.byref(width), ct.byref(height)))
    ArenaView.check(logical(renderer, ARENA_WIDTH, ARENA_HEIGHT))
    x, y = real(), real()
    scale(renderer, ct.byref(x), ct.byref(y))
    expected = min(width.value / ARENA_WIDTH, height.value / ARENA_HEIGHT)
    if expected <= 0 or abs(x.value - expected) > 1e-5 or abs(y.value - expected) > 1e-5:
        raise RuntimeError("SDL2 logical fit unavailable (check SDL_RENDER_LOGICAL_SIZE_MODE)")


class ArenaView:
    """Display one immutable post-step snapshot; never advance or modify the practice world."""

    def __init__(self, window, renderer):
        self.window = window
        self.api = window.lib
        self.letterbox = window.arena_size is not None
        self.renderer = renderer
        self.label = None
        self.style = ()
        self.frame_data = None
        self.bot = None
        self.warning_bounds = None
        self.warning_camera = None
        self.msdf_captions = None
        self.present_hz = 60
        self.present_focused = window.focused()
        self.pending_present = None
        self.ground_cue = False
        self.strike_caption = ""
        self.mount = None
        self.ghost_guide = ()

    def color(self, rgb):
        self.check(self.api.SDL_SetRenderDrawColor(self.renderer, *rgb, 255))

    @staticmethod
    def check(result):
        if result != 0:
            raise RuntimeError("SDL2 could not render the local arena")

    def box(self, x, y, width, height, rgb):
        if width > 0 and height > 0:
            self.color(rgb)
            self.check(self.api.SDL_RenderFillRect(self.renderer, ct.byref(Rect(x, y, width, height))))

    def line(self, start, end):
        self.check(self.api.SDL_RenderDrawLine(self.renderer, *start, *end))

    @staticmethod
    def project(position):
        x, y, z = world_xyz(position)
        return round(400 + x * 43 - z * 19), round(305 + z * 12 - y * 40)

    def floor(self):
        self.color((67, 84, 100))
        for i in range(-5, 6):
            self.line(self.project((i, -4, 0)), self.project((i, 4, 0)))
        for j in range(-4, 5):
            self.line(self.project((-5, j, 0)), self.project((5, j, 0)))

    @staticmethod
    def size():
        return ARENA_WIDTH, ARENA_HEIGHT

    def figure(self, actor, color, point):
        x, y = point
        self.box(x - 8, y - 31, 16, 22, color)
        self.box(x - 6, y - 42, 12, 11, color)
        self.box(x - 8, y - 9, 5, 9, color)
        self.box(x + 3, y - 9, 5, 9, color)
        if actor["fields"]["event"] & 8:
            self.box(x - 4, y - 49, 8, 5, (255, 226, 127))

    def locate(self, actor, seat, frame):
        if frame is None:
            return self.project(actor["position"])
        if frame["status"] != 1 or not frame.get("seatVisibility", (True, True))[seat]:
            return None
        x, y = frame[("primary", "secondary")[seat]]
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None
        return round(x * ARENA_WIDTH), round(y * ARENA_HEIGHT)

    def project_iso(self, point):
        x, y, z = point
        return self.project((x, z, y))

    def draw_relative_volume(self, snapshot, frame):
        if frame is None:
            center = world_xyz(snapshot["actors"][1]["position"])
            segments = [(self.project_iso(a), self.project_iso(b)) for a, b in edges(center, self.warning_bounds)]
        elif self.warning_camera is not None:
            segments = visible_edges(self.warning_camera, frame, snapshot, self.warning_bounds, self.size())
        else:
            return
        self.color((235, 111, 53))
        for start, end in segments:
            self.line(start, end)

    def display_focused(self):
        return self.window.focused() and not self.window.focus_lost

    def draw_bot_warning(self, snapshot, frame):
        if self.bot is None or self.bot.pending is None or not self.display_focused():
            return False
        if self.warning_bounds is not None:
            self.draw_relative_volume(snapshot, frame)
        if self.ground_cue:
            draw_ground_cue(self, snapshot, frame)
        self.box(388, 23, 24, 20, (222, 96, 39))
        self.box(398, 26, 4, 8, (255, 243, 189))
        self.box(398, 36, 4, 3, (255, 243, 189))
        return True

    def damage_labels(self, frame):
        if frame is None:
            return
        for item in frame["sprites"]:
            if self.msdf_captions is None:
                glyph(self, item, "hudSafeArea" in frame)
            else:
                self.msdf_captions.draw(item, SEAT_DIGITS[item["serial"] % 2], Rect)

    def observe_display_state(self, snapshot):
        focused = self.display_focused()
        if self.mount is not None and self.mount.active:
            self.mount.observe(snapshot, focused)
        if self.frame_data is not None:
            self.frame_data.take(snapshot, focused)
        if snapshot["tick"] == 1:
            self.strike_caption = ""
        if snapshot.get("strikeProbe"):
            outcomes = "/".join(row["outcome"] for row in snapshot["strikeProbe"])
            self.strike_caption = f" | Checked point t{snapshot['tick']}: {outcomes}"
        return focused

    def clear(self):
        background = (17, 26, 39)
        if self.letterbox:
            self.color((0, 0, 0))
            self.check(self.api.SDL_RenderClear(self.renderer))
            self.box(0, 0, ARENA_WIDTH, ARENA_HEIGHT, background)
            return
        self.color(background)
        self.check(self.api.SDL_RenderClear(self.renderer))

    def draw(self, snapshot, frame=None):
        on_main()
        if self.window.closed:
            return
        active = self.observe_display_state(snapshot)
        if self.present_hz == 30 and active == self.present_focused and snapshot["tick"] % 2:
            self.pending_present = (snapshot, frame)
            return
        self.present_focused = active
        self.pending_present = None
        self.paint(snapshot, frame)

    def flush(self):
        pending = self.pending_present
        self.pending_present = None
        if pending is not None and not self.window.closed:
            self.paint(*pending)

    def draw_ghost_guide(self, tick):
        if not 1 <= tick <= len(self.ghost_guide) or not self.display_focused():
            return
        x, y = self.project_iso(self.ghost_guide[tick - 1])
        self.color((181, 148, 255))
        points = ((x, y - 57), (x + 10, y - 46), (x, y - 35), (x - 10, y - 46), (x, y - 57))
        for start, end in zip(points, points[1:]):
            self.line(start, end)

    def paint(self, snapshot, frame):
        actors = snapshot["actors"]
        hp = tuple(actor["fields"]["hp"] for actor in actors)
        scores = snapshot["counts"]["scores"]
        self.clear()
        self.draw_scene(snapshot, frame)
        self.draw_actors(actors, hp, frame)
        self.damage_labels(frame)
        for row in snapshot.get("strikeProbe", ()):
            paint_strike(self, snapshot, frame, row)
        self.update_caption(hp, scores, frame, self.data_caption(frame))
        warned = self.draw_bot_warning(snapshot, frame)
        self.api.SDL_RenderPresent(self.renderer)
        if warned:
            self.bot.mark_visible(snapshot["tick"])

    def draw_scene(self, snapshot, frame):
        if frame is None:
            self.floor()
            self.draw_ghost_guide(snapshot["tick"])
        elif "sceneWire" in frame:
            # X-ray reference only, not filled depth rendering. Actor anchors are checked natively.
            self.color((82, 105, 130))
            for start, end in frame["sceneWire"]:
                self.line(start, end)

    def draw_actors(self, actors, hp, frame):
        colors = ((78, 204, 236), (251, 121, 104))
        for seat, actor in enumerate(actors):
            color = colors[seat]
            point = self.locate(actor, seat, frame)
            if point is not None:
                if seat == 0 and self.mount is not None and self.mount.active:
                    self.mount.draw(self, point)
                self.figure(actor, color, point)
            x = (32, 488)[seat]
            self.box(x, 24, 280, 12, (40, 51, 64))
            # Native local Arena maxHp is 10000; use the original health bar division.
            self.box(x, 24, max(0, min(280, hp[seat] * 280 // 10000)), 12, color)

    def data_caption(self, frame):
        label = self.strike_caption
        if self.ghost_guide:
            label += " | Purple: recorded seat 1 (guide only)"
        if frame is not None and frame.get("hudSafeCrowded"):
            label += " | Damage labels temporarily hidden: frame crowded"
        if self.frame_data is not None:
            self.frame_data.draw(self)
            label += self.frame_data.caption()
        course = getattr(self.bot, "caption", None)
        if course is not None:
            label += course()
        return label

    def update_caption(self, hp, scores, frame, data_label):
        focused = self.display_focused()
        wire = frame is not None and "sceneWire" in frame
        ground = bool(self.ground_cue)
        status = (hp, scores, focused, self.style, data_label, ground, wire)
        if status == self.label:
            return
        self.label = status
        note = "" if focused else " | Focus to play"
        if ground:
            note += " | Authored floor: warning time only"
        if wire:
            note += " | Authored x-ray wire"
        style = " | ".join(grade + (": " + cue if cue else "") for grade, cue in self.style)
        if style:
            style = " | Style " + style
        title = f"Local arena | HP {hp[0]} : {hp[1]} | Hits {scores}{style}{data_label}{note}"
        self.api.SDL_SetWindowTitle(self.window.handle, title.encode("utf-8"))


@contextmanager
def arena_output(window):
    on_main()
    arena_api(window.lib)
    renderer = window.lib.SDL_CreateRenderer(window.handle, -1, 1)  # SDL_RENDERER_SOFTWARE
    if not renderer:
        raise RuntimeError("SDL2 software arena rendering unavailable")
    try:
        if window.arena_size is not None:
            set_letterbox(window, renderer)
        view = ArenaView(window, renderer)
        yield view
        view.flush()
    finally:
        window.lib.SDL_DestroyRenderer(renderer)
