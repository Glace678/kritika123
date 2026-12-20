"""【模块职责】从验证通过的本机录像前缀开一个当场可控、独占的原生练习房。
【上游入口与下游输出】两份固定录像摘要、同身份本机手柄、60 Hz 实际动作与独立诊断 JSON。
【线程模型与不变量】同一房间回放前缀再步进；中立屏障前无控制，失焦/断连不接手新动作。
【安全修改指南】只能控制第一席，第二席中立；不写旧录像，不导出排行、幽灵或原版资料。
"""
import time

from zenith_duel_branch import checked_tape, verified_history
from zenith_pad_practice import Seat, point_at, room, snapshot
from zenith_pad_sdl import open_device, runtime
from zenith_pad_window import arena_output, capture_seats, screen
from zenith_physics import bind, integer
from zenith_practice_ladder import read_tape
from zenith_practice_tape import TICKS, require

NS = 1_000_000_000
ALLOWED = {"profile", "catalog", "catalog_sha256", "library", "output", "device", "ticks", "arena",
           "fork_tape", "fork_tape_sha256", "fork_accepted_sha256", "fork_tick", "handler"}


def validate_fork(args):
    unexpected = [key for key, value in vars(args).items()
                  if key not in ALLOWED and value is not None and value is not False and value != ()]
    require(not unexpected and args.device is not None and args.arena,
            "live fork requires plain single-controller --arena; other practice modes are not supported")
    require(all(value is not None for value in
                (args.fork_tape, args.fork_tape_sha256, args.fork_accepted_sha256, args.fork_tick)),
            "live fork needs the tape, both digests and the fork tick")


def put_prefix(native, handle, source, hashes, end):
    for tick, frame in enumerate(source[:end], 1):
        if not native.kpu_duel_step(handle, *frame):
            raise ValueError("native fork prefix input was rejected")
        _, actual = snapshot(native, handle, tick)
        require(actual == hashes[tick - 1], f"native fork prefix frame {tick} differs")
    return snapshot(native, handle, end)


def wait_neutral(device, window, seat, neutral):
    descriptor = {}
    window.lib.SDL_SetWindowTitle(window.handle, b"Unranked fork | focus and release all controls")
    for attempt in range(301):
        capture_seats(window, (device,), descriptor)
        require("stopped" not in descriptor, "local handoff interrupted before neutral")
        epoch = neutral(device, window, descriptor)
        if epoch is not None:
            # Feed only the current neutral sample, never queued events from the prefix/ready pump.
            seat.collect([("focus", False), ("focus", True)])
            return epoch, attempt
        time.sleep(1 / 60)
    raise ValueError("local handoff timed out waiting for a focused neutral controller")


def continue_fork(native, handle, previous, seat, device, window, view, ticks, epoch):
    start = time.perf_counter_ns()
    accepted = []
    descriptor = {}
    for offset in range(1, ticks + 1):
        until = start + (offset - 1) * NS // 60 - time.perf_counter_ns()
        if until > 0:
            time.sleep(until / NS)
        elif until < -250_000_000:
            raise RuntimeError("local fork clock overrun")
        batch, = capture_seats(window, (device,), descriptor)
        if descriptor or window.focus_epoch != epoch or not window.focused():
            break
        word, _ = seat.take(point_at(previous["actors"]), batch)
        tick = previous["tick"] + 1
        require(native.kpu_duel_step(handle, word, 0), "native local fork input was rejected")
        previous, digest = snapshot(native, handle, tick)
        accepted.append(dict(tick=tick, input=[word, 0], sha256=digest))
        view.draw(previous)
    return accepted, previous, len(accepted) != ticks


def show_fork(args, native, seats, skills, source, hashes, end, ticks, neutral):
    with room(native, seats) as handle:
        previous, digest = put_prefix(native, handle, source, hashes, end)
        seed = dict(tick=end, nativeSha256=digest, hp=[actor["fields"]["hp"] for actor in previous["actors"]])
        seat = Seat(skills)
        with runtime() as (lib, version), screen(lib, True) as window, open_device(lib, args.device) as device:
            with arena_output(window) as view:
                view.draw(previous)
                epoch, waits = wait_neutral(device, window, seat, neutral)
                view.label = None
                frames, last, interrupted = continue_fork(native, handle, previous, seat, device, window,
                                                          view, ticks, epoch)
    return dict(seed=seed, neutralWaitPumps=waits, sdl2=version, frames=frames, last=last, interrupted=interrupted)


def local_fork(args, seats, skills, info, neutral):
    validate_fork(args)
    end = integer(args.fork_tick, 1, TICKS - 1)
    ticks = integer(args.ticks, 1, 600)
    api = bind(args.library)
    raw, source, digest = checked_tape(args.fork_tape, args.fork_tape_sha256, args.fork_accepted_sha256)
    require(tuple(source["uids"]) == tuple(seats), "local profile differs from both recorded seat identifiers")
    verified = verified_history(api, source, digest)
    result = show_fork(args, api.library, seats, skills, source["frames"], verified["sha256_by_tick"],
                       end, ticks, neutral)
    after, _, _ = read_tape(args.fork_tape)
    require(raw == after, "original recording changed")
    return dict(schema="zenith-live-local-fork-v1", rated=False, verifiedPrefixTicks=end,
                sourceSha256=args.fork_tape_sha256, acceptedSha256=digest.hex(), page=info, **result)
