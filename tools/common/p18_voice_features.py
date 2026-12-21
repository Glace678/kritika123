"""【模块职责】在经核实的普通 WAV/Ogg 中提取 10ms 格上的能量、MFCC、周期性及 LPC 共振峰。
【上下游】只接本地已有的有权录音字节；输出粗口型和置信度，不做说话人识别或语音合成。
【不变量】原文件不重写；最多 120 秒/条、单线程解码；声学缺乏依据时允许低置信或静止。
【修改指南】观察用的元音中心不是多语种训练模型；困难辅音可由有时间戳的合法音素覆盖。
"""

import subprocess
import numpy as np
from scipy import fft, linalg

RATE = 16000
from .p18_viseme_codec import HOP, SHAPES

WIDTH = 400
VOWEL = np.array([[780, 1550], [510, 1850], [300, 2300], [500, 960], [330, 810]], dtype=float)


def decode(raw):
    kind = None
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        kind = "wav"
    if raw[:4] == b"OggS":
        kind = "ogg"
    if kind is None or len(raw) > 24 * 1024**2:
        raise ValueError("use a bounded ordinary WAV or Ogg file")
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-protocol_whitelist",
        "pipe",
        "-f",
        kind,
        "-i",
        "pipe:0",
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-t",
        "120.02",
        "-f",
        "f32le",
        "pipe:1",
    ]
    done = subprocess.run(cmd, input=raw, capture_output=True, timeout=18)
    if done.returncode:
        raise ValueError("ordinary audio decoder did not accept input")
    x = np.frombuffer(done.stdout, dtype="<f4")
    if not RATE // 40 <= len(x) <= RATE * 120 or not np.isfinite(x).all():
        raise ValueError("clip length/PCM not supported")
    return x.astype(float)


def melbank():
    mel = lambda x: 2595 * np.log10(1 + x / 700)
    hz = 700 * (10 ** (np.linspace(mel(70), mel(7600), 28) / 2595) - 1)
    centers = np.arange(257) * RATE / 512
    left = (centers[None, :] - hz[:-2, None]) / (hz[1:-1, None] - hz[:-2, None])
    right = (hz[2:, None] - centers[None, :]) / (hz[2:, None] - hz[1:-1, None])
    return np.maximum(0, np.minimum(left, right))


def windows(x):
    frames = (len(x) + HOP - 1) // HOP
    padded = np.pad(x, (WIDTH // 2, WIDTH // 2))
    return np.lib.stride_tricks.sliding_window_view(padded, WIDTH)[::HOP][:frames]


def spectral(x):
    raw = windows(x)
    win = np.hamming(WIDTH)
    amp = np.sqrt(np.mean(raw**2, axis=1))
    db = 20 * np.log10(np.maximum(amp, 1e-9))
    emp = np.empty_like(x)
    emp[0] = x[0]
    emp[1:] = x[1:] - 0.97 * x[:-1]
    ap = windows(emp) * win
    spec = np.abs(fft.rfft(ap, n=512, workers=1, axis=1)) ** 2 + 1e-15
    c = fft.dct(np.log(spec @ melbank().T + 1e-12), type=2, norm="ortho", axis=1, workers=1)[:, :13]
    ac = fft.irfft(abs(fft.rfft(ap, n=1024, axis=1, workers=1)) ** 2, n=1024, axis=1, workers=1)[:, :15]
    centered = (raw - raw.mean(axis=1, keepdims=True)) * win
    periodic = fft.irfft(abs(fft.rfft(centered, n=1024, axis=1, workers=1)) ** 2, n=1024, axis=1, workers=1)
    strength = np.max(periodic[:, 36:230], axis=1) / np.maximum(periodic[:, 0], 1e-12)
    centroid = (spec @ (np.arange(257) * RATE / 512)) / spec.sum(axis=1)
    return db, c, ac, strength, centroid


def formants(line):
    corr = line[:13].copy()
    corr[0] *= 1.00002
    if corr[0] < 1e-10:
        return None
    try:
        a = linalg.solve_toeplitz(corr[:-1], -corr[1:], check_finite=False)
    except linalg.LinAlgError:
        return None
    roots = np.roots(np.r_[1.0, a])
    roots = roots[(np.imag(roots) > 0) & (np.abs(roots) > 0.65) & (np.abs(roots) < 1)]
    hz = np.angle(roots) * RATE / (2 * np.pi)
    bw = -RATE / np.pi * np.log(np.abs(roots))
    ok = np.sort(hz[(hz > 170) & (hz < 4200) & (bw < 650)])
    if len(ok) < 2 or ok[0] > 1220 or ok[1] > 3400 or ok[1] - ok[0] < 145:
        return None
    return ok[:2]


def classify(db, corr, pitch, centroid, tilt, threshold):
    if db < threshold:
        return 0, 13, None
    if pitch < 0.24:
        if centroid > 4700:
            return 5, 6, None
        if centroid > 2650 and tilt < 12:
            return 6, 5, None
        return 2, 4, None
    poles = formants(corr)
    if poles is None:
        return 4, 3, None
    diff = (np.log(poles[None, :] / VOWEL) / [0.29, 0.25]) ** 2
    score = diff.sum(axis=1)
    order = np.argsort(score)
    best = order[0]
    confidence = int(np.clip(6 + 2.0 * (score[order[1]] - score[best]) - score[best], 3, 13))
    return int(best + 7), confidence, poles


def acoustic(x):
    db, mfcc, ac, pitch, center = spectral(x)
    threshold = max(-58, float(db.max()) - 34)
    frames = []
    conf = []
    form = []
    for n in range(len(db)):
        kind, c, poles = classify(db[n], ac[n], pitch[n], center[n], mfcc[n, 1], threshold)
        frames.append(kind)
        conf.append(c)
        if poles is not None:
            form.append(poles)
    # MFCC transition cost: merge an isolated uncertain frame only across spectrally stable neighbors.
    flux = np.linalg.norm(np.diff(mfcc[:, 1:9], axis=0, prepend=mfcc[:1, 1:9]), axis=1)
    labels = frames.copy()
    for n in range(1, len(frames) - 1):
        if frames[n - 1] == frames[n + 1] and conf[n] < 11 and max(flux[n], flux[n + 1]) < 15:
            labels[n] = frames[n - 1]
    counts = np.bincount(labels, minlength=len(SHAPES))
    metrics = {
        "frames": len(frames),
        "cepstral_coefficients": 13,
        "lpc_order": 12,
        "hop_ms": 10,
        "formant_frames": len(form),
        "median_f1_f2_hz": np.median(form, axis=0).round(2).tolist() if form else [],
        "median_mfcc_delta": round(float(np.median(flux)), 3),
        "acoustic_shape_frames": dict(zip(SHAPES, counts.tolist())),
        "uncertain_frames": sum(c < 7 for c in conf),
    }
    return np.asarray(labels, dtype="u1"), np.asarray(conf, dtype="u1"), metrics
