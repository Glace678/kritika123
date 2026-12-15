# 【模块职责】独立重编双人练习室、按小端原始字节和 SHA-256 核验 1000 帧、两万次修正及三进程计时。
# 【上游入口与下游输出】指定服务端源码根、新的外置工作目录；输出计时、各后端帧哈希、种子、原始状态和来源。
# 【线程模型与不变量】串行启动各后端，不把 Java 预热后时间替代冷进程；缺失后端会报告未满足而非跳过成功。
# 【安全修改指南（供人类与轻量 AI 阅读）】改变输入分布先记录原对照，不能删掉故意漏帧、旧版标量或非法时间测试。
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

from arena_inputs import OWNERS, correction, save
from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, distribution, invoke, sha, windows, write
from zenith_physics import bind
from zenith_physics_duel import BACKENDS, SIZE, configure, controls, decode, duel


def require(condition, message):
    if not condition:
        raise ValueError(message)


def java_files(server):
    source = server / "server-source/src"
    package = "java/org/jfzr/pvp/arena"
    code = [source / "main" / package / (name + ".java") for name in ("DuelFrame", "DuelMotion", "DuelTimeline")]
    return [*code, source / "test" / package / "DuelReplay.java"]


def inputs(server):
    paths = [*java_files(server), *(ENGINE.glob("*")), *(ROOT / "zenith/physics").glob("*.hpp")]
    paths += [TESTS / name for name in ("arena_check.cpp", "arena_check.py", "arena_inputs.py", "verify.py")]
    paths += [ROOT / "tools" / name for name in ("zenith_physics.py", "zenith_physics_duel.py")]
    return {str(path): sha(path) for path in paths if path.is_file()}


def compile_room(output, server):
    library = output / "libkritika_physics_next.so"
    invoke(output, ["make", "-j1", "-C", ENGINE, f"OUT={output}", library], "room-build")
    link = ["-I", ENGINE, TESTS / "arena_check.cpp", "-L", output, "-lkritika_physics_next"]
    invoke(output, ["g++", *FLAGS, *STRICT, *link, "-Wl,-rpath,$ORIGIN", "-o", output / "room"], "test-build")
    compiler = ["javac", "-J-Xmx512m", "-J-Djava.io.tmpdir=" + str(output / "tmp")]
    classes = output / "classes"
    classes.mkdir()
    options = ["--release", "21", "-Xlint:all", "-Werror", "-encoding", "UTF-8", "-d", classes]
    invoke(output, [*compiler, *options, *java_files(server)], "server-build")
    invoke(output, ["java", "-Xmx512m", "-version"], "server-version")
    invoke(output, ["g++", "--version"], "native-version")
    return library


def verify_modes(output, library):
    native = bind(library).library
    configure(native)
    mask = native.kpu_duel_backends()
    code = invoke(output, ["objdump", "-Cd", library], "machine-code")
    require(not re.search(r"\bv(?:f[n]?m(?:add|sub))", code), "unexpected fused multiply-add")
    signatures = {"integrateSse": ("mulpd", "addpd"), "integrateAvx": ("vmulpd", "vaddpd", "vpermpd")}
    for mode, (func, mnemonics) in enumerate(signatures.items(), 1):
        if mask & (1 << mode):
            blocks = [s for s in code.split("\n\n") if func in s.split("\n")[0] and "@plt" not in s.split("\n")[0]]
            require(any(all(ins in block for ins in mnemonics) for block in blocks), "missing " + func)
    fallback = output / "libarena_scalar.so"
    command = ["g++", *FLAGS, *STRICT, "-DZENITH_FORCE_SCALAR", "-fno-tree-vectorize", "-fPIC", "-shared"]
    invoke(output, [*command, ENGINE / "zenith_bridge.cpp", ENGINE / "zenith_arena.cpp", "-o", fallback],
           "low-end-build")
    scalar = bind(fallback)
    configure(scalar.library)
    require(scalar.library.kpu_duel_backends() == 1, "non-scalar fallback")
    for mode in (1, 2):
        require(not scalar.library.kpu_duel_create(*OWNERS, mode), "silent unsupported fallback")
    return mask, scalar


