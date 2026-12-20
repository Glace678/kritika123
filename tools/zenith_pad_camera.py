"""【模块职责】为活练习提供原生双焦点和已确认击中的数字。
【上游入口与下游输出】显式作者三角形场景；同一次已接收的房间帧驱动 SDL。
【线程模型与不变量】单线程顺序；真初帧建立基准，失败镜位不画角色或数字。
【安全修改指南】验证三个计分证据和 native glyph，别用玩家输入或旧位置猜伤害。
"""

from contextlib import contextmanager

from math import hypot

from zenith_duel_caption_view import health, load_scene, score_changes, verified_digits
from zenith_physics_camera import DuelCamera
from zenith_physics_motion import spring
from zenith_pad_projection import (
    Perspective, audio_obstruction, dot, matches, scene_edges, visible_anchor, wire_pixels,
)

STROKES = ("abcdef", "bc", "abdeg", "abcdg", "bcfg",
           "acdfg", "acdefg", "abc", "abcdefg", "abcdfg")
SEGMENTS = (("a", 1, 0, 3, 1), ("b", 4, 1, 1, 2), ("c", 4, 4, 1, 2),
            ("d", 1, 6, 3, 1), ("e", 0, 4, 1, 2), ("f", 0, 1, 1, 2), ("g", 1, 3, 3, 1))
DIGIT_COLOR = (255, 235, 156)
SEAT_DIGITS = ((146, 227, 246), (255, 175, 157))


def glyph(view, sprite, seat_colors=False):
    x0, y0, x1, y1 = sprite["rect"]
    dx, dy = (x1 - x0) / 5, (y1 - y0) / 7
    active = STROKES[sprite["glyph"]]
    color = DIGIT_COLOR
    if seat_colors:
        color = SEAT_DIGITS[sprite["serial"] % 2]
    for code, x, y, w, h in SEGMENTS:
        if code in active:
            left, top = round(x0 + x * dx), round(y0 + y * dy)
            right, bottom = round(x0 + (x + w) * dx), round(y0 + (y + h) * dy)
            view.box(left, top, right - left, bottom - top, color)


class HitSpring:
    def __init__(self, window, native):
        self.window = window
        self.native = native
        if not hasattr(native, "kpu_camera_spring"):
            raise ValueError("native camera spring ABI unavailable")
        self.clear()

    def clear(self):
        self.state = [0.] * 8
        self.focus_epoch = self.window.focus_epoch

    def advance(self, hits):
        if not self.window.focused() or self.focus_epoch != self.window.focus_epoch:
            self.clear()
            return None
        power = max((amount for _, amount in hits), default=0) / 600
        step = spring(self.native, dict(state=self.state, kick=[-2.8 * power, 5.4 * power, 0., 0.],
                                        seconds=1. / 60.))
        self.state = step["state"]
        pitch, arm = self.state[:2]
        return max(-.08, min(.08, pitch)), max(-.16, min(.16, arm))


class LiveCamera:
    def __init__(self, view, native, scene, ticks, wire=False, hit_spring=False, safe_hud=False):
        self.view = view
        self.native = native
        self.scene = scene
        self.ticks = ticks
        self.wire = scene_edges(scene["positions"], scene["triangles"]) if wire else None
        self.camera = None
        self.hit_spring = HitSpring(view.window, native) if hit_spring else None
        self.hits = {}
        self.safe_hud = safe_hud
        self.restart()

    def close(self):
        if self.camera is not None:
            self.camera.close()
            self.camera = None

    def restart(self):
        # 在同一已校验几何上重建时间轴，不保留旧镜位、布局或命中缓存。
        self.close()
        self.hits.clear()
        if self.hit_spring is not None:
            self.hit_spring.clear()
        self.camera = DuelCamera(self.native, self.scene, None, self.ticks)
        if self.safe_hud:
            self.camera.hud.use_camera_safe_area()

    def listener(self, current, target, occlusion=False, reflection_face=None):
        tick = current["tick"]
        if not self.window_ready() or not 1 <= tick <= len(self.camera.frames):
            return None
        frame = self.camera.frames[tick - 1]
        if frame is None or frame["tick"] != tick or frame["status"] != 1 or self.camera.presenter is not None:
            return None
        projector = Perspective(frame, self.camera.options["aspect"])
        if not matches(projector, self.camera, frame, current["actors"]):
            return None
        point = self.camera.locate(current["actors"][target])
        offset = tuple(a - b for a, b in zip(point, projector.eye, strict=True))
        # The legacy mixer takes listener front / left / up, not camera right / up / depth.
        direction = [dot(offset, projector.forward), -dot(offset, projector.right), dot(offset, projector.up)]
        distance = hypot(*direction)
        if not .25 <= distance <= 90:
            return None
        source = dict(frame=0, op="scene", direction=direction, meters=distance, speed=0.0)
        if occlusion:
            source["occluded"] = audio_obstruction(self.camera, projector, point)
        if reflection_face is not None:
            from zenith_audio_reflection import reflection

            source["reflection"] = reflection(self.camera, projector, point, reflection_face)
        return source

    def window_ready(self):
        return self.camera is not None and self.view.window.focused()

    def frame(self, previous, current):
        tick = current["tick"]
        if tick == 1:
            self.camera.hud.history[0] = (0, health(previous), ())
        hits = score_changes(previous, current)
        for seat, amount in hits:
            self.hits[2 * tick + seat] = dict(amount=amount, tick=tick)
        self.hits = {serial: hit for serial, hit in self.hits.items() if tick - hit["tick"] < 36}
        orbit = self.hit_spring.advance(hits) if self.hit_spring is not None else None
        self.camera.submit(tick, current, orbit=orbit)
        frame = self.camera.frames[tick - 1]
        if frame["status"] != 1 and self.hit_spring is not None:
            self.hit_spring.clear()
        verified_digits(frame["sprites"], self.hits)
        self.view.warning_camera = self.camera
        if self.wire is not None:
            frame = self.wire_frame(frame, current["actors"])
        self.view.draw(current, frame)

    def wire_frame(self, frame, actors):
        output = dict(frame, sceneWire=(), seatVisibility=(False, False), sprites=())
        if frame["status"] != 1:
            return output
        projector = Perspective(frame, self.camera.options["aspect"])
        if not matches(projector, self.camera, frame, actors):
            return output
        output["sceneWire"] = wire_pixels(projector, self.wire, self.view.size())
        visible = [visible_anchor(self.camera, projector, actor) for actor in actors]
        output["seatVisibility"] = visible
        output["sprites"] = [sprite for sprite in frame["sprites"] if visible[sprite["serial"] % 2]]
        return output


@contextmanager
def live_camera(view, api, options, ticks, wire=False, hit_spring=False):
    scene = load_scene(*options[:2])
    safe_hud = len(options) >= 3 and options[2]
    scene["viewport"] = list(view.size())
    scene["aspect"] = scene["viewport"][0] / scene["viewport"][1]
    camera = LiveCamera(view, api.library, scene, ticks, wire, hit_spring, safe_hud)
    try:
        if len(options) >= 4 and options[3]:
            from zenith_pad_msdf import CaptionTextures

            view.msdf_captions = CaptionTextures(api.library, view)
        yield camera
    finally:
        if view.msdf_captions is not None:
            view.msdf_captions.close()
            view.msdf_captions = None
        camera.close()
