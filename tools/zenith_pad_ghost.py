"""【模块职责】把自有完整本机练习的原生对席动作接入当前练习。
【上游入口与下游输出】固定摘要的 ZDL1 或普通分局，经复演只输出对席已接受输入字。
【线程模型与不变量】一个本机时间轴、固定席序；失焦或卸载控制器时立即中止。
【安全修改指南】不是原版角色、网络对手或计分比赛；不沿用录像命中或 HP。
"""
from dataclasses import dataclass
import zlib
from hashlib import sha256
from itertools import islice
import json

from zenith_duel_caption_view import pinned
from zenith_physics import integer
from zenith_physics_duel import duel
from zenith_practice_tape import MAX_BYTES, stream_hash, unpack
from zenith_round_replay import EXPORT_SCHEMA, MAX_TICKS, SCHEMA, RoundTimeline, replay_rounds

ROUND_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Ghost:
    tape_sha: str
    history_sha: str
    inputs: tuple
    round_index: int | None = None
    guide: tuple = ()

    def play(self, source, window, descriptor):
        completed = 0
        for index, (batch, _) in enumerate(islice(source, len(self.inputs))):
            if "stopped" in descriptor or not window.focused() or window.focus_lost:
                descriptor.setdefault("stopped", "ghost-practice-unfocused")
                yield [("focus", False)], 0
                return
            completed += 1
            yield batch, self.inputs[index]
        if self.round_index is not None and completed == len(self.inputs):
            descriptor.setdefault("stopped", "local-ghost-round-complete")


    def retries(self, source, window, descriptor, restart):
        index = 0
        waiting = False
        for batch, _ in source:
            if "stopped" in descriptor or not window.focused() or window.focus_lost:
                descriptor.setdefault("stopped", "ghost-practice-unfocused")
                return
            if batch is restart:
                if index:
                    index, waiting = 0, False
                    yield restart, 0
                continue
            if index == len(self.inputs):
                if not waiting:
                    window.lib.SDL_SetWindowTitle(window.handle, b"Local ghost finished | Start to retry")
                    waiting = True
                continue
            word = self.inputs[index]
            index += 1
            yield batch, word


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("ambiguous local round fields")
    return data


def load_round_ghost(api, path, digest, ordinal, seats, *, guide=False):
    if path.suffix != ".json":
        raise ValueError("ghost round needs an exported local .json")
    document = json.loads(pinned(path, ROUND_BYTES, digest), object_pairs_hook=unique)
    if not isinstance(document, dict) or document.keys() != {"schema", "recording"}:
        raise ValueError("expected a complete local round export")
    data = document["recording"]
    if document["schema"] != EXPORT_SCHEMA or not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("unsupported local round export")
    if data.get("uids") != list(seats):
        raise ValueError("round ghost seats must match the local profile in order")
    verified = replay_rounds(api, data, view=guide)
    index = integer(ordinal, 1, min(MAX_TICKS, len(verified["rounds"]))) - 1
    segment, evidence = data["rounds"][index], verified["rounds"][index]
    points = ()
    if guide:
        rows = evidence["frames"]
        hashes = [row["sha256"] for row in rows]
        points = guide_positions(rows)
    else:
        hashes = evidence["sha256_by_tick"]
    history = sha256(b"".join(map(bytes.fromhex, hashes))).hexdigest()
    return Ghost(digest, history, tuple(pair[1] for pair in segment["frames"]), ordinal, points)


def guide_positions(rows):
    return tuple(tuple(row["actors"][0]["position"]) for row in rows)


def load_ghost(api, path, digest, seats, *, guide=False):
    if path.suffix != ".zdl":
        raise ValueError("ghost needs a complete local .zdl")
    raw = pinned(path, MAX_BYTES, digest)
    try:
        data, expected = unpack(raw)
    except zlib.error as failed:
        raise ValueError("damaged local ghost tape") from failed
    if list(seats) != data["uids"]:
        raise ValueError("ghost tape seats must match the local profile in order")
    timeline = RoundTimeline() if guide else None
    if stream_hash(duel(api, data, observe=timeline)) != expected:
        raise ValueError("ghost differs from current native practice build")
    points = guide_positions(timeline.frames) if timeline is not None else ()
    return Ghost(digest, expected.hex(), tuple(pair[1] for pair in data["frames"]), guide=points)
