"""【模块职责】把真实本机双人道场回放的状态导出为只读逐帧三维调试记录。
【上游入口与下游输出】调用固定 SHA 的已构建本机物理 ABI；输出新 JSON，不改源。
【线程模型与不变量】独立复演不接账户/服务器；不输出席位 ID、操作字或原始帧。
【安全修改指南】没有实际技能 OBB/人体胶囊时必须保持缺项，绝不能按位置反造。
"""
import ctypes as ct
from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re

from zenith_physics import bind
from zenith_physics_duel import SIZE, configure, decode, duel
from zenith_physics_replay import LIMIT, play, setup
from zenith_round_replay import capture_round
from zenith_pad_bot import WARNING_TICKS


NATIVE_LIMIT = 8 * 1024 * 1024
LIVE_RECORD_LIMIT = 2 * 1024 * 1024
COLLISION_RIM = .38
SHA = re.compile(r"[a-f0-9]{64}")


def require(valid, detail):
    if not valid:
        raise ValueError(detail)


def local_input(path, limit):
    require(path.is_file() and 0 < path.stat().st_size <= limit, "本机源文件无效或超限")
    with path.open("rb") as reader:
        result = reader.read(limit + 1)
    require(0 < len(result) <= limit, "本机源超限")
    return result


def artifact(path, expected):
    # Match the actual per-platform release target in engine_physics_next/Makefile.
    name = "kritika_physics_next.dll" if os.name == "nt" else "libkritika_physics_next.so"
    require(path.name == name and SHA.fullmatch(expected), "需要已审本机原生库 SHA")
    require(path.is_file() and 0 < path.stat().st_size <= NATIVE_LIMIT, "本机原生库容量")
    with path.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    require(before == expected, "本机原生库不匹配")


def actor(row):
    # DUL1 actually serializes x,z,y. Drawing uses the ordinary XYZ coordinate convention.
    x, z, y = row["position"]
    flags = row["fields"]
    return dict(position=[x, y, z], dash=flags["dash"], guard=flags["guard"],
                cast=bool(flags["event"] & 2), evade=bool(flags["event"] & 4),
                armor=flags["armor"], score=bool(flags["event"] & 8))


def frame_record(raw):
    actual = decode(raw)
    seats = [actor(identity) for identity in actual["actors"]]
    return dict(tick=actual["tick"], seats=seats, replaySha256=sha256(raw).hexdigest())


def relative_cast_bounds(native):
    bounds = getattr(native, "kpu_duel_hit_bounds", None)
    if bounds is None:
        return None
    values = (ct.c_double * 2)()
    bounds.argtypes = (ct.POINTER(ct.c_double), ct.c_uint32)
    bounds.restype = ct.c_int
    require(bounds(values, 2) == 1 and all(.1 <= value <= 4 for value in values), "不支持的判定范围")
    return tuple(values)


def read_record(clip, library, expected):
    source = local_input(clip, LIMIT)
    artifact(library, expected)
    native = bind(library).library
    configure(native)
    setup(native)
    require(native.kpu_duel_backends() & 1, "无本机 scalar 道场")
    info, frames = play(native, source, 0)
    artifact(library, expected)
    result = [frame_record(frames[i:i + SIZE]) for i in range(0, len(frames), SIZE)]
    require([row["tick"] for row in result] == list(range(info["first"], info["last"] + 1)),
            "原生逐帧或回放轴不一致")
    shape = relative_cast_bounds(native)
    limits = dict(contactRim=COLLISION_RIM, hitObb=False, hurtCapsule=False)
    schema = "kritika-dojo-overlay-v1"
    if shape is not None:
        limits["relativeCast"] = list(shape)
        schema = "kritika-dojo-overlay-v2"
    return dict(schema=schema, scope="native offline arena playback only",
                source=dict(clipSha256=info["sha256"], nativeSha256=expected,
                            replaySha256=sha256(frames).hexdigest(), hz=60, kind="DLR1-to-DUL1"),
                limits=limits, frames=result)


def defended(before, frame):
    prior = before["actors"][0]["fields"]
    human, coach = [a["fields"] for a in frame["actors"]]
    if not coach["event"] & 2:
        return None
    loss = prior["hp"] - human["hp"]
    scored = frame["counts"]["scores"] - before["counts"]["scores"]
    evaded = frame["counts"]["evades"] - before["counts"]["evades"]
    if loss > 0 and coach["event"] & 8 and scored == 1:
        return dict(result="hit", hpBefore=prior["hp"], hpAfter=human["hp"])
    if loss == 0 and human["guard"] and human["event"] & 4 and evaded == 1 and not coach["event"] & 8:
        return dict(result="parried", hpBefore=prior["hp"], hpAfter=human["hp"])
    return dict(result="unconfirmed", hpBefore=prior["hp"], hpAfter=human["hp"])


