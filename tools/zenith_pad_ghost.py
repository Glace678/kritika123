"""【模块职责】把自有完整本机练习的原生对席动作接入当前练习。
【上游入口与下游输出】固定摘要的 ZDL1，经原生重演后输出每帧已接受的对席输入字。
【线程模型与不变量】一个本机时间轴、固定席序；失焦或卸载控制器时立即中止。
【安全修改指南】不是原版角色、网络对手或计分比赛；不沿用录像命中或 HP。
"""
from dataclasses import dataclass
import zlib

from zenith_duel_caption_view import pinned
from zenith_physics_duel import duel
from zenith_practice_tape import MAX_BYTES, stream_hash, unpack


@dataclass(frozen=True)
class Ghost:
    tape_sha: str
    history_sha: str
    inputs: tuple

    def play(self, source, window, descriptor):
        for index, (batch, _) in enumerate(source):
            if "stopped" in descriptor or not window.focused() or window.focus_lost:
                descriptor.setdefault("stopped", "ghost-practice-unfocused")
                yield [("focus", False)], 0
                return
            yield batch, self.inputs[index]


def load_ghost(api, path, digest, seats):
    if path.suffix != ".zdl":
        raise ValueError("ghost needs a complete local .zdl")
    raw = pinned(path, MAX_BYTES, digest)
    try:
        data, expected = unpack(raw)
    except zlib.error as failed:
        raise ValueError("damaged local ghost tape") from failed
    if list(seats) != data["uids"]:
        raise ValueError("ghost tape seats must match the local profile in order")
    if stream_hash(duel(api, data)) != expected:
        raise ValueError("ghost differs from current native practice build")
    return Ghost(digest, expected.hex(), tuple(pair[1] for pair in data["frames"]))
