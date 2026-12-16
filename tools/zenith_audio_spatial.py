# 【模块职责】在合成声学转台上核验耳间时差、强度差、移动音高和长流边界。
# 【上游入口与下游输出】实际 C ABI 输入单声道 PCM，输出原始曲线和量化误差。只加载自己编译的库。
# 【线程模型与不变量】进程内独占初始化和停流，标定器与待测代码不共享滤波器实现。
# 【安全修改指南（供人类与轻量 AI 阅读）】逆向估角只适用已知源，不是人耳实测或商业 DSP 实测。

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from zenith_audio_native import bind, ensure, PCM, RATE


FRAMES = 1024
C = 343.0
RADIUS = 0.0875
BANDS = ((4000, 8000), (8000, 12000), (12000, 16000), (16000, 20000), (4000, 20000))


def render(lib, source, pose, meters=1.0, speed=0.0, block=65536):
    source = np.ascontiguousarray(source, dtype=np.float32)
    output = np.full((len(source), 2), np.nan, dtype=np.float32)
    ensure(lib.kz_start(1, RATE), "source init")
    try:
        ensure(lib.kz_scene(*pose, meters, speed), "scene init")
        for start in range(0, len(source), block):
            current = source[start:start + block]
            chunk = output[start:start + len(current)]
            valid = lib.kz_pcm(current.ctypes.data_as(PCM), chunk.ctypes.data_as(PCM), len(current), 1)
            ensure(valid, "mono callback refused")
        ensure(lib.kz_read(3) == 0 and np.isfinite(output).all(), "invalid output")
    finally:
        lib.kz_stop()
    return output.astype(np.float64)


def pulses(lib, degrees):
    signal = np.zeros(FRAMES)
    signal[0] = 0.125
    radians = np.deg2rad(degrees)
    return np.stack([render(lib, signal, (x, y, 0)) for x, y in zip(np.cos(radians), np.sin(radians))])


def lags(frames):
    # 使用不带时延先验的全长互相关。正值表示声音在左。
    peaks = []
    for frame in frames:
        product = np.correlate(frame[:, 1], frame[:, 0], mode="full")
        peaks.append(int(np.argmax(product)) - FRAMES + 1)
    return np.array(peaks)


def reference(degrees, bins, ear, pinna=True):
    # 独立频域闭式模平方，不调用球谐投影、FIR 或插值。两次基准分别有无耳廓。
    angle = np.deg2rad(degrees)
    front = np.cos(angle)
    side = ear * np.sin(angle)
    shadow = RADIUS / (4 * (RADIUS + C / (2 * np.pi * 3000)))
    factors = [shadow * (1 - side)]
    if pinna:
        factors.append(0.10 * (1 - 0.30 * front + 0.07 * side))
        factors.append(0.065 * (1 - 0.50 * front - 0.25 * side))
    scale = 4 * np.sin(np.pi * bins / FRAMES) ** 2
    keep = np.exp(-0.004)
    power = keep ** 2 / (keep ** 2 + scale * (1 - keep))
    for coefficient in factors:
        power = power * (1 - (coefficient * (1 - coefficient))[:, None] * scale)
    return power