def timings(path):
    items = [int(n) for n in path.read_text(encoding="utf-8").split()]
    pid, samples = items[0], items[1:]
    ordered = sorted(samples)
    require(len(samples) == 1000 and ordered[0] > 0, "incomplete timing series")
    percentiles = {str(p): ordered[(len(samples) * p - 1) // 100] for p in (50, 95, 99, 100)}
    return dict(pid=pid, samples_ns=samples, percentiles_ns=percentiles)


def launch(output, mode, run, source):
    tag = f"{mode}-{run}"
    states = output / (tag + ".bin")
    times = output / (tag + ".ns")
    if mode == "java":
        vm = ["java", "-Xmx512m", "-Djava.io.tmpdir=" + str(output / "tmp"), "-cp", output / "classes"]
        args = [*vm, "org.jfzr.pvp.arena.DuelReplay", source, states, times]
    else:
        args = [output / "room", source, states, times, BACKENDS.index(mode)]
    invoke(output, args, tag)
    require(states.stat().st_size == 21000 * SIZE, "missing state")
    record = timings(times)
    record["sha256"] = sha(states)
    return record, states


def compare(output, modes, source):
    samples = {}
    frame_hashes = {}
    reference = None
    for mode in modes:
        samples[mode] = []
        for run in range(1, 4):
            record, path = launch(output, mode, run, source)
            samples[mode].append(record)
            data = path.read_bytes()
            if reference is None:
                reference = data
            require(data == reference, f"byte mismatch in {mode} process {run}")
            hashes = [hashlib.sha256(data[i:i + SIZE]).hexdigest() for i in range(0, 1000 * SIZE, SIZE)]
            require(hashes == frame_hashes.setdefault(mode, hashes), "per-process hash drift")
    require(all(h == frame_hashes["scalar"] for h in frame_hashes.values()), "per-tick hash drift")
    require(len(set(frame_hashes["scalar"])) == 1000, "frozen or duplicate timeline")
    write(output / "timings.json", samples)
    write(output / "frames.json", frame_hashes)
    return reference, {mode: distribution(runs) for mode, runs in samples.items()}, frame_hashes["scalar"]


def restored(data, offset):
    return decode(data[SIZE * offset:SIZE * (offset + 1)])


def property_run(data, freeze):
    seeds = range(10001, 20001) if freeze else range(1, 10001)
    errors = dict(nonfinite=0, uid_drift=0, positive_cycles=0, rollback_divergence=0, assertions_failed=0)
    for seed in seeds:
        state = restored(data, seed + 999)
        actors = state["actors"]
        counts = state["counts"]
        errors["uid_drift"] += [actor["uid"] for actor in actors] != OWNERS
        for actor in actors:
            components = actor["position"] + actor["velocity"]
            errors["nonfinite"] += not all(math.isfinite(x) for x in components)
            fields = actor["fields"]
            errors["positive_cycles"] += fields["hp"] > 10000 or fields["mp"] > 100 or fields["gauge"] > 28
            errors["assertions_failed"] += fields["loss"] > 3500
        expected = (1, 1, 8, 0) if freeze else (1, 0, 0, 1)
        observed = tuple(counts[key] for key in ("casts", "scores", "stops", "evades"))
        errors["assertions_failed"] += state["tick"] != 44 or expected != observed
        expected_hp = 19400 if freeze else 20000
        errors["assertions_failed"] += sum(actor["fields"]["hp"] for actor in actors) != expected_hp
    # 子进程要求逐个种子、两次重演、全部 32 槽等值，首差即异常退出；没有经济账本。
    return dict(runs=len(seeds), seeds=list(seeds), errors=errors, history_slots_per_case=32, replay_passes=2,
                positive_cycle_scope="practice_hp_mp_burst_bounds_only", lost_input_negative_controls=len(seeds))


def boundaries(api, frames, hashes):
    result = duel(api, dict(uids=OWNERS, frames=frames))
    require(result["sha256_by_tick"] == hashes, "forced scalar drift")
    observed = []
    for rtt in (0, 299, 300, 2000):
        sample = [[0, 0]] * 18 + [[2, 1]] * 16 + [[controls(-1, 0, 1, rtt, 0), 1]]
        last = duel(api, dict(uids=OWNERS, frames=sample))["last"]
        lag = last["actors"][0]["fields"]["lag"]
        observed.append((lag, last["counts"]["scores"]))
    require(observed == [(0, 0), (8, 0), (9, 1), (9, 1)], "150 ms boundary drift")
    trace = correction(1, False)
    before = duel(api, dict(uids=OWNERS, frames=trace))
    word = trace[34][1]
    trace[34][1] = 0
    missing = duel(api, dict(uids=OWNERS, frames=trace))
    require(before != missing, "absent defense was invisible")
    revision = dict(after=44, tick=35, uid=OWNERS[1], input=word)
    replay = duel(api, dict(uids=OWNERS, frames=trace, corrections=[revision]))
    require(replay == before, "command correction drift")
    return dict(moving_contact=observed, deferred_defense_replay=replay["last"]["counts"])


def check(output, server):
    sources = inputs(server)
    write(output / "provenance.json", sources)
    library = compile_room(output, server)
    mask, scalar = verify_modes(output, library)
    modes = [name for k, name in enumerate(BACKENDS) if mask & (1 << k)] + ["java"]
    source = output / "input.bin"
    frames = save(source)
    write(output / "practice.json", dict(uids=OWNERS, frames=frames))
    raw, costs, hashes = compare(output, modes, source)
    properties = {"rewind": property_run(raw, False), "freeze": property_run(raw, True)}
    write(output / "properties.json", properties)
    require(all(not any(item["errors"].values()) for item in properties.values()), "bad properties")
    boundary = boundaries(scalar, frames, hashes)
    stats = restored(raw, 999)["counts"]
    require(all(value > 0 for value in stats.values()), "untested branch")
    peak = max(actor["fields"]["loss"] for i in range(1000) for actor in restored(raw, i)["actors"])
    require(peak == 3500, "missing combo cap or exceeded")
    receipt = dict(
        backends=modes, flags=STRICT, modes_mask=mask, low_end_scalar_1000=True, backend_state_comparisons=21000,
        timeline_sha256=hashlib.sha256(raw[:1000 * SIZE]).hexdigest(), last_sha256=hashes[-1],
        all_states_sha256=hashlib.sha256(raw).hexdigest(), input_sha256=sha(source), library_sha256=sha(library),
        counts=stats, peak_combo_loss=peak, boundary=boundary, timing_ns=costs, pe32=windows(output),
        scope="two_seat_local_practice_no_real_session_or_profession", sources_unchanged=sources == inputs(server),
        proof={name: sha(output / (name + ".json")) for name in ("frames", "properties", "timings")},
    )
    receipt["exit"] = int(mask != 7 or not receipt["sources_unchanged"])
    write(output / "receipt.json", receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--server", type=Path, required=True)
    options = parser.parse_args()
    output = options.output.resolve()
    server = options.server.resolve()
    require(not output.is_relative_to(ROOT) and not output.is_relative_to(server), "use external output")
    output.mkdir(parents=True)
    (output / "tmp").mkdir()
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    result = check(output, server)
    print(json.dumps(result, allow_nan=False))
    return result["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
