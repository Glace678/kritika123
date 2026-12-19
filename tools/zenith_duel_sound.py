"""【模块职责】把本人本机练习录制的原生已确认命中变成可选的双耳音轨。
【上游入口与下游输出】duel-sound 用固定哈希回放 DLR1，交给同一原生 audio WAV 或显式 ALSA。
【线程模型与不变量】单进程顺序复演；不修改战斗、输入、角色、设备默认或网络。
【安全修改指南】同时交叉检查 Score 事件、HP 和总计；不要读手填成绩或绑定原版音频。
"""

from argparse import ArgumentParser
from io import BytesIO
import json
from math import hypot
import os
from pathlib import Path
import sys
import wave

from zenith_audio import render
from zenith_audio_native import RATE, bind as bind_mixer, ensure
from zenith_duel_axes import world_xyz
from zenith_duel_caption_view import pinned, score_changes, snapshots
from zenith_physics import bind as bind_physics
from zenith_physics_duel import SIZE, decode
from zenith_physics_replay import HEADER, LIMIT


SAMPLES_PER_TICK = RATE // 60
LIBRARY_LIMIT = 8 * 1024 * 1024


def scene_event(actor, sample):
    # 作者固定观察位 (0,1.6,-3)；世界轴不代表原游戏米制或真实听者姿态。
    x, y, z = world_xyz(actor["position"])
    direction = [x, z + 3.0, y - 1.6]
    distance = hypot(*direction)
    ensure(.25 <= distance <= 90, "fixed arena listening distance out of mixer range")
    return dict(frame=sample, op="scene", direction=direction, meters=distance, speed=0.0)


def project(raw, native):
    info, states, replay_sha = snapshots(native, raw)
    _, _, last, count, base, history, warmup, _ = HEADER.unpack_from(raw)
    ensure(info["first"] == 1 and last == count and base == 0 and history == 1 and warmup == 0,
           "only full opening clips with a verified original pre-frame are supported")
    previous = decode(raw[HEADER.size:HEADER.size + SIZE])
    events, hits = [], []
    for state, sha in states:
        changes = score_changes(previous, state)
        ensure(len(changes) <= 1, "shared spatial mixer cannot place simultaneous distinct hit sources")
        for target, damage in changes:
            sample = (state["tick"] - 1) * SAMPLES_PER_TICK
            actor = state["actors"][target]
            event = scene_event(actor, sample)
            events.append(event)
            events.append(dict(frame=sample, op="strike", surface="body",
                               impulse=damage / 300.0, combo=actor["fields"]["combo"], breaking=False))
            hits.append(dict(tick=state["tick"], sample=sample, targetSeat=target, hpLoss=damage,
                             position=world_xyz(actor["position"]), direction=event["direction"],
                             snapshotSha256=sha))
        previous = state
    return info, replay_sha, events, hits


def silent_wave(frames):
    stream = BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((2, 2, RATE, frames, "NONE", "not compressed"))
        output.writeframes(bytes(frames * 4))
    stream.seek(0)
    return wave.open(stream, "rb")


def run(args):
    try:
        raw = pinned(args.clip, LIMIT, args.clip_sha256)
        pinned(args.physics, LIBRARY_LIMIT, args.physics_sha256)
        pinned(args.mixer, LIBRARY_LIMIT, args.mixer_sha256)
        if args.output is not None:
            ensure(not os.path.lexists(args.output), "output already exists")
        physics = bind_physics(args.physics)
        info, replay_sha, controls, hits = project(raw, physics.library)
        native = bind_mixer(args.mixer)
        ensure(native.kz_start(2, RATE), "native impact mixer unavailable")
        try:
            with silent_wave(info["ticks"] * SAMPLES_PER_TICK + 3 * RATE) as source:
                summary = render(args, source, native, score=controls)
        finally:
            native.kz_stop()
        report = dict(sourceClipSha256=info["sha256"], replaySha256=replay_sha,
                      physicsSha256=args.physics_sha256, mixerSha256=args.mixer_sha256,
                      hits=hits, audio=summary, scope="authored offline duel only")
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError, wave.Error) as refused:
        print("duel-sound:", refused, file=sys.stderr)
        return 2


def options(parser):
    for name in ("clip", "physics", "mixer"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, help="new stereo WAV, no playback")
    destination.add_argument("--device", choices=("default", "null"), help="explicit Linux ALSA preview")
    parser.set_defaults(handler=run, mode="impact", sound=None, tier="intel-eco", events=None)


def register(commands):
    options(commands.add_parser("duel-sound", help="render confirmed hits from a local owned replay"))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    options(cli)
    raise SystemExit(run(cli.parse_args()))
