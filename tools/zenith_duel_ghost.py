"""【模块职责】将两份自有开局练习的合法动作重新组合为真正新的本地原生对练。
【上游入口与下游输出】两份独立 SHA 固定的 DLR1 与已审核本地库；三条录像与新坐标回执。
【线程模型与不变量】原生 Arena 单写、固定 60Hz；原动作不改不重定向，新的坐标不是旧轨迹。
【安全修改指南】只限本人离线记录；不接房间网络、账号、匹配、持久化或原版进程。
"""
from argparse import ArgumentParser
from base64 import b64decode
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys

from zenith_duel_axes import world_xyz
from zenith_physics import bind
from zenith_physics_duel import SIZE, configure, decode, duel
from zenith_physics_replay import HEADER, LIMIT, SAMPLE, play, setup


ARENA = "DLR1-genesis-scalar-60Hz-local-practice-v1"
ALIAS = (1, 2)


def require(valid, explanation):
    if not valid:
        raise ValueError(explanation)


def digest(raw):
    return sha256(raw).hexdigest()


def pinned(path, expected, bound):
    require(path.is_file() and not path.is_symlink(), "explicit local regular recording or library required")
    with path.open("rb") as stream:
        raw = stream.read(bound + 1)
    require(0 < len(raw) <= bound and digest(raw) == expected, "local recording or library SHA mismatch")
    return raw


@dataclass(frozen=True)
class Original:
    content: bytes
    original_sha: str
    genesis: bytes
    inputs: tuple
    replay: bytes


def original(native, raw):
    # Native play checks identity of the actual built-in genesis and every DLR1 state CRC.
    info, replay = play(native, raw, 0)
    _, _, last, count, base, history, warm, _ = HEADER.unpack_from(raw)
    require(info["first"] == 1 and last == count and base == 0 and history == 1 and warm == 0,
            "ghost needs a complete opening from vanilla local arena genesis")
    root = raw[HEADER.size:HEADER.size + SIZE]
    words = tuple((first, second) for first, second, _, _ in SAMPLE.iter_unpack(raw[HEADER.size + SIZE:]))
    require(len(words) == count and len(replay) == count * SIZE, "incomplete source replay")
    for tick in range(1, count + 1):
        frame = decode(replay[(tick - 1) * SIZE:tick * SIZE])
        require(frame["tick"] == tick, "original frame clock diverged")
    return Original(raw, info["sha256"], root, words, replay)


def combine(ghost, challenger, side):
    require(ghost.original_sha != challenger.original_sha, "provide two distinct owned recordings")
    require(ghost.genesis == challenger.genesis and len(ghost.inputs) == len(challenger.inputs),
            "original arena genesis or tick domain differs")
    mixed = []
    for prior, active in zip(ghost.inputs, challenger.inputs, strict=True):
        pair = [active[0], active[1]]
        pair[side] = prior[side]
        # Delays in an old pairing are not assumed valid in the new locally controlled exercise.
        require(all(0 <= word <= 0xff for word in pair), "only zero-lag local practice inputs are supported")
        mixed.append(pair)
    return mixed


def compose_run(api, inputs):
    fresh = duel(api, dict(uids=list(ALIAS), frames=inputs, backend="scalar", record=len(inputs)))
    capture = fresh["archive"]["recent"]
    raw = b64decode(capture["payload"], validate=True)
    info, decoded = play(api.library, raw, 0)
    require(info["first"] == 1 and info["ticks"] == len(inputs), "unexpected native response tick domain")
    # Compare newly recorded control words to consumed controls, not to display position in either source.
    words = [[left, right] for left, right, _, _ in SAMPLE.iter_unpack(raw[HEADER.size + SIZE:])]
    require(words == inputs, "native recorder lost a composed control")
    hashes = []
    frames = []
    for index in range(0, len(decoded), SIZE):
        snapshot = decoded[index:index + SIZE]
        actual = decode(snapshot)
        checksum = digest(snapshot)
        require(actual["tick"] == len(frames) + 1, "new replay not contiguous")
        require(tuple(actor["uid"] for actor in actual["actors"]) == ALIAS, "actual arena aliases differ")
        seats = [dict(xyz=world_xyz(row["position"]), hp=row["fields"]["hp"],
                      events=row["fields"]["event"]) for row in actual["actors"]]
        frames.append(dict(tick=actual["tick"], seats=seats, scores=actual["counts"]["scores"], sha256=checksum))
        hashes.append(checksum)
    require(hashes == fresh["sha256_by_tick"], "native new recorder did not roundtrip")
    return raw, frames, digest(decoded)


def write(target, ghost, challenger, raw, report):
    output = target.resolve()
    output.mkdir()
    for name, body in (
        ("source-ghost.dlr", ghost.content), ("source-challenger.dlr", challenger.content),
        ("new-local-duel.dlr", raw),
    ):
        with (output / name).open("xb") as stream:
            stream.write(body)
    with (output / "new-local-duel.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


def validate_sources(opts, native):
    configure(native)
    setup(native)
    require(native.kpu_duel_backends() & 1, "no native scalar local arena")
    ghost = original(native, pinned(opts.ghost, opts.ghost_sha256, LIMIT))
    player = original(native, pinned(opts.challenger, opts.challenger_sha256, LIMIT))
    return ghost, player


def run(opts):
    try:
        pinned(opts.library, opts.library_sha256, 8 * 1024 ** 2)
        api = bind(opts.library)
        ghost, challenger = validate_sources(opts, api.library)
        side = int(opts.ghost_seat == "right")
        raw, frames, trace = compose_run(api, combine(ghost, challenger, side))
        pinned(opts.library, opts.library_sha256, 8 * 1024 ** 2)
        source = dict(ghostSha256=ghost.original_sha, challengerSha256=challenger.original_sha,
                      ghostReplaySha256=digest(ghost.replay), challengerReplaySha256=digest(challenger.replay),
                      genesisSha256=digest(ghost.genesis), librarySha256=opts.library_sha256,
                      ghostSeat=opts.ghost_seat)
        report = dict(schema="zenith-ghost-challenge-v1", arena=ARENA, stock=False,
                      source=source, newClipSha256=digest(raw), newReplaySha256=trace, frames=frames)
        write(opts.output, ghost, challenger, raw, report)
        print(json.dumps(dict(ticks=len(frames), newClipSha256=report["newClipSha256"], combat="new-local-arena")))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(f"duel-ghost: {error}", file=sys.stderr)
        return 2


def options(parser):
    for part in ("ghost", "challenger", "library"):
        parser.add_argument("--" + part, required=True, type=Path)
        parser.add_argument("--" + part + "-sha256", required=True)
    parser.add_argument("--ghost-seat", choices=("left", "right"), required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.set_defaults(handler=run)


def register(commands):
    options(commands.add_parser("duel-ghost", help="play newly composed owned ghost and challenger inputs"))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    options(cli)
    raise SystemExit(run(cli.parse_args()))
