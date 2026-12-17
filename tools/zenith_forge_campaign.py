"""【模块职责】分批实跑十万条装备强化链，逐次回读真实隔离事务，并与同目标成功率的无保底对照比较。
【上游入口与下游输出】命令行分段生成独立批次；汇总模式重读每笔抽样和收支，拒绝缺批、重复、混版或截断。
【线程模型与不变量】每批一台 JVM、一份新造空库；不接收存档或运行中服务。只在新目录生成结果。
【安全修改指南（供人类与轻量 AI 阅读）】种子、样本量和分位规则在抽样前固定；中断从首个缺批继续，不能挑选好结果。
"""

import argparse
import collections
import csv
import io
import json
import os
import random
import shutil
import tempfile
import zipfile
from pathlib import Path

import zenith_enhance_parity as parity
from zenith_enhance_parity import OWNERS, require, sha, write_json

BATCHES = 100
INITIAL_SEED = 16_366_210
CONTROL_SEED = 99_058_310
PART_LIMIT = 8 * 1024 * 1024
MEMBERS = ("profiles.tsv", "attempts.tsv", "service.json", "input.json", "maxima.csv")


def run_material(args, work):
    cp = parity.prepare(args, work)
    identity = json.loads((work / "inputs.json").read_bytes())
    identity["campaign"] = sha(Path(__file__))
    identity["display"] = sha(work / "display.tsv")
    classes = sorted((work / "classes").rglob("*.class"))
    drivers = sorted((args.server_repo / "app/lib").glob("*.jar"))
    require(classes and drivers, "no compiled witness or driver")
    identity["classes"] = {p.relative_to(work).as_posix(): sha(p) for p in classes}
    identity["libraries"] = {p.name: sha(p) for p in drivers}
    return cp, identity


def control(generator, levels):
    """Independent uncapped geometric process, one target per rank. No data from observed streaks."""
    record = 0
    for level in levels:
        target = level["target"]
        require(0 < target <= 1, "invalid target")
        losses = 0
        while generator.random() >= target:
            losses += 1
        record = max(record, losses)
    return record


def measured_maxima(path):
    records = [0] * OWNERS
    for row in parity.columns(path):
        position = int(row[0]) - 1000
        require(0 <= position < OWNERS, "owner outside batch")
        records[position] = max(records[position], int(row[5]))
    return records


def validate(directory, number, identity):
    material = json.loads((directory / "input.json").read_bytes())
    require(material == identity, "input digest mismatch")
    result = json.loads((directory / "service.json").read_bytes())
    require(result["seed"] == INITIAL_SEED + number, "batch seed")
    records, data = parity.profiles(directory)
    attempts = directory / "attempts.tsv"
    parity.transactions(attempts, records, result)
    require(result["checks"] > result["draws"] * 7, "transaction coverage")
    generator = random.Random(CONTROL_SEED + number)
    real = measured_maxima(attempts)
    plain = [control(generator, data["levels"]) for _ in real]
    table = io.StringIO()
    writer = csv.writer(table, lineterminator="\n")
    writer.writerow(("batch", "owner", "observed", "control"))
    for i, pair in enumerate(zip(real, plain, strict=True)):
        writer.writerow((number, 1000 + i, *pair))
    return table.getvalue().encode("ascii"), real, plain, result


def part_path(output, number):
    require(0 <= number < BATCHES, "batch out of range")
    return output / f"batch-{number:03d}.zip"


def read_batch(path, work, number, identity):
    with tempfile.TemporaryDirectory(prefix="replay-", dir=work) as empty:
        root = Path(empty)
        with zipfile.ZipFile(path) as bundle:
            require(tuple(bundle.namelist()) == MEMBERS, "unexpected batch members")
            for name in MEMBERS:
                require(bundle.getinfo(name).file_size <= PART_LIMIT, "oversize batch")
                (root / name).write_bytes(bundle.read(name))
        values, real, control_group, result = validate(root, number, identity)
        require((root / "maxima.csv").read_bytes() == values, "maximum streak mismatch")
        return real, control_group, result


def store_batch(path, work, number, identity, directory):
    values, real, control_group, result = validate(directory, number, identity)
    (directory / "maxima.csv").write_bytes(values)
    temporary = directory / "finished.zip"
    with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name in MEMBERS:
            bundle.write(directory / name, name)
    check = read_batch(temporary, work, number, identity)
    require(check == (real, control_group, result), "archived batch changed")
    os.link(temporary, path)
    return result


def collect(output, work, cp, identity, number):
    path = part_path(output, number)
    require(not path.exists(), "batch already present; specify the first missing number")
    require(shutil.disk_usage(work).free >= 768 * (1 << 20), "insufficient free space")
    with tempfile.TemporaryDirectory(prefix="chain-", dir=work) as empty:
        directory = Path(empty)
        write_json(directory / "input.json", identity)
        service = parity.run_java(cp, "ZenithForgeRun", directory, INITIAL_SEED + number, OWNERS)
        write_json(directory / "service.json", service)
        result = store_batch(path, work, number, identity, directory)
    print(number, sha(path), result["draws"], result["completed"], flush=True)


def distribution(values):
    counts = collections.Counter(values)
    return dict(histogram=dict(sorted(counts.items())), p99=parity.percent99(values),
                minimum=min(values), maximum=max(values))


def summarize(output, work, identity):
    expected = [part_path(output, n) for n in range(BATCHES)]
    require(set(output.glob("batch-*.zip")) == set(expected), "expected exactly 100 different batches")
    measured, comparison, services = [], [], []
    batches = {}
    for number, path in enumerate(expected):
        before = sha(path)
        real, plain, result = read_batch(path, work, number, identity)
        require(sha(path) == before, "batch changed during verification")
        batches[path.name] = before
        measured.extend(real)
        comparison.extend(plain)
        services.append(result)
    require(len(measured) == len(comparison) == 100_000, "sample size")
    actual = distribution(measured)
    baseline = distribution(comparison)
    shrink = 1 - actual["p99"] / baseline["p99"]
    finished = sum(s["completed"] for s in services)
    attempts = sum(s["draws"] for s in services)
    complete = finished == len(measured)
    reduction = actual["p99"] * 100 <= baseline["p99"] * 40
    report = dict(criterion="GV-65", observed=actual, geometric=baseline, inputs=identity,
                  checks=sum(s["checks"] for s in services), draws=attempts, completed=finished,
                  missing=len(measured) - finished, p99_reduction=shrink, batches=batches,
                  isolated_sqlite=True, native_game_observed=False, passed=complete and reduction)
    write_json(output / "campaign.json", report)
    require(report["passed"], "chain lost or P99 reduction below 60%")
    print(finished, attempts, actual["p99"], baseline["p99"], shrink)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", required=True, type=Path)
    parser.add_argument("--server-jar", required=True, type=Path)
    parser.add_argument("--lua", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--range", type=int, nargs=2, metavar=("START", "STOP"))
    group.add_argument("--summarize", action="store_true")
    args = parser.parse_args(argv)
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="witness-", dir=root) as empty:
        work = Path(empty)
        cp, identity = run_material(args, work)
        if args.summarize:
            summarize(root, work, identity)
            return
        start, stop = args.range
        require(0 <= start < stop <= BATCHES, "invalid half-open range")
        for number in range(start, stop):
            require(sha(args.server_jar) == identity["server.jar"], "JAR changed between batches")
            collect(root, work, cp, identity, number)


if __name__ == "__main__":
    main()
