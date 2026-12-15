# 【模块职责】完整验证练习室的 600 帧滚动记录、终局 300 帧捕获、十进程复演和实际跨端字节对账。
# 【上游入口与下游输出】提交 verify.py 新冷编目录及服务端源码路径，自有虚拟席位运行，保存原样本与哈希。
# 【线程模型与不变量】一次只起一个独立进程；并发读试验在受测进程内，两读一写，完整保留忙碌次数。
# 【安全修改指南（供人类与轻量 AI 阅读）】不处理真实存档或网络包。双人练习没有暴击、韧性或掉落，不能视为整门通过。
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import time

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from arena_check import java_files
from arena_inputs import OWNERS, full_trace
from fabric_check import executable
from measure import timing
import replay_controls as controls
from zenith_physics import bind
from zenith_physics_capture import require
from zenith_physics_duel import BACKENDS, SIZE, configure, decode
from zenith_physics_replay import Byte, arm, describe, play, setup


def launch(native, cases, mode, destination):
    configure(native)
    setup(native)
    result = dict(pid=os.getpid(), mode=BACKENDS[mode], files={})
    for name, source in cases.items():
        raw = source.read_bytes()
        info, packed = play(native, raw, mode)
        file = destination / (name + ".bin")
        with file.open("xb") as target:
            target.write(packed)
        item = dict(clip=info, sha256=sha(file))
        result["files"][name] = item
    return result


def independent(output, library, modes, reference):
    reports = []
    passed = {"recent": 0, "decision": 0}
    compared = {"recent": 0, "decision": 0}
    for index in range(10):
        selected = modes[index % len(modes)]
        work = output / f"reader-{index}"
        cmd = [
            sys.executable, "-B", TESTS / "replay_check.py", "--read", selected, "--library", library,
            "--output", work,
        ]
        record = json.loads(invoke(output, cmd, work.name))
        require(record["files"].keys() == passed.keys(), "missing playback output")
        for name, row in record["files"].items():
            raw = (work / (name + ".bin")).read_bytes()
            info = row["clip"]
            expected = reference[(info["first"] - 1) * SIZE:info["last"] * SIZE]
            require(raw == expected, f"reader {index} differs from every-byte practice reference")
            passed[name] += 1
            compared[name] += len(raw) // SIZE
        reports.append(record)
    require(len({row["pid"] for row in reports}) == 10, "not 10 independent launches")
    write(output / "readers.json", reports)
    return dict(
        modes=[row["mode"] for row in reports], readers=sha(output / "readers.json"),
        recent_equal=passed["recent"], decision_equal=passed["decision"],
        recent_frames=compared["recent"], decision_frames=compared["decision"],
    )


def java(output, server, frames, reference):
    data = output / "practice.bin"
    with data.open("xb") as target:
        target.write(struct.pack("<2Q", *OWNERS))
        for a, b in frames:
            target.write(struct.pack("<2I", a, b))
    classes = output / "classes"
    classes.mkdir()
    compiler = ["javac", "-J-Xmx512m", "--release", "21", "-Xlint:all", "-Werror", "-encoding", "UTF-8"]
    sources = [*java_files(server)[:3], TESTS / "PracticeRecordingOracle.java"]
    invoke(output, [*compiler, "-d", classes, *sources], "java-build")
    target = output / "java.bin"
    args = ["java", "-Xmx512m", "-cp", classes, "PracticeRecordingOracle", data, target]
    count = int(invoke(output, args, "java-run"))
    require(count == len(frames) and target.read_bytes() == reference, "Java or native trajectory differs")
    return dict(frames=count, states=sha(target), inputs=sha(data), source=[sha(file) for file in sources])


def stress(output, library):
    target = output / "concurrent"
    command = [
        "g++", *FLAGS, *STRICT, "-pthread", "-I", ENGINE, TESTS / "replay_check.cpp", library, "-o", target,
    ]
    invoke(output, command, "thread-build")
    report = json.loads(invoke(output, [target], "thread-run"))
    require(report["stable"] == 48 and report["accepted"] + report["busy"] == 4608, "read coverage")
    return report


def record_cost(native, mode):
    room = native.kpu_duel_create(*OWNERS, mode)
    require(room, "cannot create timed room")
    samples = []
    digest = hashlib.sha256()
    state = (Byte * SIZE)()
    try:
        arm(native, room)
        for tick, pair in enumerate(full_trace(), 1):
            start = time.perf_counter_ns()
            status = native.kpu_duel_step(room, *pair)
            samples.append(time.perf_counter_ns() - start)
            require(status == 1, "timed advancement failed")
            require(native.kpu_duel_history(room, tick, state, SIZE) == SIZE, "timed snapshot absent")
            digest.update(bytes(state))
    finally:
        native.kpu_duel_release(room)
    return dict(**timing(samples), sha256=digest.hexdigest())