class DefenseFrames:
    def __init__(self):
        self.before = None
        self.frames = []
        self.raw = sha256()

    def __call__(self, tick, raw):
        frame = decode(raw)
        row = frame_record(raw)
        require(tick == row["tick"] == len(self.frames) + 1, "道场防守帧时序不符")
        row["defense"] = defended(self.before, frame) if self.before is not None else None
        self.frames.append(row)
        self.before = frame
        self.raw.update(raw)


def threat_windows(rows):
    end = 0
    for closing in rows:
        tick = closing["tick"]
        opened = tick - WARNING_TICKS
        result = closing["defense"]
        if opened <= end or result is None or result["result"] not in ("hit", "parried"):
            continue
        if closing["seats"][1]["cast"]:
            # Author replay reconstruction, never an asserted live warning timestamp.
            result["warningTick"] = opened
            end = tick


def read_defense(path, source_sha, library, expected):
    source = local_input(path, LIVE_RECORD_LIMIT)
    require(SHA.fullmatch(source_sha) and sha256(source).hexdigest() == source_sha, "本机练习记录摘要不符")
    data = json.loads(source)
    require(isinstance(data, dict) and data.get("backend") == "scalar" and data.get("tick_hz") == 60,
            "只接受本机 scalar 60Hz 练习记录")
    segment = capture_round(data)
    count = len(segment["frames"])
    require(1 <= count <= 600 and len(segment["sha256_by_tick"]) == count, "本机练习帧数不符")
    artifact(library, expected)
    api = bind(library)
    observed = DefenseFrames()
    witness = duel(api, dict(uids=data["uids"], frames=segment["frames"]), observe=observed)
    require(witness["sha256_by_tick"] == segment["sha256_by_tick"], "本机练习帧与原始摘要不符")
    artifact(library, expected)
    threat_windows(observed.frames)
    limits = dict(contactRim=COLLISION_RIM, hitObb=False, hurtCapsule=False)
    shape = relative_cast_bounds(api.library)
    if shape is not None:
        limits["relativeCast"] = shape
    return dict(schema="kritika-dojo-overlay-defense-v1", scope="native offline arena playback only",
                source=dict(recordingSha256=source_sha, nativeSha256=expected,
                            replaySha256=observed.raw.hexdigest(), hz=60, kind="accepted-input-to-DUL1"),
                limits=limits, frames=observed.frames)


def read_strikes(path, source_sha, library, expected):
    from zenith_dojo_strikes import StrikeFrames

    source = local_input(path, LIVE_RECORD_LIMIT)
    require(SHA.fullmatch(source_sha) and sha256(source).hexdigest() == source_sha, "本机练习记录摘要不符")
    data = json.loads(source)
    require(isinstance(data, dict) and data.get("backend") == "scalar" and data.get("tick_hz") == 60,
            "只接受本机 scalar 60Hz 练习记录")
    segment = capture_round(data)
    count = len(segment["frames"])
    require(1 <= count <= 600 and len(segment["sha256_by_tick"]) == count, "本机练习帧数不符")
    artifact(library, expected)
    api = bind(library)
    shape = relative_cast_bounds(api.library)
    require(shape is not None, "缺少同一原生库的判定半径")
    observed = StrikeFrames(api.library, shape[0], frame_record)
    witness = duel(api, dict(uids=data["uids"], frames=segment["frames"]), observe_room=observed)
    require(witness["sha256_by_tick"] == segment["sha256_by_tick"], "本机练习帧与原始摘要不符")
    artifact(library, expected)
    return dict(schema="kritika-dojo-overlay-strikes-v1", scope="native offline arena playback only",
                source=dict(recordingSha256=source_sha, nativeSha256=expected,
                            replaySha256=observed.raw.hexdigest(), hz=60, kind="accepted-input-to-DUL1"),
                limits=dict(contactRim=COLLISION_RIM, hitObb=False, hurtCapsule=False, relativeCast=shape),
                frames=observed.frames)


def main():
    parser = ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--clip", type=Path)
    inputs.add_argument("--defense-recording", type=Path)
    inputs.add_argument("--strike-recording", type=Path)
    parser.add_argument("--recording-sha256")
    for name in ("library", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--library-sha256", required=True)
    args = parser.parse_args()
    recording = args.defense_recording or args.strike_recording
    if recording is not None:
        if args.recording_sha256 is None:
            parser.error("a local recording requires --recording-sha256")
        read = read_strikes if args.strike_recording is not None else read_defense
        report = read(recording, args.recording_sha256, args.library, args.library_sha256)
    else:
        if args.recording_sha256 is not None:
            parser.error("--recording-sha256 requires a local recording")
        report = read_record(args.clip, args.library, args.library_sha256)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    main()
