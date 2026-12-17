"""【模块职责】用新的 Java 进程从公开种子重放隔离强化实验，把实测最差连败、消耗与数学上界分开比较。
【上游入口与下游输出】读取完整 campaign.json、原始 100 批只读回执和仓内 Transcript，另写新报告。
【线程模型与不变量】一批一份原始记录；绝不从样本拟合保底概率，理论与实测 P99 不要求强行相等。
【安全修改指南（供人类与轻量 AI 阅读）】必须先由原 campaign --summarize 重跑账本与对照组，不能脱离原始事务交付。
"""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
import random
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import zipfile

import zenith_forge_bounds as bounds
import zenith_forge_campaign as campaign
from zenith_forge_bounds import require


ENTRY = "org.jfzr.economy.zenith.ZenithForgeTranscript"
SOURCE = Path("server-source/src/test/java/org/jfzr/economy/zenith/ZenithForgeTranscript.java")
PIN = "fddac6eba4fe9d6d5c63e4afd64b9c7259152bd2510a15887df4a3f7f5c1c56f"


def compile_checker(server, output):
    source = server / SOURCE
    require(not source.is_symlink() and campaign.sha(source) == PIN, "reviewed Java source required")
    stable = output / source.name
    with stable.open("xb") as target:
        target.write(source.read_bytes())
    require(campaign.sha(stable) == PIN, "Java source changed")
    command = ["javac", "-encoding", "UTF-8", "-proc:none", "-Xlint:all", "-Werror", "-d", str(output)]
    subprocess.run(command + [str(stable)], timeout=90, check=True)
    return ["java", "-ea", "-cp", str(output), ENTRY]


def measured(command, index, profile, steps):
    args = command + [str(index), str(index + 1)]
    body = profile + steps
    raw = subprocess.run(args, input=body, stdout=subprocess.PIPE, timeout=90, check=True).stdout
    result = list(map(int, raw.decode("ascii").split()))
    require(len(result) == 7 and result[:2] == [index, campaign.OWNERS], "invalid batch result")
    return dict(draws=result[2], fee=result[3], max_fee=result[4], longest=result[5], max_stones=result[6])


def read_part(path, expected):
    require(not path.is_symlink() and 0 < path.stat().st_size <= campaign.PART_LIMIT, "invalid batch")
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, "archive has changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as data:
        require(tuple(data.namelist()) == campaign.MEMBERS, "unexpected contents")
        require(all(p.file_size <= campaign.PART_LIMIT for p in data.infolist()), "member size")
        return {key: data.read(key) for key in campaign.MEMBERS}


def maxima(raw, index):
    with io.StringIO(raw.decode("ascii")) as stream:
        rows = csv.reader(stream)
        require(next(rows) == ["batch", "owner", "observed", "control"], "expected maxima")
        actual = []
        control = []
        for owner, row in enumerate(rows, start=1000):
            batch, recorded, plain, reference = map(int, row)
            require(batch == index and owner == recorded, "maximum record order")
            require(plain >= 0 and reference >= 0, "negative streak")
            actual.append(plain)
            control.append(reference)
    require(len(actual) == campaign.OWNERS, "incomplete owners")
    return actual, control


def compare_summary(histogram, receipt):
    reported = {int(k): count for k, count in receipt["histogram"].items()}
    require(all(type(n) is int and n > 0 for n in reported.values()), "bad histogram count")
    require(dict(histogram) == reported, "different maxima histogram")
    require(min(histogram) == receipt["minimum"] and max(histogram) == receipt["maximum"], "bounds")
    values = sorted(histogram.elements())
    rank = (99 * len(values) + 99) // 100
    require(values[rank - 1] == receipt["p99"], "different nearest-rank statistic")


def comparison(histogram, theory):
    total = histogram.total()
    target = theory["p99"]
    before = sum(n for k, n in histogram.items() if k < target)
    through = before + histogram[target]
    return dict(model_p99=target, before=before, through=through, population=total,
                fraction_before=before / total, fraction_through=through / total,
                model_before=theory["cdf_predecessor"], model_through=theory["cdf_at_p99"])


def complete(receipt, actual, control, results):
    compare_summary(actual, receipt["observed"])
    compare_summary(control, receipt["geometric"])
    finished = campaign.OWNERS * campaign.BATCHES
    require(actual.total() == control.total() == receipt["completed"] == finished, "participant count")
    require(receipt["missing"] == 0 and receipt["passed"] is True, "campaign did not pass")
    require(receipt["isolated_sqlite"] is True and receipt["native_game_observed"] is False, "scope")
    require(sum(row["draws"] for row in results) == receipt["draws"], "different draw count")
    hot = receipt["observed"]["p99"]
    old = receipt["geometric"]["p99"]
    require(old > 0 and hot * 5 <= old * 2, "insufficient empirical reduction")
    require(receipt["p99_reduction"] == 1 - hot / old, "incorrect empirical reduction")