def inverse(power):
    # 只输入实测频谱。标定模板间隔 0.25°，1.5–16 kHz，去除整体增益。
    bank = np.arange(0.0, 360.0, 0.25)
    bins = np.arange(32, 16000 * FRAMES // RATE, 16)
    model = np.hstack([np.log(reference(bank, bins, ear)) for ear in (1, -1)])
    inputs = np.hstack([np.log(power[:, bins, i] / power[:, :1, i]) for i in (0, 1)])
    costs = np.sum(model ** 2, axis=1) - 2 * inputs @ model.T
    return bank[np.argmin(costs, axis=1)]


def level(left, right):
    return 10.0 * np.log10(left.sum(axis=1) / right.sum(axis=1))


def correlation(x, y):
    value = float(np.corrcoef(x, y)[0, 1])
    ensure(np.isfinite(value), "constant or invalid channel")
    return value


def band_table(data, degrees, power):
    result = {}
    frequency = np.fft.rfftfreq(FRAMES, 1 / RATE)
    for low, high in BANDS:
        name = f"hz_{low}_{high}"
        bins = np.flatnonzero((frequency >= low) & (frequency <= high))
        actual = level(power[:, bins, 0], power[:, bins, 1])
        summary = {}
        data[name] = actual
        for key, pinna in (("shadow", False), ("with_pinna", True)):
            left = reference(degrees, bins, 1, pinna)
            right = reference(degrees, bins, -1, pinna)
            analytic = level(left, right)
            data[name + "_" + key] = analytic
            summary[key] = dict(correlation=correlation(actual, analytic),
                                max_db_error=float(np.max(np.abs(actual - analytic))))
        result[name] = summary
    return result


def orbit(lib, data):
    # 保留整度含端点，并用偏离模板的 721 个角度检验量化误差。
    degrees = np.r_[np.arange(361), 0.137 + 360 * np.arange(721) / 721]
    samples = pulses(lib, degrees)
    ensure(np.allclose(samples[0], samples[360], rtol=0, atol=1e-12), "0/360 seam")
    power = np.abs(np.fft.rfft(samples, axis=1)) ** 2
    measured = lags(samples)
    lateral = np.sin(np.deg2rad(degrees))
    expected = RADIUS * RATE / C * (np.arcsin(lateral) + lateral)
    angles = inverse(power)
    error = np.abs((angles - degrees + 180) % 360 - 180)
    ensure(np.isfinite(error).all(), "azimuth inference")
    data.update(degrees=degrees, observed_lag=measured, woodworth=expected, inferred_degrees=angles)
    return {
        "positions": len(samples),
        "cross_correlation_lag_r": correlation(measured, expected),
        "max_lag_error_samples": float(np.max(np.abs(measured - expected))),
        "max_off_grid_error_deg": float(error[361:].max()),
        "max_all_error_deg": float(error.max()),
        "ild_db": band_table(data, degrees, power),
    }


def crossing_hz(signal):
    first = np.flatnonzero((signal[1:] >= 0) & (signal[:-1] < 0))
    ensure(first.size > 75, "too few tone crossings")
    crosses = first - signal[first] / (signal[first + 1] - signal[first])
    return float(RATE * (crosses.size - 1) / (crosses[-1] - crosses[0]))


def tones(lib):
    pitch = 1500
    wave = 0.2 * np.sin(2 * np.pi * pitch * np.arange(9248) / RATE)
    results = []
    for speed in range(-90, 91, 15):
        output = render(lib, wave, (1, 0, 0), 20.0, speed)
        measured = crossing_hz(output[3500:, 0])
        ideal = pitch * C / (C + speed)
        results.append(dict(speed=speed, measured=measured, theory=ideal, error_hz=abs(measured - ideal)))
    return results


def edges(lib):
    train = np.zeros(110000, np.float32)
    train[::8000] = 0.1
    proof = []
    for distance, speed in ((0.25, 90), (90, -90), (12, 0), (0.25, 0), (90, 0)):
        stereo = render(lib, train, (0, 0, 1), distance, speed)
        split = render(lib, train, (0, 0, 1), distance, speed, block=317)
        ensure(np.array_equal(stereo, split), "block boundary discontinuity")
        ensure(np.array_equal(stereo[:, 0], stereo[:, 1]), "polar symmetry")
        arrival = int(np.argmax(np.abs(stereo[:round(distance * RATE / C) + 100, 0])))
        onset_error = abs(arrival - distance * RATE / C)
        if not speed:
            period = stereo[16000:24000]
            ensure(np.any(period), "silenced impulse train")
            for t in range(24000, 104000, 8000):
                ensure(np.array_equal(period, stereo[t:t + 8000]), "static ring mismatch")
        proof.append(dict(meters=distance, speed=speed, first_peak=arrival, error_samples=onset_error,
                          sha256=hashlib.sha256(stereo.astype("<f4").tobytes()).hexdigest()))
    return proof


def execute(path, directory):
    lib = bind(path)
    raw = {}
    measured = orbit(lib, raw)
    motion = tones(lib)
    boundaries = edges(lib)
    metrics = []
    for band in measured["ild_db"].values():
        metrics.extend(band.values())
    checks = {
        "itd": measured["cross_correlation_lag_r"] >= 0.998,
        "all_ild_bands": min(unit["correlation"] for unit in metrics) >= 0.998,
        "calibrated_degrees_only": measured["max_all_error_deg"] < 3.5,
        "motion": max(item["error_hz"] for item in motion) < 0.5,
        "first_peak": max(item["error_samples"] for item in boundaries) <= 1.0,
    }
    report = dict(process=os.getpid(), library_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  offline_only=True, listener_experiment=False, commercial_host=False,
                  curve=measured, motion=motion, boundary=boundaries, checks=checks)
    directory.mkdir(parents=True, exist_ok=False)
    np.savez(directory / "curves.npz", **raw)
    packed = json.dumps(report, indent=2, allow_nan=False)
    (directory / "receipt.json").write_text(packed + "\n", encoding="utf-8")
    print(json.dumps(checks))
    return int(not all(checks.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    raise SystemExit(execute(options.library, options.output))
