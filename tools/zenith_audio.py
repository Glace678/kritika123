# 【模块职责】播放本地授权的 48 kHz PCM16 文件和逐样本事件，生成新立体声 WAV。
# 【上游入口与下游输出】工具箱 audio 子命令驱动 zenith_audio_native，输出 JSON 路由及拒绝统计。
# 【线程模型与不变量】逐块串行；输入按时间排列。完成后只允许新增输出文件，失败则清理本次私有暂存。
# 【安全修改指南（供人类与轻量 AI 阅读）】用完整 WAV 和故意截断的反例验证长度、事件和同名保护。操作系统必须支持同目录硬链接。

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import wave
from xml.etree.ElementTree import ParseError

from zenith_audio_native import bind, encode, ensure, Events, MODES, RATE, whole


def unique(pairs):
    data = dict(pairs)
    ensure(len(data) == len(pairs), "repeated JSON key")
    return data


def schedule(path, length):
    if path is None:
        return []
    ensure(path.stat().st_size <= 4 * 1024 * 1024, "score exceeds 4 MiB")
    records = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    ensure(type(records) is list, "expected an ordered event list")
    previous = 0
    for event in records:
        ensure(type(event) is dict, "bad event")
        index = whole(event["frame"])
        ensure(previous <= index < length, "event frame order or length")
        previous = index
    return records


def feed(source, sink, timeline, events):
    cursor = 0
    index = 0
    frames = source.getnframes()
    channels = source.getnchannels()
    sink.setparams((2, 2, RATE, frames, "NONE", "not compressed"))
    while cursor < frames:
        while index < len(timeline) and timeline[index]["frame"] == cursor:
            events.apply(timeline[index])
            index += 1
        stop = frames
        if index < len(timeline):
            stop = timeline[index]["frame"]
        amount = min(stop - cursor, 1024)
        data = source.readframes(amount)
        sink.writeframesraw(encode(events.native, data, amount, channels))
        cursor += amount
    ensure(index == len(timeline), "unconsumed controls")


@contextmanager
def new_wave(path):
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        pending = Path(folder) / "render.wav"
        with wave.open(str(pending), "wb") as sink:
            yield sink
        os.link(pending, path)


def render(args, source, native, score=None):
    frames = source.getnframes()
    channels = source.getnchannels()
    required = {"pass": 2, "music": 2, "source": 1, "impact": 2}
    ensure(channels == required[args.mode], "wrong channel count for mode")
    ensure(source.getframerate() == RATE and source.getsampwidth() == 2, "requires 48000 Hz PCM16")
    ensure(0 < frames <= (4294967295 - 36) // 4, "WAV frame count unsupported")
    ensure(args.sound is None or args.mode == "impact", "--sound requires impact mode")
    timeline = schedule(args.events, frames) if score is None else score
    events = Events(native, args.sound, args.tier)
    playback = None
    if getattr(args, "device", None) is not None:
        from zenith_audio_alsa import Playback
        playback = Playback(args.device)
    stream = playback.stream() if playback is not None else new_wave(args.output)
    with stream as sink:
        feed(source, sink, timeline, events)
        ensure(native.kz_read(3) == 0, "invalid PCM")
        ensure(native.kz_read(2) == 0, "native impact slots exhausted")
    report = dict(mode=args.mode, frames=frames, sample_rate=RATE, controls=len(timeline),
                routed=events.accepted, throttled=events.skipped, bpm=native.kz_read(0),
                voices_still_active=int(native.kz_read(4)))
    if playback is not None:
        report.update(device=playback.device, device_frames=playback.frames, device_drained=True)
    return report


def run(args):
    try:
        if args.output is not None:
            ensure(not os.path.lexists(args.output), "output already exists")
        native = bind(args.library)
        ensure(native.kz_start(MODES.index(args.mode), RATE), "mixer unavailable")
        try:
            with wave.open(str(args.input), "rb") as source:
                print(json.dumps(render(args, source, native), allow_nan=False))
        finally:
            native.kz_stop()
        return 0
    except (ArithmeticError, OSError, EOFError, ValueError, TypeError, AttributeError,
            StopIteration, KeyError, ParseError, wave.Error) as error:
        print("audio:", error, file=sys.stderr)
        return 2


def register(subparsers):
    cli = subparsers.add_parser("audio", help="render a local 48 kHz PCM16 WAV and ordered JSON controls")
    cli.add_argument("mode", choices=MODES)
    for name in ("library", "input"):
        cli.add_argument("--" + name, type=Path, required=True)
    destination = cli.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, help="new stereo WAV")
    destination.add_argument("--device", choices=("default", "null"), help="explicit Linux ALSA playback")
    cli.add_argument("--events", type=Path, help="UTF-8 JSON event list, frame indices start at zero")
    cli.add_argument("--sound", type=Path, help="P9 SoundInfo.xml, only needed for route events")
    cli.add_argument("--tier", choices=("intel-eco", "gpu-max"), default="intel-eco")
    cli.set_defaults(handler=run)