def recalculated_streaks(raw):
    scores = [0] * campaign.OWNERS
    for row in raw.splitlines():
        values = row.split(b"\t")
        owner = int(values[0]) - 1000
        require(0 <= owner < campaign.OWNERS, "invalid account row")
        scores[owner] = max(scores[owner], int(values[5]))
    return scores


def control_streaks(profile, index):
    rows = profile.splitlines()
    require(len(rows) == bounds.RANKS * bounds.STATES, "wrong rank count")
    rates = [float(row.split(b"\t")[7]) for row in rows[::bounds.STATES]]
    require(all(0.01 <= value <= 1 for value in rates), "invalid reference")
    generator = random.Random(campaign.CONTROL_SEED + index)
    return [uncapped_path(rates, generator) for _ in range(campaign.OWNERS)]


def uncapped_path(rates, generator):
    worst = 0
    for chance in rates:
        attempts = 1
        while not generator.random() < chance:
            attempts += 1
        worst = max(worst, attempts - 1)
    return worst


def confirm_part(data, index, receipt, command):
    inputs = json.loads(data["input.json"])
    require(inputs == receipt["inputs"], "mixed inputs")
    service = json.loads(data["service.json"])
    require(service["seed"] == campaign.INITIAL_SEED + index, "changed seed")
    require(service["completed"] == service["owners"] == campaign.OWNERS, "incomplete equipment")
    profile = data["profiles.tsv"]
    actual, control = maxima(data["maxima.csv"], index)
    record = measured(command, index, profile, data["attempts.tsv"])
    require(control_streaks(profile, index) == control, "different control maxima")
    require(recalculated_streaks(data["attempts.tsv"]) == actual, "different observed maxima")
    require(record["draws"] == service["draws"] and record["longest"] == max(actual), "divergent run")
    return profile, actual, control, record


def aggregate(root, command, receipt):
    archives = [campaign.part_path(root, n) for n in range(campaign.BATCHES)]
    require(set(root.glob("batch-*.zip")) == set(archives), "unexpected or missing part")
    require(set(receipt["batches"]) == {file.name for file in archives}, "batch manifest")
    actual = Counter()
    control = Counter()
    results = []
    uniform = None
    for index, path in enumerate(archives):
        data = read_part(path, receipt["batches"][path.name])
        profile, observed, regular, record = confirm_part(data, index, receipt, command)
        if uniform is None:
            uniform = profile
        require(uniform == profile, "different rank tables")
        results.append(record)
        actual.update(observed)
        control.update(regular)
    complete(receipt, actual, control, results)
    return bounds.analyze(uniform), actual, control, results


def reconcile(root, command):
    summary = root / "campaign.json"
    require(summary.stat().st_size <= 262144, "unexpected summary size")
    raw = summary.read_bytes()
    receipt = json.loads(raw)
    require(receipt["criterion"] == "GV-65", "unexpected observation source")
    theory, actual, control, results = aggregate(root, command, receipt)
    require(raw == summary.read_bytes(), "summary changed")
    limits = theory["costs"]
    require(max(r["max_fee"] for r in results) <= limits["max_fee"], "excess fee")
    require(max(r["max_stones"] for r in results) <= limits["max_stones"], "excess stone count")
    require(theory["meets_mathematical_bound"], "theoretical reduction below requested minimum")
    participants = actual.total()
    return {
        "criterion": receipt["criterion"], "summary_sha256": sha256(raw).hexdigest(),
        "checker_sha256": PIN, "records": results, "draws": receipt["draws"],
        "participants": participants, "mean_fee": sum(row["fee"] for row in results) / participants,
        "mean_stones": receipt["draws"] / participants, "theory": theory,
        "observed_p99": receipt["observed"]["p99"], "geometric_p99": receipt["geometric"]["p99"],
        "measured_reduction": receipt["p99_reduction"],
        "observed_crossing": comparison(actual, theory["hard_pity"]),
        "geometric_crossing": comparison(control, theory["geometric"]),
        "scope": "Replay of isolated service traces, not a client playthrough or proof of all game systems.",
        "formal_acceptance": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-repo", type=Path, required=True)
    parser.add_argument("--campaign", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "choose a new file")
    with TemporaryDirectory(dir=args.output.parent) as folder:
        command = compile_checker(args.server_repo, Path(folder))
        report = reconcile(args.campaign, command)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, sort_keys=True, indent=2)
        file.write("\n")
    print(report["participants"], report["draws"], report["measured_reduction"])


if __name__ == "__main__":
    main()
