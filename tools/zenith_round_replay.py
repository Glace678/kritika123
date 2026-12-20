# 【模块职责】记录并复演一次普通本地练习内由 Start 分开的实际原生回合。
# 【上游入口与下游输出】已接受的双席动作、逐帧摘要；同一离线重放入口还原各局末态。
# 【线程模型与不变量】只读输入，逐局创建独立房间，任何摘要不符都不发布局结果。
# 【安全修改指南】只支持本地未计分练习；无账号、在线数据或存档权限。
from zenith_physics_duel import duel, owners
from zenith_practice_tape import require

SCHEMA = "zenith-local-rounds-v1"
MAX_TICKS = 3600


def capture_round(result):
    return dict(frames=result["frames"], sha256_by_tick=result["sha256_by_tick"])


def replay_rounds(api, data):
    require(set(data) == {"schema", "uids", "rounds"}, "expected exact local round replay document")
    seats = owners(data)
    segments = data["rounds"]
    require(isinstance(segments, list) and 1 <= len(segments) <= MAX_TICKS, "invalid practice rounds")
    remaining = MAX_TICKS
    results = []
    for segment in segments:
        require(isinstance(segment, dict) and set(segment) == {"frames", "sha256_by_tick"},
                "expected accepted inputs and original digests")
        frames, expected = segment["frames"], segment["sha256_by_tick"]
        require(isinstance(frames, list) and isinstance(expected, list) and 1 <= len(frames) <= remaining
                and len(expected) == len(frames), "invalid accepted round length")
        remaining -= len(frames)
        played = duel(api, dict(frames=frames, uids=seats))
        require(played["sha256_by_tick"] == expected, f"round {len(results) + 1} differs from original")
        results.append(dict(ticks=len(frames), last=played["last"], sha256_by_tick=expected))
    return dict(schema=SCHEMA, rated=False, rounds=results)
