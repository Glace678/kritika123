# 【模块职责】将受信的本地自编混音器绑定到显式 Python 接口，不扫描游戏目录。
# 【上游入口与下游输出】工具箱 audio 子命令输入 WAV 与逐样本控制事件，输出定长双耳声流。
# 【线程模型与不变量】控制和渲染在独占进程内串行完成。实时接口另由原生宿主使用；不将 Python 放入回调。
# 【安全修改指南（供人类与轻量 AI 阅读）】增改参数须对照 callback.cpp 并复测未知模式、超限冲量和左右声道。

from array import array
import ctypes as ct
import math
import sys

MODES = ("pass", "source", "impact", "music")
SURFACES = ("body", "armor", "glass", "ice", "stone", "water", "wood", "snow", "grate", "sand")
ROUTES = {"walk:water": "water", "sprint:water": "water", "heavy:metal": "grate",
          "break:armor": "armor", "ex:impact": "body"}
RATE = 48000
PCM = ct.POINTER(ct.c_float)


def ensure(valid, message):
    if not valid:
        raise ValueError(message)


def number(x):
    ensure(type(x) in (float, int) and math.isfinite(x), "finite input required")
    return float(x)


def whole(x):
    ensure(type(x) is int and 0 <= x <= 4294967295, "unsigned integer required")
    return x


def fields(item, keys):
    ensure(set(item) == set(keys.split()) | {"frame", "op"}, "incorrect event fields")


def bind(path):
    library = ct.CDLL(str(path.resolve(strict=True)))
    unsigned = ct.c_uint
    double = ct.c_double
    specs = {
        "start": (ct.c_int, [unsigned, unsigned]),
        "scene": (ct.c_int, [double] * 5),
        "strike": (ct.c_int, [unsigned, double, unsigned, unsigned]),
        "accent": (ct.c_int, []),
        "pcm": (ct.c_int, [PCM, PCM, unsigned, ct.c_int]),
        "read": (double, [unsigned]),
        "stop": (None, []),
    }
    for key, (result, params) in specs.items():
        entry = getattr(library, "kz_" + key)
        entry.restype = result
        entry.argtypes = params
    return library


class Events:
    def __init__(self, native, sound, tier):
        self.native = native
        self.mixer = None
        self.accepted = 0
        self.skipped = 0
        if sound:
            from p9_audio_mix import compile_mix, Mixer
            self.mixer = Mixer(compile_mix(sound, tier))

    def apply(self, item):
        op = item["op"]
        if op == "scene":
            fields(item, "direction meters speed")
            xyz = item["direction"]
            ensure(type(xyz) is list and len(xyz) == 3, "direction requires front, left, up")
            args = [number(value) for value in [*xyz, item["meters"], item["speed"]]]
            ensure(self.native.kz_scene(*args), "invalid scene or queue unavailable")
            return
        if op == "strike":
            fields(item, "surface impulse combo breaking")
            index = SURFACES.index(item["surface"])
            self.strike(index, item, 1.0)
            return
        if op == "route":
            self.route(item)
            return
        if op == "accent":
            fields(item, "")
            ensure(self.native.kz_accent(), "invalid accent or queue unavailable")
            return
        raise ValueError("unknown audio event")

    def strike(self, index, item, gain):
        impulse = number(item["impulse"])
        breaking = item["breaking"]
        ensure(type(breaking) is bool and 0 < impulse <= 10000, "invalid strike")
        ok = self.native.kz_strike(index, impulse * gain, whole(item["combo"]), int(breaking))
        ensure(ok, "invalid strike or queue unavailable")

    def route(self, item):
        fields(item, "slot impulse combo breaking length_ms")
        slot = item["slot"]
        ensure(slot in ROUTES and self.mixer, "route requires --sound and a recognized P9 slot")
        length = whole(item["length_ms"])
        ensure(length and 0 < number(item["impulse"]) <= 10000, "invalid duration or impulse")
        ensure(type(item["breaking"]) is bool, "invalid breaking event")
        whole(item["combo"])

        def pulse(_bank, key, gain, _room):
            self.strike(SURFACES.index(ROUTES[key]), item, gain)

        if self.mixer.play(slot, item["frame"] * 1000 / RATE, length, pulse):
            self.accepted += 1
        else:
            self.skipped += 1


def encode(native, segment, amount, channels):
    ensure(len(segment) == 2 * amount * channels, "truncated WAV")
    signed = array("h", segment)
    if sys.byteorder != "little":
        signed.byteswap()
    source = (ct.c_float * len(signed))(*(sample / 32768 for sample in signed))
    target = (ct.c_float * (2 * amount))()
    ensure(native.kz_pcm(source, target, amount, channels), "audio block refused")
    pcm = array("h", (round(x * 32768) for x in target))
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm.tobytes()