def play_cost(native, mode, clip):
    raw = clip.read_bytes()
    source = (Byte * len(raw)).from_buffer_copy(raw)
    size = 600 * SIZE
    target = (Byte * size)()
    samples = []
    digest = None
    for _ in range(1000):
        start = time.perf_counter_ns()
        wrote = native.kpu_duel_play(source, len(raw), mode, target, size)
        samples.append(time.perf_counter_ns() - start)
        require(wrote == size, "timed playback truncated")
        first = hashlib.sha256(bytes(target)).hexdigest()
        require(digest in (None, first), "repeated playback differs")
        digest = first
    return dict(**timing(samples), sha256=digest)


def measure(native, mode, clip):
    configure(native)
    setup(native)
    return dict(capture=record_cost(native, mode), replay_600=play_cost(native, mode, clip))


def cold(output, library, reference, modes):
    trials = {}
    metrics = {}
    expected = hashlib.sha256(reference[:1000 * SIZE]).hexdigest()
    recent = hashlib.sha256(reference[-600 * SIZE:]).hexdigest()
    for mode in modes:
        records = []
        for index in range(1, 4):
            command = [
                sys.executable, "-B", TESTS / "replay_check.py", "--measure", mode, "--library", library,
                "--output", output,
            ]
            data = json.loads(invoke(output, command, f"timing-{mode}-{index}"))
            require(data["capture"]["sha256"] == expected, "timed capture trajectory differs")
            require(data["replay_600"]["sha256"] == recent, "timed replay trajectory differs")
            records.append(data)
        trials[mode] = records
        metrics[mode] = {key: distribution([row[key] for row in records]) for key in records[0]}
    write(output / "timing.json", trials)
    return dict(wall_ns=metrics, raw=sha(output / "timing.json"))


def exercise(api, output):
    native = api.library
    frames = controls.longer()
    recent, final, reference, edges = controls.boundaries(native, frames)
    require(describe(recent)["ticks"] == 600 and describe(final)["ticks"] == 300, "incomplete clips")
    for key, data in (("recent.dlr", recent), ("decision.dlr", final), ("native.bin", reference)):
        with (output / key).open("xb") as target:
            target.write(data)
    result = dict(
        boundary=edges, recent=describe(recent), decision=describe(final), early=controls.short(api),
        corrections=controls.pathway(api, frames, reference, final),
        controls=controls.rejection(native, recent),
        native=sha(output / "native.bin"), bytes=native.kpu_duel_record_bytes(),
        before=decode(reference[-601 * SIZE:-600 * SIZE])["counts"], after=decode(reference[-SIZE:])["counts"],
    )
    return frames, reference, result


def run(output, server, built):
    sources = provenance()
    java_sources = [sha(file) for file in java_files(server)[:3]]
    library, previous = executable(built, sources)
    api = bind(library)
    frames, reference, result = exercise(api, output)
    mask = api.library.kpu_duel_backends()
    modes = [name for i, name in enumerate(BACKENDS) if mask & (1 << i)]
    result["replay"] = independent(output, library, modes, reference)
    result["java"] = java(output, server, frames, reference)
    result["concurrent"] = stress(output, library)
    result["timed"] = cold(output, library, reference, modes)
    result.update(
        sources=sources, java_source_hashes=java_sources, library=sha(library), build_exit=previous,
        build_receipt=sha(built / "receipt.json"), mode_mask=mask, original_network=False,
        native_game=False, loot=False, toughness=False, criticals=False, real_accounts=False,
    )
    server_stable = java_sources == [sha(file) for file in java_files(server)[:3]]
    result["unchanged"] = sources == provenance() and server_stable
    overlap = result["concurrent"]["mid_update"]
    result["exit"] = int(not result["unchanged"] or mask != 7 or result["bytes"] > 131072 or overlap == 0)
    write(output / "receipt.json", result)
    print(json.dumps(dict(exit=result["exit"], sha256=sha(output / "receipt.json"))))
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    for field in ("output", "server", "cold", "library"):
        parser.add_argument("--" + field, type=Path, required=field == "output")
    parser.add_argument("--read", choices=BACKENDS)
    parser.add_argument("--measure", choices=BACKENDS)
    args = parser.parse_args()
    output = args.output.resolve()
    require(not output.is_relative_to(ROOT), "output inside source")
    if args.read or args.measure:
        native = bind(args.library).library
        selected = BACKENDS.index(args.read or args.measure)
        if args.read:
            output.mkdir()
            cases = {k: output.parent / (k + ".dlr") for k in ("recent", "decision")}
            result = launch(native, cases, selected, output)
        else:
            result = measure(native, selected, output / "recent.dlr")
        print(json.dumps(result, allow_nan=False))
        return 0
    if not args.cold or not args.server:
        parser.error("provide --cold and --server")
    server = args.server.resolve()
    require(not output.is_relative_to(server), "output inside server source")
    output.mkdir(parents=True)
    (output / "tmp").mkdir()
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    return run(output, server, args.cold.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
