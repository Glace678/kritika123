# 【模块职责】记录并复演一次普通本地练习内由 Start 分开的实际原生回合。
# 【上游入口与下游输出】已接受的双席动作、逐帧摘要；同一离线重放入口还原各局末态。
# 【线程模型与不变量】只读输入，逐局创建独立房间，任何摘要不符都不发布局结果。
# 【安全修改指南】只支持本地未计分练习；无账号、在线数据或存档权限。
from zenith_physics import integer
from zenith_physics_duel import decode, duel, owners
from zenith_practice_tape import require

SCHEMA = "zenith-local-rounds-v1"
SEEK_SCHEMA = "zenith-local-round-seek-v1"
MAX_TICKS = 3600


def capture_round(result):
    return dict(frames=result["frames"], sha256_by_tick=result["sha256_by_tick"])


def replay_rounds(api, data, pick=None):
    require(set(data) == {"schema", "uids", "rounds"}, "expected exact local round replay document")
    seats = owners(data)
    segments = data["rounds"]
    require(isinstance(segments, list) and 1 <= len(segments) <= MAX_TICKS, "invalid practice rounds")
    remaining = MAX_TICKS
    results = []
    if pick is not None:
        require(pick[0] <= len(segments), "seek round is outside the recording")
    for ordinal, segment in enumerate(segments, 1):
        require(isinstance(segment, dict) and set(segment) == {"frames", "sha256_by_tick"},
                "expected accepted inputs and original digests")
        frames, expected = segment["frames"], segment["sha256_by_tick"]
        require(isinstance(frames, list) and isinstance(expected, list) and 1 <= len(frames) <= remaining
                and len(expected) == len(frames), "invalid accepted round length")
        remaining -= len(frames)
        selector = None
        if pick is not None and ordinal == pick[0]:
            require(pick[1] <= len(frames), "seek tick is outside the selected round")
            selector = NativeFrame(pick[1])
        played = duel(api, dict(frames=frames, uids=seats), observe=selector)
        require(played["sha256_by_tick"] == expected, f"round {len(results) + 1} differs from original")
        summary = dict(ticks=len(frames), last=played["last"], sha256_by_tick=expected)
        if selector is not None:
            summary["selected"] = selector.view(expected)
        results.append(summary)
    return dict(schema=SCHEMA, rated=False, rounds=results)



class NativeFrame:
    def __init__(self, tick):
        self.tick = tick
        self.raw = None

    def __call__(self, tick, raw):
        if self.tick == tick:
            self.raw = raw

    def view(self, witnesses):
        from hashlib import sha256

        require(self.raw is not None, "native seek snapshot is missing")
        actual = sha256(self.raw).hexdigest()
        require(actual == witnesses[self.tick - 1], "native seek snapshot differs")
        state = decode(self.raw)
        seats = [visible_actor(actor) for actor in state["actors"]]
        return dict(tick=self.tick, actors=seats, scores=state["counts"]["scores"], nativeSha256=actual)


def visible_actor(actor):
    x, z, y = actor["position"]
    fields = actor["fields"]
    return dict(position=[x, y, z], hp=fields["hp"], mp=fields["mp"], dash=fields["dash"],
                guard=fields["guard"], cooldown=fields["cooldown"], stop=fields["stop"])


def seek_round(api, data):
    require(set(data) == {"schema", "round", "tick", "recording"}, "expected explicit local round seek")
    ordinal = integer(data["round"], 1, MAX_TICKS)
    tick = integer(data["tick"], 1, MAX_TICKS)
    recording = data["recording"]
    require(isinstance(recording, dict) and recording.get("schema") == SCHEMA, "expected a local pad recording")
    result = replay_rounds(api, recording, pick=(ordinal, tick))
    return dict(schema=SEEK_SCHEMA, round=ordinal, frame=result["rounds"][ordinal - 1]["selected"], rated=False)
