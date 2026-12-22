# 【职责】通过正式自有混音 DLL 生成并独立回读三阶 16 通道 48 kHz WAV。
# 【输入输出】明确选择的本地 DLL、全新目录 → WAV、逐阶能量误差与声道摘要。
# 【不变量】不用原游戏、声音设备或外部进程；16 个系数不是复制双声道。
# 【验收】验证拒绝错误宽度、正交能量与运动方向，另检查历史双耳路径。
import argparse
import array
import ctypes as ct
from hashlib import sha256
import json
import math
from pathlib import Path
import wave

RATE = 48000
FLOAT = ct.c_float
FP = ct.POINTER(FLOAT)


def bind(lib, name, result, *types):
    f = getattr(lib, name)
    f.restype, f.argtypes = result, list(types)
    return f


class Mixer:
    def __init__(self, path):
        self.lib = ct.CDLL(str(path.resolve(strict=True)))
        self.start = bind(self.lib, "kz_start", ct.c_int, ct.c_uint, ct.c_uint)
        self.stop = bind(self.lib, "kz_stop", None)
        self.scene = bind(self.lib, "kz_scene", ct.c_int, *([ct.c_double] * 5))
        self.pcm = bind(self.lib, "kz_pcm", ct.c_int, FP, FP, ct.c_uint, ct.c_int)


def signal(t):
    return sum(0.09 * math.sin(2 * math.pi * hz * t / RATE) for hz in (180, 1800, 7000))


def direction(i):
    a = i * 0.53 + 0.22
    h = 0.4 * math.sin(i * 0.3 + 0.6)
    return (math.cos(a) * math.cos(h), math.sin(a) * math.cos(h), math.sin(h))


def block(bus, frame, count, position):
    x, y, z = position
    if not bus.scene(x, y, z, 2.0, 0.0):
        raise ValueError("native direction refused")
    samples = (FLOAT * count)(*[signal(frame + n) for n in range(count)])
    out = (FLOAT * (count * 16 + 1))()
    out[-1] = 123.0
    if not bus.pcm(samples, out, count, -16) or out[-1] != 123.0:
        raise ValueError("16-channel contract failed")
    worst = 0.0
    for j in range(0, count, 11):
        v = out[j * 16 : (j + 1) * 16]
        if abs(v[0]) < 1e-6:
            continue
        for start, end in ((1, 4), (4, 9), (9, 16)):
            worst = max(worst, abs(sum((a / v[0]) ** 2 for a in v[start:end]) - 1))
        worst = max(worst, *(abs(a / v[0] - b) for a, b in zip(v[1:4], (y, z, x))))
    return array.array("h", (round(max(-1, min(1, a)) * 32767) for a in out[:-1])), worst


def write_wav(bus, path):
    if not bus.start(16, RATE):
        raise ValueError("renderer rejected third-order output")
    try:
        scratch = (FLOAT * 32)()
        if bus.pcm(scratch, scratch, 1, -16) or bus.pcm(scratch, (FLOAT * 16)(), 1, 1):
            raise ValueError("ambiguous/in-place buffer was accepted")
        error = 0.0
        with wave.open(str(path), "wb") as w:
            w.setparams((16, 2, RATE, 0, "NONE", "not compressed"))
            for i, start in enumerate(range(0, RATE, 480)):
                data, worst = block(bus, start, 480, direction(i))
                error = max(error, worst)
                w.writeframes(data.tobytes())
        return error
    finally:
        bus.stop()


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        shape = (w.getnchannels(), w.getframerate(), w.getnframes(), w.getsampwidth())
        if shape != (16, RATE, RATE, 2):
            raise ValueError(f"wrong WAV shape {shape}")
        raw = w.readframes(RATE)
    buf = array.array("h")
    buf.frombytes(raw)
    lanes = [buf[n::16] for n in range(16)]
    hashes = [sha256(l.tobytes()).hexdigest() for l in lanes]
    if len(set(hashes)) != 16 or any(max(map(abs, l)) < 200 for l in lanes):
        raise ValueError("duplicate or silent channels")
    return {
        "channel_sha256": hashes,
        "wav_sha256": sha256(path.read_bytes()).hexdigest(),
        "format": list(shape),
    }


def witness(dll, directory):
    out = directory.resolve()
    out.mkdir(parents=True, exist_ok=False)
    bus = Mixer(dll)
    if bus.start(16, 44100):
        raise ValueError("accepted unsupported sample rate")
    if not bus.start(0, RATE):
        raise ValueError("legacy start failed")
    try:
        old = (FLOAT * 4)(0.1, 0.3, -0.2, -0.5)
        result = (FLOAT * 4)()
        if not bus.pcm(old, result, 2, 2) or list(result) != list(old):
            raise ValueError("stereo pass-through changed")
    finally:
        bus.stop()
    path = out / "directional-acn-sn3d-48k-16ch.wav"
    error = write_wav(bus, path)
    if error > 2e-5:
        raise ValueError(f"channel basis error {error}")
    evidence = {
        **read_wav(path),
        "max_basis_energy_or_direction_error": error,
        "scope": "software ACN/SN3D sound field; no 16-speaker hardware playback",
    }
    (out / "hoa16.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return evidence


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dll", type=Path)
    p.add_argument("new_directory", type=Path)
    a = p.parse_args()
    print(json.dumps(witness(a.dll, a.new_directory)))
