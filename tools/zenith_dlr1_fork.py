"""【模块职责】从本机自有 DLR1 初始房间录像创建仅替换 B 席普通动作的衍生录像。
【上游入口与下游输出】操作者指定录像和已审原生库摘要以及帧范围；输出新可回放 DLR1。
【线程模型与不变量】独立原生房间重演原片和新片，分岔前完整快照必须一致，原件只读。
【安全修改指南】不接收在线重放、裁剪初始状态、原始输入字编辑、存档或评级；不将文件摘要当作身份验证。
"""
from argparse import ArgumentParser
import base64
from hashlib import sha256
import json
from pathlib import Path

from zenith_dojo_view import SHA, artifact, local_input, require
from zenith_duel_branch import action
from zenith_physics import bind
from zenith_physics_duel import SIZE, configure, decode, duel
from zenith_physics_replay import HEADER, LIMIT, SAMPLE, play, setup

ACTION_LIMIT = 24 * 1024


def snapshot_hashes(frames):
    return [sha256(frames[start:start + SIZE]).hexdigest() for start in range(0, len(frames), SIZE)]


def source_inputs(raw, info):
    require(info["first"] == 1 and info["history"] == 1 and info["warmup"] == 0,
            "Requires a complete clip beginning at the original room start")
    initial_at = HEADER.size
    first = decode(raw[initial_at:initial_at + SIZE])
    require(first["tick"] == 0, "Unexpected starting snapshot")
    seats = [actor["uid"] for actor in first["actors"]]
    pairs = [[left, right] for left, right, _, _ in SAMPLE.iter_unpack(raw[initial_at + SIZE:])]
    require(len(pairs) == info["ticks"], "Missing accepted recorded inputs")
    return seats, pairs


def replacement(path, keep, count):
    rows = json.loads(local_input(path, ACTION_LIMIT))
    require(isinstance(rows, list) and 1 <= len(rows) <= count - keep,
            "Provide ordinary seat-B actions within the original recorded suffix")
    return [action(row) for row in rows]


def visible_outcome(frame):
    return dict(tick=frame["tick"], hp=[actor["fields"]["hp"] for actor in frame["actors"]],
                scores=frame["counts"]["scores"], evades=frame["counts"]["evades"])


def verified_fork(api, raw, keep, action_file):
    native = api.library
    configure(native)
    setup(native)
    require(native.kpu_duel_backends() & 1, "Native scalar backend unavailable")
    info, accepted = play(native, raw, 0)
    seats, words = source_inputs(raw, info)
    require(1 <= keep < len(words), "Keep at least one original tick before the fork")
    new_right = replacement(action_file, keep, len(words))
    full = duel(api, dict(uids=seats, frames=words))
    reference = snapshot_hashes(accepted)
    require(full["sha256_by_tick"] == reference, "Fresh native authority differs from the accepted clip")
    pairs = [pair.copy() for pair in words]
    for index, word in enumerate(new_right, keep):
        pairs[index][1] = word
    require(pairs != words, "Choose at least one different ordinary seat-B action")
    trial = duel(api, dict(uids=seats, frames=pairs, record=len(words)))
    recent = trial["archive"]["recent"]
    require(recent is not None, "Native recorder did not return the new clip")
    output = base64.b64decode(recent["payload"], validate=True)
    _, rewound = play(native, output, 0)
    prefix = keep * SIZE
    changed = snapshot_hashes(rewound)
    require(changed == trial["sha256_by_tick"], "New recording failed independent native replay")
    require(rewound[:prefix] == accepted[:prefix], "Native prefix differs")
    return output, dict(
        schema="zenith-local-dlr1-derivative-v1", rated=False, scope="own offline practice only",
        fork_after_tick=keep, verified_prefix_ticks=keep,
        prefix_sha256=sha256(accepted[:prefix]).hexdigest(),
        first_changed_tick=next((i for i, (a, b) in enumerate(zip(reference, changed), 1) if a != b), None),
        original_at_end=visible_outcome(full["last"]), branch_at_end=visible_outcome(trial["last"]),
    )


def main():
    parser = ArgumentParser(description="Fork your own complete local DLR1; never replace the original")
    parser.add_argument("--clip", required=True, type=Path)
    parser.add_argument("--clip-sha256", required=True)
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--library-sha256", required=True)
    parser.add_argument("--keep-through", required=True, type=int)
    parser.add_argument("--seat-b", required=True, type=Path,
                        help="JSON list of {x,z,buttons} starting at the next tick")
    parser.add_argument("--output", required=True, type=Path, help="new derivative .dlr file")
    args = parser.parse_args()
    try:
        require(args.output.suffix.lower() == ".dlr" and not args.clip.is_symlink(),
                "Choose a fresh .dlr name and a regular local recording")
        raw = local_input(args.clip, LIMIT)
        digest = sha256(raw).hexdigest()
        require(SHA.fullmatch(args.clip_sha256) and digest == args.clip_sha256, "Original clip digest differs")
        artifact(args.library, args.library_sha256)
        output, receipt = verified_fork(bind(args.library), raw, args.keep_through, args.seat_b)
        artifact(args.library, args.library_sha256)
        require(raw == local_input(args.clip, LIMIT), "Original clip changed")
        with args.output.open("xb") as destination:
            destination.write(output)
        print(json.dumps(dict(receipt, source_sha256=digest, derivative_sha256=sha256(output).hexdigest())))
    except (ValueError, OSError, RuntimeError, AttributeError, KeyError, TypeError) as exc:
        parser.exit(2, f"Local fork refused: {exc}\n")


if __name__ == "__main__":
    main()
