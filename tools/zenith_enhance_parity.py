"""【模块职责】核对逐件强化价格、充能通知及未取整 PRD，独立重算每一步扣款与保底分布。
【上游入口与下游输出】verify-overlay-parity.py --zenith-enhance；输出原始 TSV/CSV、对照统计和源文件摘要。
【线程模型与不变量】串行执行独立 Java 进程，每轮一份新造空库，不接受玩家数据库；每条链使用新装备。
【安全修改指南（供人类与轻量 AI 阅读）】综合概率不等于首发概率。模拟和事务分开统计，不能替代客户端实机验收。
"""

import argparse
import csv
import hashlib
import json
import math
import os
import statistics
import subprocess
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
FIXTURES = "server-source/src/test/java/org/jfzr/economy/zenith"
PREFIX = "org.jfzr.economy.zenith."
SEEDS = (734011, 734023, 734051)
OWNERS = 1000


def require(test, cause):
    if not test:
        raise ValueError(cause)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, allow_nan=False, sort_keys=True, indent=2)
        stream.write("\n")


def execute(args, log):
    with log.open("xb") as stdout, log.with_suffix(".err").open("xb") as stderr:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, check=False)
    require(result.returncode == 0, f"{log.name}: exit {result.returncode}, see {log.with_suffix('.err')}")


def prepare(args, target):
    classes = target / "classes"
    classes.mkdir()
    tools = [args.server_repo / FIXTURES / (name + ".java")
             for name in ("LedgerFixture", "ZenithPrdOracle", "ZenithForgeRun")]
    jar = args.server_jar.resolve(strict=True)
    driver = args.server_repo / "app/lib/*"
    classpath = os.pathsep.join(map(str, (jar, driver.resolve())))
    compile_args = ["javac", "-J-Xmx512m", "--release", "21", "-encoding", "UTF-8",
                    "-cp", classpath, "-d", str(classes)]
    execute(compile_args + tools, target / "compile.log")
    script = BASE / "tools/zenith_enhance_rows.lua"
    formula = BASE / "Resource/Common/Script/Formula/Enhance.lua"
    execute([args.lua, "-v"], target / "version.log")
    banner = (target / "version.log").read_bytes() + (target / "version.err").read_bytes()
    require(b"Lua 5.1." in banner, "a Lua 5.1 interpreter is required")
    execute([args.lua, script, formula], target / "display.tsv")
    files = [jar, *tools, script, formula, Path(__file__)]
    write_json(target / "inputs.json", {path.name: sha(path) for path in files})
    return str(classes) + os.pathsep + classpath


def run_java(cp, name, directory, *arguments):
    path = directory / (name + ".log")
    with tempfile.TemporaryDirectory(prefix="forge-", dir=directory) as empty:
        cmd = ["java", "-Xms64m", "-Xmx512m", "-ea", "-Djava.io.tmpdir=" + empty,
               "-cp", cp, PREFIX + name]
        execute(cmd + list(map(str, arguments)) + [directory], path)
    return json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])


def columns(path):
    with path.open(encoding="utf-8") as stream:
        yield from csv.reader(stream, delimiter="\t")


def compare_state(java, lua, position):
    expected = divmod(position, 19)
    require(len(java) == 9 and len(lua) == 7, "profile field count")
    require(tuple(map(int, java[:2])) == expected and java[:2] == lua[:2], f"profile index {expected}")
    probability = float(java[2])
    charge = float(lua[3])
    require(0 < probability <= 1 and 0 <= charge <= 1, "invalid state")
    error = abs(probability - float(lua[2]))
    require(error <= 1e-14 and int(java[3]) == math.floor(10000 * charge + 0.5), "quote mismatch")
    require(java[4:7] == lua[4:7], "legacy / price / integer odds drift")
    cap = int(java[8])
    require(1 <= cap <= 18, "unsupported profile cap")
    if expected[1] >= cap - 1:
        require(probability == 1 and charge == 1 and int(java[4]) == 10000, "missing guarantee")
    else:
        require(abs(charge - expected[1] / (cap - 1)) < 1e-14, "charge drift")
    return error


def analyze(level, rows):
    target = float(rows[0][7])
    cap = int(rows[0][8])
    losses = [1.0]
    for index in range(1, cap):
        losses.append(losses[-1] * (1 - float(rows[index - 1][2])))
    mean = math.fsum(losses)
    variance = math.fsum((2 * i + 1) * chance for i, chance in enumerate(losses)) - mean * mean
    require(abs(mean - 1 / target) < 1e-14, f"bad first moment at +{level + 1}")
    reduction = None
    if target < 1:
        reduction = 1 - variance * target * target / (1 - target)
    if 7 <= level <= 11:
        require(reduction >= 0.65, f"loss variance at +{level + 1}")
    return dict(upgrade=level + 1, target=target, first=float(rows[0][2]), attempts=mean,
                cap=cap, variance=variance, reduction=reduction)


