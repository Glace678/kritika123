"""【模块职责】在机主指定的已知自有动态库中实际生成 48 kHz 声学试听，不读取原游戏进程。
【上下游】受信单声源库、示例室内几何和真实或自合成的单声道 PCM→双耳 PCM、粗粒度触觉轨。
【不变量】每个渲染持有独立生命周期；浏览器不能指定动态库路径；不调用外部宿主注册接口。
【修改指南】立体声只来自真正的回调输出；频谱驱动的建议与实体马达的物理测量分开。
"""

import ctypes as ct
import hashlib
import io
import math
import os
from pathlib import Path
import wave
import numpy as np

SR = 48000
F = ct.POINTER(ct.c_float)
D = ct.POINTER(ct.c_double)
U = ct.POINTER(ct.c_uint32)
MATS = {"stone": 0, "wood": 1, "metal": 2, "water": 3, "air": 4}
CASES = ("open", "stone", "wood", "metal", "water", "corner", "clear", "reflection", "above", "below")


def checked_file(path, digest, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("regular, explicitly selected local file expected")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("selected file does not match independent SHA-256")
    return path.resolve()


def point(coords):
    return (ct.c_double * len(coords))(*coords)


def owned_mono(path, digest):
    checked_file(path, digest, 24 * 1024**2)
    with wave.open(str(path), "rb") as f:
        if f.getparams()[:3] != (1, 2, SR) or not 64 <= f.getnframes() <= SR * 60:
            raise ValueError("supply 48 kHz mono signed PCM16 WAV, maximum 60 seconds")
        frames = f.getnframes()
        raw = f.readframes(frames)
    if len(raw) != 2 * frames:
        raise ValueError("incomplete source audio")
    return np.frombuffer(raw, dtype="<i2").astype("f4") / 32768


def teaching(seconds=1.4):
    t = np.arange(round(seconds * SR)) / SR
    env = (1 - np.exp(-t * 35)) * np.minimum(1, np.maximum(0, (seconds - t) * 11))
    bed = (
        0.055 * np.sin(2 * np.pi * 80 * t)
        + 0.05 * np.sin(2 * np.pi * 900 * t)
        + 0.05 * np.sin(2 * np.pi * 6000 * t)
    )
    low = 0.06 * np.sin(2 * np.pi * 37.5 * t) * (np.sin(np.pi * t / 0.32) ** 8)
    mid = 0.065 * np.sin(2 * np.pi * 112.5 * t) * (np.sin(np.pi * (t + 0.1) / 0.37) ** 8)
    high = 0.055 * np.sin(2 * np.pi * 237.5 * t) * (np.sin(np.pi * (t + 0.22) / 0.41) ** 8)
    return ((bed + low + mid + high) * env).astype("f4")


def wav_bytes(stereo):
    out = io.BytesIO()
    samples = np.clip(np.rint(stereo * 32768), -32768, 32767).astype("<i2")
    with wave.open(out, "wb") as f:
        f.setparams((2, 2, SR, len(samples), "NONE", "not compressed"))
        f.writeframes(samples.tobytes())
    return out.getvalue()


def wall(name):
    if name == "open" or name in ("above", "below"):
        return (), ()
    mat = MATS.get(name, 0)
    return ((0, -2, 0), (0, 2, 0), (0, 2, 8), (0, -2, 8)), ((0, 1, 2, 0, mat), (0, 2, 3, 0, mat))


def positions(name):
    if name == "reflection":
        return (-2, -1, 3), (-2, 1, 3)
    if name == "above":
        return (-3, 0, 6), (3, 0, 3)
    if name == "below":
        return (-3, 0, 0), (3, 0, 3)
    y = {"corner": 1.99, "clear": 2.5}.get(name, 0.0)
    return (-3, y, 3), (3, y, 3)


def pointers(fn, result, args):
    fn.restype = result
    fn.argtypes = args
    return fn


class Native:
    def __init__(self, path, expected):
        real = checked_file(Path(path), expected, 48 * 1024**2)
        lib = ct.CDLL(str(real))
        extended = ct.WinDLL(str(real)) if os.name == "nt" else lib
        j = ct.c_uint
        f = ct.c_double
        self.start = pointers(lib.kz_start, ct.c_int, [j, j])
        self.stop = pointers(lib.kz_stop, None, [])
        self.pcm = pointers(lib.kz_pcm, ct.c_int, [F, F, j, ct.c_int])
        self.libs = (lib, extended)
        self.mesh = pointers(extended.kz_p18_mesh, ct.c_int, [D, j, U, j])
        self.set_scene = pointers(extended.kz_p18_scene, ct.c_int, [D, D, f, j, f])
        self.strength = pointers(extended.kz_p18_intensity, ct.c_int, [f])
        self.read = pointers(extended.kz_p18_read, ct.c_int, [D, j])

    def geometry(self, verts, tris):
        pts = np.ascontiguousarray(verts, dtype="f8")
        faces = np.ascontiguousarray(tris, dtype="u4")
        if not self.mesh(pts.ctypes.data_as(D), len(verts), faces.ctypes.data_as(U), len(tris)):
            raise ValueError("native indexed scene rejected")

    def scene(self, src, ear, n=8, aperture=0.38, yaw=0):
        if not self.set_scene(point(src), point(ear), yaw, n, aperture):
            raise ValueError("native spatial configuration rejected")
        return self.facts()

    def facts(self):
        r = (ct.c_double * 22)()
        if not self.read(r, 22):
            raise ValueError("no native acoustic record")
        return {
            "distance": r[0],
            "detour": r[1],
            "blocked": int(r[2]),
            "rays": int(r[3]),
            "transmission": list(r[4:7]),
            "echo_path": r[7],
            "echo_gain": r[8],
            "haptic_frame": int(r[9]),
            "rms": list(r[10:13]),
            "envelope": list(r[13:16]),
            "motors": list(r[16:18]),
            "edge": list(r[18:21]),
            "triangle_tests": int(r[21]),
        }

    def render(self, source, case, intensity=0.75, geometry=None, where=None):
        if case not in CASES or not self.start(1, SR):
            raise ValueError("expected a known isolated mono source")
        try:
            self.geometry(*(geometry if geometry is not None else wall(case)))
            first = self.scene(*(where or positions(case)))
            if not self.strength(intensity):
                raise ValueError("intensity must be between 0 and 1")
            stereo, events = self.blocks(source)
            return stereo, {
                "case": case,
                "input_frames": len(source),
                "sr": SR,
                "geometry": first,
                "last": self.facts(),
                "haptics": events,
                "original_audio_verified": False,
            }
        finally:
            self.stop()

    def blocks(self, source):
        source = np.ascontiguousarray(source, dtype="f4")
        sink = np.empty((len(source), 2), dtype="f4")
        events = []
        last = 0
        for i in range(0, len(source), 480):
            stop = min(i + 480, len(source))
            x = source[i:stop]
            y = sink[i:stop]
            if not self.pcm(x.ctypes.data_as(F), y.ctypes.data_as(F), len(x), 1):
                raise ValueError("ordinary mixer refused source block")
            v = self.facts()
            if v["haptic_frame"] != last:
                events.append([stop / SR, *v["envelope"], *v["motors"]])
                last = v["haptic_frame"]
        return sink, events
