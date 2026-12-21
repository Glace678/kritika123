"""【模块职责】对同源开阔/石墙/拐角真实音频测传输、校验几何反射与真实输出上的 64 点触觉。
【上下游】本地生产共享库和小实验场；独立用 SciPy/NumPy 重新计算频谱、逐帧量和 WAV 描述。
【不变量】测试只有自制音色与无身份场景，不读取受保护声库；分开记录波形、参照和物理设备。
【修改指南】参考算法不得调用生产计算函数；响度比例指 PCM，不代替真实听众或马达台架。
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import wave
import io
import numpy as np
from scipy.signal import butter, sosfilt
from scipy.signal.windows import hann
from common.p18_acoustic_lab import Native, SR, teaching, wav_bytes

FREQ = (80, 900, 6000)


def tone(hz, t=0.8, amplitude=0.15):
    return (amplitude * np.sin(2 * np.pi * hz * np.arange(round(t * SR)) / SR)).astype("f4")


def amplitude(y, freq):
    w = hann(len(y), sym=False)
    v = np.exp(-2j * np.pi * freq * np.arange(len(y)) / SR) * w
    return float(np.sqrt(np.mean(np.abs(v @ y) ** 2)) * 2 / w.sum())


def room_proof(native, out):
    mono = sum(tone(f, 1, 0.055) for f in FREQ)
    results = {}
    outputs = {}
    for k in ("open", "stone", "wood", "metal", "water", "corner", "clear"):
        output, row = native.render(mono, k)
        outputs[k] = output
        sector = output[-SR // 4 :]
        results[k] = {"transfer": [amplitude(sector, f) for f in FREQ], "path": row["geometry"]}
    op = np.array(results["open"]["transfer"])
    for case in results.values():
        case["dB_vs_open"] = (20 * np.log10(np.maximum(case["transfer"], 1e-14) / op)).tolist()
    r = results["stone"]
    detour = 2 * math.sqrt(3**2 + 2**2)
    assert r["path"]["blocked"] == 8 and r["path"]["rays"] == 8 and abs(r["path"]["detour"] - detour) < 1e-5
    assert r["dB_vs_open"][2] < -12 and r["dB_vs_open"][2] < r["dB_vs_open"][0]
    assert 0 < results["corner"]["path"]["blocked"] < 8 and results["clear"]["path"]["blocked"] == 0
    assert r["dB_vs_open"][2] < results["corner"]["dB_vs_open"][2] < results["clear"]["dB_vs_open"][2]
    return results


def spectrum(stereo):
    filtered = sosfilt(butter(8, 325, fs=48000, output="sos"), stereo, axis=0)[59::60]
    reduced = sosfilt(butter(2, 8, btype="highpass", fs=800, output="sos"), filtered, axis=0)
    end = (len(reduced) // 32) * 32
    samples = reduced[end - 64 : end]
    win = hann(64, sym=False)
    mean = np.average(samples, weights=win, axis=0)
    spec = np.fft.rfft((samples - mean) * win[:, None], axis=0)
    powers = np.sum(np.abs(spec) ** 2, axis=1) / (64 * sum(win**2))
    return [float(np.sqrt(sum(powers[a:b]))) for a, b in ((1, 5), (5, 13), (13, 25))]


def haptic_proof(native):
    rows = {}
    for index, f in enumerate((37.5, 112.5, 237.5, 1025)):
        y, r = native.render(tone(f), "open", 1.0)
        measured = np.array(r["last"]["rms"])
        direct = spectrum(y)
        error = float(np.max(np.abs(measured - direct)))
        assert error < 2e-7, (f, error)
        if index < 3:
            assert int(np.argmax(measured)) == index
        rows[str(f)] = {
            "measured": list(measured),
            "ref": direct,
            "max_error": error,
            "strong_weak": r["last"]["motors"],
        }
    alias = float(max(rows["1025"]["measured"]) / max(rows["237.5"]["measured"]))
    assert alias < 0.01
    return {"cases": rows, "1025Hz_alias_db": 20 * math.log10(max(alias, 1e-12))}


def echo_proof(native):
    src = np.zeros(round(0.65 * SR), dtype="f4")
    src[int(0.4 * SR)] = 0.6
    where = ((-2, -1, 3), (-2, 1, 3))
    dry, _ = native.render(src, "open", where=where)
    wet, r = native.render(src, "reflection")
    theoretical = math.sqrt(20)
    assert abs(r["geometry"]["echo_path"] - theoretical) < 1e-7
    diff = wet - dry
    pick = lambda a: int(np.flatnonzero(np.max(np.abs(a), axis=1) > 1e-5)[0])
    measured = pick(diff) - pick(dry)
    expected = (theoretical - 2) * SR / 343.2
    assert abs(measured - expected) < 12, (measured, expected)
    return {
        "image_path_m": r["geometry"]["echo_path"],
        "direct_m": 2,
        "analytic_extra_samples": expected,
        "observed_extra_samples": measured,
        "difference_peak": float(np.max(np.abs(diff))),
    }


def send_media(native, out):
    pcm = teaching(0.70)
    traces = []
    frames = []
    for k in ("open", "stone", "corner", "clear", "reflection"):
        y, r = native.render(pcm, k)
        frames.append(y)
        traces.append({"case": k, "haptic_frames": len(r["haptics"])})
    b = wav_bytes(np.concatenate(frames))
    f = out / "lab-listening.wav"
    f.write_bytes(b)
    probe = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,channels,sample_rate,duration_ts",
            "-of",
            "json",
            str(f),
        ],
        text=True,
    )
    stream = json.loads(probe)["streams"][0]
    assert int(stream["duration_ts"]) == 168000
    return {
        "wav_sha256": hashlib.sha256(b).hexdigest(),
        "bytes": len(b),
        "source": "self_authored_tones",
        "streams": stream,
        "scenes": traces,
        "headphones_or_hardware_observed": False,
    }


def main(a):
    native = Native(a.library, a.sha256)
    r = {
        "room": room_proof(native, a.out),
        "spectral": haptic_proof(native),
        "echo": echo_proof(native),
        "media": send_media(native, a.out),
    }
    (a.out / "native-proof.json").write_text(json.dumps(r, indent=2) + "\n")
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--library", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(main(a)))
