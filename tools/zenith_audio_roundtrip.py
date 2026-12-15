# 【模块职责】核对自编混音库通过客户端命令行接收真实 WAV 数据块时的正反路径。
# 【上游入口与下游输出】临时生成无版权脉冲、音调与事件，调用正式 Python 模块入口，独立读取输出与统计。
# 【线程模型与不变量】逐进程使用外部指定的可信库与可选本地只读 SoundInfo.xml，不接游戏、不访问网络。
# 【安全修改指南（供人类与轻量 AI 阅读）】须保留音频恒等检查、采样帧边界、声部超载、截断测试和输出保护。

import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def signal(path, channels):
    values = array("h")
    for frame in range(16384):
        left = round(2000 * math.sin(frame * 0.65))
        if frame == 0:
            left = 5000
        values.append(left)
        if channels == 2:
            values.append(0)
    if sys.byteorder != "little":
        values.byteswap()
    with wave.open(str(path), "wb") as target:
        target.setparams((channels, 2, 48000, 0, "NONE", "not compressed"))
        target.writeframes(values.tobytes())


def samples(path):
    with wave.open(str(path), "rb") as source:
        check(source.getnchannels() == 2 and source.getnframes() == 16384, "invalid output")
        data = array("h", source.readframes(16384))
    if sys.byteorder != "little":
        data.byteswap()
    return data


class Session:
    def __init__(self, args, directory):
        self.library = args.library.resolve(strict=True)
        self.sound = args.sound
        self.directory = directory
        self.index = 0
        self.records = {}
        self.mono = directory / "mono.wav"
        self.stereo = directory / "stereo.wav"
        signal(self.mono, 1)
        signal(self.stereo, 2)

    def execute(self, mode, path, schedule, code=0, sound=False):
        root = Path(__file__).resolve().parents[1]
        stem = self.directory / str(self.index)
        self.index += 1
        output = stem.with_suffix(".wav")
        events = stem.with_suffix(".json")
        events.write_text(json.dumps(schedule), encoding="utf-8")
        args = [sys.executable, "-B", "-m", "kritika_client_toolkit", "audio", mode,
                "--library", str(self.library), "--input", str(path), "--output", str(output),
                "--events", str(events)]
        if sound:
            args.extend(["--sound", str(self.sound.resolve(strict=True))])
        result = subprocess.run(args, cwd=root, capture_output=True, timeout=30)
        check(result.returncode == code, (self.index, result.stderr))
        if code:
            check(not output.exists(), "negative published output")
            return None
        stats = json.loads(result.stdout)
        raw = output.read_bytes()
        again = subprocess.run(args, cwd=root, capture_output=True, timeout=30)
        check(again.returncode == 2 and output.read_bytes() == raw, "overwrote existing output")
        self.records[self.index] = dict(stats, sha256=hashlib.sha256(raw).hexdigest())
        return samples(output), stats


def exercise(case):
    raw, _ = case.execute("pass", case.stereo, [])
    check(samples(case.stereo) == raw, "pass-through did not preserve PCM")
    lead = dict(op="scene", direction=[0, 1, 0], frame=0, meters=1, speed=0)
    ears, _ = case.execute("source", case.mono, [lead])
    check(any(ears[0:320:2]) and not any(ears[1:320:2]), "left ITD reversed")
    trigger = dict(op="strike", frame=1023, surface="ice", impulse=8, breaking=True, combo=3)
    mixed, _ = case.execute("impact", case.stereo, [trigger])
    check(not any(mixed[1:2300:2]) and any(mixed[2301::2]), "early or silent impact")
    music, _ = case.execute("music", case.stereo, [dict(op="accent", frame=200)])
    check(music[:400] == raw[:400] and music[2000:] != raw[2000:], "music sweep missing")
    case.execute("source", case.stereo, [], 2)
    case.execute("impact", case.stereo, [trigger] * 9, 2)
    case.execute("source", case.mono, [dict(lead, frame=200), lead], 2)
    case.execute("pass", case.stereo, [trigger], 2)
    case.execute("impact", case.stereo, [dict(trigger, frame=16384)], 2)
    broken = case.directory / "short.wav"
    broken.write_bytes(case.stereo.read_bytes()[:-2])
    case.execute("pass", broken, [], 2)

    if case.sound:
        event = dict(op="route", frame=0, slot="walk:water", length_ms=300,
                     impulse=1, combo=0, breaking=False)
        controls = [event, dict(event, frame=5279), dict(event, frame=5280)]
        played, stats = case.execute("impact", case.stereo, controls, sound=True)
        check(stats["routed"] == 2 and stats["throttled"] == 1 and any(played[1::2]), "P9 material routing")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--sound", type=Path)
    with TemporaryDirectory() as temp:
        case = Session(parser.parse_args(), Path(temp))
        exercise(case)
        print(json.dumps(dict(cases=case.index, renders=case.records)))


if __name__ == "__main__":
    main()
