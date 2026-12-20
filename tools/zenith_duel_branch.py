# 【模块职责】从已核验的完整本地练习录像复制历史，开一局独立的反事实练习。
# 【上游入口与下游输出】读取显式固定摘要的录像和两席新动作，返回本地训练结果。
# 【线程模型与不变量】旧录像只读，新旧原生房间独立，分岔前每帧摘要必须一致。
# 【安全修改指南】不写旧录像、天梯或账号；禁止把新练习结果转换为认证比分。
from hashlib import sha256
from pathlib import Path

from zenith_physics import integer
from zenith_physics_duel import controls, duel
from zenith_practice_ladder import read_tape
from zenith_practice_tape import TICKS, canonical, require, stream_hash
from zenith_round_replay import RoundTimeline


def action(row):
    require(isinstance(row, dict) and set(row) == {"x", "z", "buttons"},
            "each seat must specify x, z and buttons")
    return controls(row["x"], row["z"], row["buttons"], 0, 0)


def replacement(rows, limit):
    require(isinstance(rows, list) and 1 <= len(rows) <= limit, "invalid local branch length")
    result = []
    for pair in rows:
        require(isinstance(pair, list) and len(pair) == 2, "each tick requires two explicit seats")
        result.append([action(seat) for seat in pair])
    return result


def checked_tape(path, tape_sha, accepted_sha):
    require(path.is_file() and not path.is_symlink(), "expected an ordinary local tape file")
    raw, source, accepted = read_tape(path)
    require(sha256(raw).hexdigest() == tape_sha and accepted.hex() == accepted_sha,
            "tape identity or accepted replay digest differs")
    return raw, canonical(source), accepted


def verified_history(api, source, accepted):
    full = duel(api, source)
    require(stream_hash(full) == accepted, "native full replay differs from accepted digest")
    return full


def branch(api, request, view=False):
    require(set(request) == {"tape", "tape_sha256", "accepted_sha256", "tick", "actions"},
            "expected tape, explicit digests, tick and new ordinary actions")
    path = Path(request["tape"])
    raw, source, accepted = checked_tape(path, request["tape_sha256"], request["accepted_sha256"])
    original = sha256(raw).hexdigest()
    tick = integer(request["tick"], 0, TICKS - 1)
    suffix = replacement(request["actions"], min(600, TICKS - tick))
    full = verified_history(api, source, accepted)
    branch_data = dict(uids=source["uids"], frames=source["frames"][:tick] + suffix)
    alternate = RoundTimeline(max(1, tick)) if view else None
    trial = duel(api, branch_data, observe=alternate)
    hashes = trial["sha256_by_tick"]
    require(hashes[:tick] == full["sha256_by_tick"][:tick], "native prefix diverged")
    end = len(hashes)
    original_view = RoundTimeline(max(1, tick)) if view else None
    reference = duel(api, dict(uids=source["uids"], frames=source["frames"][:end]), observe=original_view)
    require(reference["sha256_by_tick"] == full["sha256_by_tick"][:end], "native reference differs")
    after, _, _ = read_tape(path)
    require(raw == after, "original recording changed")
    if view:
        return compare_view(original, accepted, tick, original_view, alternate, reference, trial)
    return dict(schema="zenith-local-counterfactual-v1", rated=False, source_sha256=original,
                accepted_sha256=accepted.hex(), fork_tick=tick, verified_prefix_ticks=tick,
                original_sha256_by_tick=reference["sha256_by_tick"][tick:],
                branch_sha256_by_tick=hashes[tick:], original_at_end=reference["last"],
                branch_at_end=trial["last"])


def compare_view(source, accepted, tick, original, alternate, reference, trial):
    first = max(1, tick)
    require([row["sha256"] for row in original.frames] == reference["sha256_by_tick"][first - 1:],
            "native original view differs from verified reference")
    require([row["sha256"] for row in alternate.frames] == trial["sha256_by_tick"][first - 1:],
            "native branch view differs from verified replay")
    return dict(schema="zenith-local-fork-view-v1", rated=False, hz=60, tapeSha256=source,
                acceptedSha256=accepted.hex(), forkTick=tick, verifiedPrefixTicks=tick,
                original=dict(frames=original.frames), branch=dict(frames=alternate.frames))
