"""【模块职责】从已验证的本机 DLR1 复演导出真实动作与逐帧战斗隔离标记。
【上游入口与下游输出】明确选择的本机库和回放；输出无席号的只读数据文件。
【线程模型与不变量】无游戏连接、无玩家写入；不把视觉状态传回原生。
【安全修改指南】快照是实际位移和速度，不宣称原版角色的关节轨迹。
"""
from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re

from zenith_physics import PHYSICS_RELEASE_NAME, bind
from zenith_physics_duel import SIZE, configure, decode
from zenith_physics_replay import LIMIT, play, setup


SHA = re.compile(r"[a-f0-9]{64}")
MAX_NATIVE = 8 * 1024 * 1024
COMBAT_EVENTS = 1 | 2 | 4 | 8


def require(valid, label):
    if not valid:
        raise ValueError(label)


def stable_artifact(path, pin):
    require(SHA.fullmatch(pin) and path.name == PHYSICS_RELEASE_NAME, "需要经审核的本机库摘要")
    require(path.is_file() and 0 < path.stat().st_size <= MAX_NATIVE, "本机库大小不符")
    with path.open("rb") as stream:
        actual = file_digest(stream, "sha256").hexdigest()
    require(actual == pin, "本机库摘要不符")


def xyz(values):
    # The real DUL1 ABI serializes x,z,y (including velocity).
    x, z, y = values
    return [x, y, z]


def pose(actor):
    state = actor["fields"]
    armed = any(state[k] for k in ("dash", "guard", "armor", "stop"))
    combat = armed or (state["event"] & COMBAT_EVENTS) != 0
    return dict(position=xyz(actor["position"]), velocity=xyz(actor["velocity"]), combat=combat)


def captured(raw):
    frame = decode(raw)
    return dict(tick=frame["tick"], sha256=sha256(raw).hexdigest(),
                actors=[pose(actor) for actor in frame["actors"]])


def export_record(clip, library, pin):
    with clip.open("rb") as file:
        encoded = file.read(LIMIT + 1)
    require(0 < len(encoded) <= LIMIT, "道场片段超限")
    stable_artifact(library, pin)
    native = bind(library).library
    configure(native)
    setup(native)
    require(native.kpu_duel_backends() & 1, "缺少本机标量复演")
    info, raw = play(native, encoded, 0)
    stable_artifact(library, pin)
    frames = [captured(raw[i:i + SIZE]) for i in range(0, len(raw), SIZE)]
    require([frame["tick"] for frame in frames] == list(range(info["first"], info["last"] + 1)),
            "原生 Tick 断序")
    return dict(schema="kritika-life-replay-v1", origin="DLR1-to-DUL1-native",
                clipSha256=info["sha256"], nativeSha256=pin, framesSha256=sha256(raw).hexdigest(),
                hz=60, frames=frames)


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ("clip", "library", "output"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--library-sha256", required=True)
    args = parser.parse_args()
    result = export_record(args.clip, args.library, args.library_sha256)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, separators=(",", ":"), allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