def profiles(directory):
    rows = list(columns(directory / "profiles.tsv"))
    shown = columns(directory.parent / "display.tsv")
    require(len(rows) == 15 * 19, "profile count")
    errors = [compare_state(a, b, pos) for pos, (a, b) in enumerate(zip(rows, shown, strict=True))]
    stats = [analyze(level, rows[level * 19:level * 19 + 19]) for level in range(15)]
    return rows, dict(max_error=max(errors), display_states=len(rows), levels=stats)


def transactions(path, rows, result):
    owner, level, misses = 1000, 0, 0
    gold, stones, draws = 1_000_000, 99, 0
    streaks, guarantees = 0, 0
    costs = []
    for row in columns(path):
        require(list(map(int, row[:3])) == [owner, level, misses], f"unexpected state at {draws}")
        state = rows[level * 19 + misses]
        draw = float(row[3])
        require(0 <= draw < 1 and misses < int(state[8]), "draw outside profile")
        success = draw < float(state[2])
        misses += 1
        if success:
            level += 1
            misses = 0
        else:
            streaks += int(misses > 10)
            guarantees += int(float(rows[level * 19 + misses][2]) == 1)
        draws += 1
        stones -= 1
        gold -= int(state[6])
        require(list(map(int, row[4:])) == [level, misses, gold, stones], f"debit or level drift at {draws}")
        if level == 15:
            costs.append(1_000_000 - gold)
            owner, level, gold, stones = owner + 1, 0, 1_000_000, 99
    require(len(costs) == result["completed"] == result["owners"] == OWNERS, "owner count")
    require(level == misses == 0, "incomplete final owner")
    require(result["draws"] == draws and result["long_streaks"] == streaks > 0, "missing 11+ pity state")
    require(result["guarantees"] == guarantees > 0, "guaranteed quote count")
    return dict(minimum=min(costs), median=statistics.median(costs), maximum=max(costs))


def percent99(values):
    return sorted(values)[math.ceil(0.99 * len(values)) - 1]


def simulations(directory, summary, levels):
    maxima = []
    reference = []
    with (directory / "chains.csv").open(encoding="utf-8") as stream:
        rows = csv.reader(stream)
        require(len(next(rows)) == 33, "simulator header")
        for row in rows:
            losses = list(map(int, row[3::2]))
            control = list(map(int, row[4::2]))
            require(len(losses) == len(control) == 15 and min(control) >= 0, "negative or incomplete baseline")
            require(all(0 <= count < item["cap"] for count, item in zip(losses, levels)), "outlived guarantee")
            maxima.append(max(losses))
            reference.append(max(control))
            require([maxima[-1], reference[-1]] == list(map(int, row[1:3])), "inconsistent chain")
    require(len(maxima) == summary["paths"] == 100000, "simulator count")
    left, right = percent99(maxima), percent99(reference)
    require((left, right) == (summary["p99Prd"], summary["p99Geometric"]), "p99 mismatch")
    require(right > 0 and 1 - left / right >= 0.60, "tail target")
    require(summary["solves"] == 10000 and summary["rejected"] == 108, "root coverage")
    require(max(summary["maxBinary"], summary["maxDecimal"]) < 1e-14, "solver error")


def exercise(target, cp, seed):
    directory = target / str(seed)
    directory.mkdir()
    actual = run_java(cp, "ZenithForgeRun", directory, seed, OWNERS)
    rows, report = profiles(directory)
    actual["cost"] = transactions(directory / "attempts.tsv", rows, actual)
    simulated = run_java(cp, "ZenithPrdOracle", directory, seed)
    require(simulated["seed"] == actual["seed"] == seed, "seed mismatch")
    simulations(directory, simulated, report["levels"])
    files = {item.name: sha(item) for item in directory.iterdir() if item.is_file()}
    report.update(service=actual, simulation=simulated, outputs=files)
    write_json(directory / "receipt.json", report)
    return report


def command(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", required=True, type=Path)
    parser.add_argument("--server-jar", required=True, type=Path)
    parser.add_argument("--lua", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    target = args.output.resolve()
    target.mkdir(parents=True, exist_ok=False)
    cp = prepare(args, target)
    records = [exercise(target, cp, seed) for seed in SEEDS]
    require(all(record["levels"] == records[0]["levels"] for record in records), "profile drift across JVMs")
    report = dict(service="isolated SQLite (synthetic)", simulation="non-persistent Monte Carlo",
                  native_game_observed=False, records=records)
    write_json(target / "verification.json", report)
    print(json.dumps([record["service"] for record in records], sort_keys=True))
