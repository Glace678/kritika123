"""【模块职责】把真实本机双人道场回放的状态导出为只读逐帧三维调试记录。
【上游入口与下游输出】调用固定 SHA 的已构建本机物理 ABI；输出新 JSON，不改源。
【线程模型与不变量】独立复演不接账户/服务器；不输出席位 ID、操作字或原始帧。
【安全修改指南】没有实际技能 OBB/人体胶囊时必须保持缺项，绝不能按位置反造。
"""
import ctypes as ct
from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re

from zenith_physics import bind
from zenith_physics_duel import SIZE, configure, decode
from zenith_physics_replay import LIMIT, play, setup


NATIVE_LIMIT = 8 * 1024 * 1024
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
    require(path.name == "libkritika_physics_next.so" and SHA.fullmatch(expected), "需要已审本机原生库 SHA")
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


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("clip", "library", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--library-sha256", required=True)
    args = parser.parse_args()
    report = read_record(args.clip, args.library, args.library_sha256)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    main()
