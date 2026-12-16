# 【模块职责】把专属虚拟手柄的一轮真实事件遍历完整练习目录；逐帧对照 C++ 回放与 Java 对战核。
# 【上游入口与下游输出】CLI 传入冻结目录、事件和两端编译结果。逐页新建本地房间及独立 Java 进程。
# 【线程模型与不变量】一次一页，临时文件不复用。每个动作保留真实请求键，空槽不得映射成任何攻击。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅投影通用练习动作。输出不证明正式游戏内技能、硬件或联网状态。

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from zenith_pad_command import convert, read
from zenith_pad_page import catalog_entries
from zenith_physics import bind
from zenith_physics_duel import SIZE, decode, duel

TRACE_SLOTS = (*range(1, 17), 12)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_edges(report, slots):
    ordered = []
    pending = []
    projected = []
    for tick in report["observations"]:
        require(not tick["cancelled_inputs"] and not tick["pending"], "unexpected queued or cancelled action")
        if tick["projected_request"] is not None:
            projected.append(tick["projected_request"])
        for edge in tick["events"]:
            if edge["phase"] == "down":
                pending.append(edge)
                ordered.append(edge)
            else:
                require(pending and edge == dict(pending.pop(0), phase="up"), "release does not match key down")
    require(not pending and not report["cancelled_at_end"], "held controls")
    require(not report["unprojected_at_end"], "deferred controls")
    require(report["simultaneous_trigger_rejections"] == 1, "overlapping triggers")
    pressed = [(i, slots[i - 1]) for i in TRACE_SLOTS if i <= len(slots)]
    require(report["unbound_rejections"] == len(TRACE_SLOTS) - len(pressed), "blank activated")
    require([(e["slot"], e["skill"]) for e in ordered[1:-1]] == pressed, "wrong keys or order")
    require(len(ordered) == len(pressed) + 2, "wrong event count")
    require(ordered[0]["action"] == "lock" and ordered[-1]["action"] == "dodge", "actions changed")
    require(all(e["action"] == "skill" for e in ordered[1:-1]), "not a skill request")
    require([e["serial"] for e in ordered[1:]] == projected, "wrong projected request")


def java_frames(args, scratch, report):
    command = scratch / "commands.bin"
    output = scratch / "states.bin"
    with command.open("xb") as target:
        target.write(struct.pack("<QQ", *report["uids"]))
        for pair in report["frames"]:
            target.write(struct.pack("<II", *pair))
    cp = os.pathsep.join([str(args.classes), str(args.jar)])
    subprocess.run([str(args.java), "-cp", cp, "PracticeRecordingOracle", str(command), str(output)],
                   check=True, timeout=30, stdout=subprocess.PIPE)
    count = len(report["frames"])
    require(output.stat().st_size == SIZE * count, "truncated Java history")
    with output.open("rb") as stream:
        for tick in range(1, count + 1):
            raw = stream.read(SIZE)
            require(decode(raw)["tick"] == tick, "Java frame order changed")
            yield raw


def verify(args, api, scratch, report):
    played = duel(api, report)
    expected = report["sha256_by_tick"]
    require(played["sha256_by_tick"] == expected and played["last"] == report["last"], "C++ replay mismatch")
    digest = sha256()
    history = java_frames(args, scratch, report)
    for block, fingerprint in zip(history, expected, strict=True):
        require(sha256(block).hexdigest() == fingerprint, "Java and C++ disagreed")
        digest.update(block)
    return digest.hexdigest()


def trace(args, api, role, page, choices, directory):
    config = directory / "selection.json"
    profile = dict(uids=[3000 + role, 7000 + page], class_type=role, page=page)
    config.write_bytes(json.dumps(profile).encode("utf-8"))
    report = convert(SimpleNamespace(input=args.trace, ticks=None, library=args.library,
                                     feedback=args.feedback, profile=config, catalog=args.catalog,
                                     input_sha256=args.input_sha256, catalog_sha256=args.catalog_sha256))
    require(report["uids"] == profile["uids"] and not report["formal_acceptance"], "wrong seats or authority")
    expected = tuple(choices) + (None,) * (16 - len(choices))
    require(tuple(report["controller_bindings"]) == expected, "wrong class page")
    check_edges(report, choices)
    digest = verify(args, api, directory, report)
    return dict(class_type=role, page=page, enabled=len(choices), empty=16 - len(choices),
                unbound=report["unbound_rejections"], frames=len(report["frames"]),
                states_sha256=digest, casts=report["last"]["counts"]["casts"])


def all_pages(args):
    catalog = read(args.catalog, 128 << 10, args.catalog_sha256)
    groups = catalog_entries(catalog)
    if args.trace.is_symlink() or not args.trace.is_file() or args.trace.stat().st_size > 8 << 20:
        raise ValueError("invalid reference input")
    before = sha256(args.trace.read_bytes()).hexdigest()
    args.input_sha256 = before
    api = bind(args.library)
    result = []
    for role, keys in enumerate(groups, 1):
        for offset in range(0, len(keys), 16):
            with TemporaryDirectory() as scratch:
                page = 1 + offset // 16
                result.append(trace(args, api, role, page, keys[offset:offset + 16], Path(scratch)))
    require(args.trace.stat().st_size <= 8 << 20, "trace grew during reading")
    require(before == sha256(args.trace.read_bytes()).hexdigest(), "source trace changed")
    return dict(scope="offline dual-implementation exercise", classes=len(groups), pages=len(result),
                bindings=sum(r["enabled"] for r in result), empty=sum(r["empty"] for r in result),
                ticks=sum(r["frames"] for r in result), java_processes=len(result),
                trace_sha256=before, catalog_sha256=args.catalog_sha256, rows=result,
                formal_acceptance=False, hardware=False, verifies_online_skills=False)


def main():
    parser = argparse.ArgumentParser(description="Replay the SDL2 virtual reference cycle on each class page")
    for name in ("catalog", "trace", "java", "classes", "jar", "library"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--catalog-sha256", required=True)
    parser.add_argument("--feedback", type=Path)
    args = parser.parse_args()
    print(json.dumps(all_pages(args), sort_keys=True))


if __name__ == "__main__":
    main()
