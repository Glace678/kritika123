"""【模块职责】让普通双手柄练习从已接受的一帧开一个新的本机分支。
【上游入口与下游输出】SDL Start、真实逐帧输入与摘要；独立输出原时间线与分支。
【线程模型与不变量】同一窗口和线程，回放前缀逐帧核验后才开启新输入。
【安全修改指南】不要复用旧输入队列、修改旧帧或接排行/网络；只支持作者本机场。
"""
from zenith_pad_live_fork import put_prefix
from zenith_pad_practice import Seat, play, room
from zenith_physics import bind, integer

ALLOWED = {
    "profile", "catalog", "catalog_sha256", "library", "output", "device", "opponent_device",
    "opponent_bindings", "ticks", "arena", "arena_size", "branch_on_start", "handler",
}


def retain(data):
    return (tuple(tuple(words) for words in data["frames"]), tuple(data["sha256_by_tick"]))


def run_branch(native, seats, skills, source, draw, past, end):
    words, hashes = retain(past)
    with room(native, seats) as handle:
        seed = put_prefix(native, handle, words, hashes, end)
        draw(seed[0])
        suffix, _ = play(native, handle, Seat(skills[0]), source, None, observer=draw,
                         opponent=Seat(skills[1]), prefix=seed)
    return dict(seed=seed[0], seedSha256=seed[1], suffix=suffix)


def live_branch(args):
    from zenith_pad_command import load_profile, opponent_profile, select

    excluded = [key for key, value in vars(args).items()
                if key not in ALLOWED and value is not None and value is not False and value != ()]
    if excluded or not args.arena or args.device is None or args.opponent_device is None:
        raise ValueError("--branch-on-start needs plain unranked local dual-controller --arena")
    ticks = integer(args.ticks, 3, 3600)
    end = integer(args.branch_on_start, 1, ticks - 2)
    seats, first, page = load_profile(args)
    second = opponent_profile(args)
    native = bind(args.library).library
    branch = None
    with select(args) as bundle:
        events, descriptor, _, draw, *_ = bundle
        source = iter(events)
        with room(native, seats) as handle:
            original, branch_requested = play(native, handle, Seat(first), source, None, observer=draw,
                                              opponent=Seat(second))
        if branch_requested:
            branch = run_branch(native, seats, (first, second), source, draw, original, end)
    return dict(schema="zenith-live-same-window-branch-v1", rated=False, uids=seats, page=page,
                original=original, branch=branch, source=descriptor)
