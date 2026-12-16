# 【模块职责】通过正式 duel 命令核对只影响镜头的时间线、地形夹紧、迟到纠正和时间戳因果性。
# 【上游入口与下游输出】输入本地练习片段、同版物理库、地图和全新输出目录，只保存私有影像状态与摘要。
# 【线程模型与不变量】每个命令均启用独立进程。时间戳为人工确定性曲线，不代表互联网实测。
# 【安全修改指南（供人类与轻量 AI 阅读）】改插值须继续对比无开关轨迹、回滚帧及独立三次多项式。
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

from zenith_position_timeline import Clock, RemotePresentation, hermite, terrain, timeline


def require(ok, label):
    if not ok:
        raise AssertionError(label)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def endpoint_test():
    duration = 1. / 60.
    error = 0.
    for index in range(1025):
        u = index / 1024.
        p = hermite([2.], [-3. / duration], [2.], [-2. / duration], u, duration)[0]
        expected = 2. - 3. * u + 8. * u * u - 5. * u ** 3
        error = max(error, abs(p - expected))
    require(error < 1e-12, "cubic interpolation")
    heights = ([0., 2., 4., 9.], 2, 2, 1., 1.)
    for x, z, expected in ((0., 0., 0.), (.25, .25, 1.5), (.25, .75, 3.5), (.75, .75, 6.), (1., 1., 9.)):
        require(terrain(heights, x, z) == expected, "piecewise planar cell")
    return error


def stamps(count):
    first = 65000.
    rows = []
    for tick in range(count):
        instant = first + tick * (1000. / 60.)
        half = 4. + max(0., 280. - abs(tick % 120 - 54) * 10.)
        rows.append([instant - .5 - 40. - half, instant - .5, instant, instant - 40. + half])
    return dict(first_server_tick_ms=first, timestamps_ms=rows, remote_seat=1)


def clock_test():
    rows = timeline(stamps(256), 256)
    targets = [item["target_tick"] for item in rows]
    require(all(abs(item["offset_ms"] - 40.) < 1e-7 for item in rows), "clock offset")
    require(all(i + 1 >= observed >= max(1., i - 3.501) for i, observed in enumerate(targets)), "time range")
    require(all(a <= b for a, b in zip(targets, targets[1:])), "display time regressed")
    require({25., 75.} <= {state["delay_ms"] for state in rows}, "delay clamp not exercised")
    failures = 0
    for row in ([0, 10, 9, 1], [0, 3, 8, 2], [3, 4, 5, 2], [0, 1, 2, 3000], [0, 1, 2, float("nan")]):
        try:
            Clock().observe(row, 1.)
        except ValueError:
            failures += 1
    require(failures == 5, "invalid timestamp accepted")
    return failures


def ground_test():
    request = stamps(60)
    model = RemotePresentation(request, ([0., 2., 4., 9.], 2, 2, 1., 1.), 60)
    snapshot = {"actors": [{}, {"velocity": [0., 0., 0.]}]}
    clipped = 0
    for tick in range(1, 61):
        points = [[-1., -1., -1.], [.75, -8., .75]]
        result = model.project(tick, snapshot, points)
        require(points[0] == [-1., -1., -1.], "local actor moved")
        error = max(abs(a - b) for a, b in zip(points[1], [.75, 6., .75]))
        require(error < 1e-12, "wrong side of the terrain diagonal")
        clipped += result["clipped"]
    require(clipped == 60, "ground clamp not exercised")
    require(timeline(stamps(37), 37) == model.clock[:37], "future sample affected clock")
    return clipped


def play(args, name, source):
    if not isinstance(source, Path):
        path = args.output / (name + "-input.json")
        with path.open("x", encoding="utf-8") as file:
            json.dump(source, file, allow_nan=False)
        source = path
    output = args.output / (name + ".json")
    command = [sys.executable, "-B", TOOLS / "zenith_physics.py", "duel", "--library", args.library,
               "--map", args.map, "--input", source, "--output", output]
    with (args.output / (name + ".log")).open("xb") as log:
        with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT) as proc:
            require(proc.wait(timeout=180) == 0, "duel command failed: " + name)
    return json.loads(output.read_bytes()), proc.pid


def alter(data):
    request = copy.deepcopy(data)
    corrections = []
    for tick in range(1, len(request["frames"]) - 9, 19):
        pair = request["frames"][tick - 1]
        corrections.append(dict(tick=tick, after=tick + 9, uid=request["uids"][1], input=pair[1]))
        axis = 1
        if pair[1] & 3 == 1:
            axis = 2
        pair[1] = (pair[1] & ~3) | axis
    return request, corrections


def compare(original, shown, changed, repaired):
    require(original["sha256_by_tick"] == shown["sha256_by_tick"], "camera changed simulation")
    require(original["last"] == repaired["last"], "corrected final state")
    require(shown["sha256_by_tick"] == repaired["sha256_by_tick"], "rollback changed simulation")
    require(shown["sha256_by_tick"] != changed["sha256_by_tick"], "ineffective motion control")
    views = [result["camera"] for result in (original, shown, changed, repaired)]
    require(all(v["rejected"] == 0 for v in views), "invalid camera pose")
    require(len({v["terrain_sha256"] for v in views}) == 1, "different map")
    require(views[1]["frames"] == views[3]["frames"], "history was not repaired")
    pairs = list(zip(views[0]["frames"], views[1]["frames"], views[2]["frames"], strict=True))
    adjusted = sum(old["eye"] != new["eye"] for old, new, bad in pairs)
    drift = sum(bad["eye"] != new["eye"] for old, new, bad in pairs)
    require(adjusted > 0 and drift > 0, "correction did not reach displayed camera")
    state = [frame["presentation"] for frame in views[1]["frames"]]
    require(all(item["sampled"][1] >= item["floor"] for item in state), "below surface")
    delays = [item["delay_ms"] for item in state]
    return dict(changed_eye=adjusted, control_drift=drift, corrected_steps=views[3]["corrected_steps"],
                clipped=sum(item["clipped"] for item in state), range_ms=[min(delays), max(delays)])


def main():
    parser = argparse.ArgumentParser()
    for name in ("library", "map", "input", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    baseline = json.loads(args.input.read_bytes())
    require(not baseline.get("corrections") and "presentation" not in baseline["camera"], "original data required")
    precision = endpoint_test()
    refused = clock_test()
    projected = ground_test()
    prior, p1 = play(args, "original", args.input)
    baseline["camera"]["presentation"] = stamps(len(baseline["frames"]))
    direct, p2 = play(args, "presented", baseline)
    negative, updates = alter(baseline)
    wrong, p3 = play(args, "deviation", negative)
    patched, p4 = play(args, "resimulation", dict(negative, corrections=updates))
    summary = compare(prior, direct, wrong, patched)
    summary.update(pids=[p1, p2, p3, p4], hermite_max_error=precision, clock_controls=refused,
                   source_sha256=digest(args.input), map_sha256=digest(args.map),
                   library_sha256=digest(args.library), forced_terrain_controls=projected,
                   ticks=len(baseline["frames"]), revisions=len(updates),
                   scope="Local training camera; synthetic clock")
    with (args.output / "receipt.json").open("x", encoding="utf-8") as target:
        json.dump(summary, target, indent=2, allow_nan=False)
    print(summary)


if __name__ == "__main__":
    main()
