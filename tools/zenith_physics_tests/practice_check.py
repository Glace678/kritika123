# 【模块职责】经正式 CLI 录下三场完整训练，修订后跨进程、跨语言复演，核对积分、二次回放与压缩边界。
# 【上游入口与下游输出】接收本地构建库和自建 JAR，全部写入独占新目录。失败对照绝不覆盖已有文件。
# 【线程模型与不变量】每次调用由 CLI 另开 Java 裁判；固定合成输入，独立 70 位十进制估值验算每场。
# 【安全修改指南（供人类与轻量 AI 阅读）】记录损坏、重复、不完整、高熵反例。结果不代表线上客户端或真人。
import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys

from arena_inputs import full_trace
from rating_oracle import verify_series
from zenith_physics_duel import controls
from zenith_practice_tape import LIMIT, TICKS, canonical, pack, require, unpack

TOOLS = Path(__file__).resolve().parents[1]
OWNERS = [(310, 612), (612, 813), (310, 813)]


def seat(draw, x, z, buttons, jitter):
    millis = 80
    if jitter:
        millis = draw.randint(140, 300)
    return controls(x, z, buttons, millis, 30)


def trace(index):
    draw = random.Random(91143 + index)
    original = full_trace()
    frames = []
    for tick in range(TICKS):
        if index == 0 and tick < len(original):
            frames.append(original[tick])
            continue
        x = (tick // 120) % 3 - 1
        z = int((tick % 100) < 30)
        press = int(tick % 42 == 9)
        defend = 2 * int(tick % 97 == 10)
        first = seat(draw, x, z, press, index != 0)
        second = seat(draw, -x, -z, defend, index != 0)
        frames.append([first, second])
    return dict(uids=list(OWNERS[index]), frames=frames)


def jittered(request):
    draw = random.Random(3284)
    changes = []
    for tick in range(1, TICKS - 8):
        if draw.random() >= .05:
            continue
        seat_index = draw.randrange(2)
        pair = request["frames"][tick - 1]
        revised = pair[seat_index]
        pair[seat_index] = 0
        changes.append(dict(after=tick + 9, tick=tick, uid=request["uids"][seat_index], input=revised))
    request["corrections"] = changes


def invoke(args, name, data, prior, *action, reject=False):
    request = args.out / (name + "-in.json")
    with request.open("x", encoding="utf-8") as dest:
        json.dump(data, dest)
    result = args.out / (name + "-out.json")
    cmd = [sys.executable, "-B", TOOLS / "zenith_physics.py", "duel", "--library", args.library]
    cmd.extend(["--judge-jar", args.jar, "--input", request, "--output", result])
    for path in prior:
        cmd.extend(["--prior-tape", path])
    with (args.out / (name + ".log")).open("xb") as log:
        with subprocess.Popen([*cmd, *action], stdout=log, stderr=subprocess.STDOUT) as proc:
            status = proc.wait(timeout=220)
    if reject:
        require(status == 2 and not result.exists(), "refusal did not fail closed: " + name)
        return None
    require(status == 0, "could not run " + name)
    return json.loads(result.read_bytes())


def games(args):
    history = []
    sizes = []
    verdicts = []
    for index in range(3):
        candidate = trace(index)
        if index != 0:
            jittered(candidate)
        name = f"match-{index}"
        path = args.out / (name + ".zdl")
        live = invoke(args, name, candidate, history, "--save-tape", path)
        watched = invoke(args, name + "-watch", {}, history, "--watch-tape", path)
        require(live["sha256_by_tick"] == watched["sha256_by_tick"], "native playback differs")
        require(live["practice"] == watched["practice"], "season changed on replay")
        require(live["last"] == watched["last"], "final state changed")
        require(unpack(path.read_bytes())[0] == canonical(candidate), "late input missing")
        receipt = live["practice"]
        verified = verify_series(receipt["games"])
        require(receipt["tape"]["under_18_kib"] and path.stat().st_size < LIMIT, "ordinary tape too large")
        sizes.append(path.stat().st_size)
        require(receipt["games"][:index] == verdicts, "history reordered")
        verdicts.append(receipt["games"][-1])
        history.append(path)
    return history, dict(sizes=sizes, ratings=verdicts, error=verified)


def refused(args, history):
    broken = args.out / "broken.zdl"
    broken.write_bytes(history[0].read_bytes()[:-4])
    invoke(args, "truncated", {}, [], "--watch-tape", broken, reject=True)
    invoke(args, "duplicate", {}, history, "--watch-tape", history[1], reject=True)
    candidate = trace(0)
    candidate["frames"].pop()
    short = args.out / "short.zdl"
    invoke(args, "unfinished", candidate, [], "--save-tape", short, reject=True)
    require(not short.exists(), "partial tape was installed")
    original = history[0].read_bytes()
    invoke(args, "overwrite", trace(0), [], "--save-tape", history[0], reject=True)
    require(history[0].read_bytes() == original, "existing file changed")
    wrong = args.out / "mismatch.zdl"
    wrong.write_bytes(pack(trace(0), hashlib.sha256(b"different").digest()))
    invoke(args, "diverge", {}, [wrong], "--watch-tape", history[2], reject=True)
    return 5


def outcomes(args):
    evidence = []
    still = controls(0, 0, 0, 80, 20)
    for name in ("draw", "right-wins"):
        inputs = []
        for tick in range(TICKS):
            second = still
            if name == "right-wins" and tick == 9:
                second = controls(0, 0, 1, 80, 20)
            inputs.append([still, second])
        candidate = dict(uids=[120, 112], frames=inputs)
        path = args.out / (name + ".zdl")
        result = invoke(args, name, candidate, [], "--save-tape", path)
        events = result["practice"]["games"]
        first, second = events[0]["players"]
        if name == "draw":
            require(first["hp"] == second["hp"] == 10000, "stationary actors lost health")
            require(first["points"] == second["points"] == 1500., "tie award mismatch")
        else:
            require(first["hp"] < second["hp"], "second seat did not score")
            require(first["points"] < 1500. < second["points"], "second seat did not get credit")
        evidence.append(dict(name=name, maximum_error=verify_series(events), players=events[0]["players"]))
    return evidence


def noisy(args):
    draw = random.Random(912)
    data = trace(0)
    for pair in data["frames"]:
        for slot in (0, 1):
            x = draw.randint(-1, 1)
            z = draw.randint(-1, 1)
            pair[slot] = controls(x, z, draw.randrange(16), draw.randrange(2001), draw.randrange(101))
    path = args.out / "max-entropy.zdl"
    run = invoke(args, "max-entropy", data, [], "--save-tape", path)
    require(unpack(path.read_bytes())[0] == data, "high-entropy inputs lost")
    require(run["practice"]["tape"]["bytes"] == path.stat().st_size, "size drift")
    below = path.stat().st_size < LIMIT
    require(run["practice"]["tape"]["under_18_kib"] == below, "oversized input not reported")
    return run["practice"]["tape"]


def main():
    parser = argparse.ArgumentParser()
    for name in ("library", "jar", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700)
    paths, result = games(args)
    result["refused"] = refused(args, paths)
    result["controls"] = outcomes(args)
    result["entropy_control"] = noisy(args)
    result["ticks_per_match"] = TICKS
    result["scope"] = "local offline only; timing words are simulated"
    with (args.out / "receipt.json").open("x", encoding="utf-8") as dest:
        json.dump(result, dest, allow_nan=False, indent=2)
    print(result["sizes"], result["refused"], result["entropy_control"], result["error"])


if __name__ == "__main__":
    main()
