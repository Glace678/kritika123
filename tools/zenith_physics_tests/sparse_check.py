# 【模块职责】同机对比当前、冻结旧版、强制标量三种水域内核，覆盖所有实测水层和随机分区。
# 【上游入口与下游输出】接收两份只读冷构建与同批水域、动作输入；生成九份原始计时和一份差异回执。
# 【线程模型与不变量】三轮循环换序，每次独立进程，不删除进程切换、无接触帧或慢图。
# 【安全修改指南（供人类与轻量 AI 阅读）】性能只报实际测量；不得替代原 64² 和整房间两项时限。
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

from verify import ENGINE, FLAGS, ROOT, STRICT, TESTS, invoke, provenance, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from fabric_check import executable
import sparse_oracle
from wading_check import percentiles
from zenith_physics import bind
from zenith_physics_capture import require


def rebuilt(output, cold):
    current = cold / "libwater_scalar.so"
    result = output / "scalar-recheck.so"
    command = [
        "g++", *FLAGS, *STRICT, "-fPIC", "-shared", "-DZENITH_FORCE_SCALAR", "-fno-tree-vectorize",
        ENGINE / "zenith_bridge.cpp", "-o", result,
    ]
    recorded = json.loads((cold / "scalar-build.command.json").read_bytes())
    require(recorded["exit"] == 0 and command[:-3] == recorded["command"][:-3], "scalar flags")
    invoke(output, command, "scalar-rebuild")
    require(sha(result) == sha(current), "scalar build not reproducible")
    return current


def libraries(output, args, sources):
    native, status = executable(args.cold, sources)
    prior = args.reference / "libkritika_physics_next.so"
    before = json.loads((args.reference / "receipt.json").read_bytes())
    inputs = json.loads((args.reference / "inputs.json").read_bytes())
    require(before["sources_unchanged"] and before["linux_library_sha256"] == sha(prior), "prior hash")
    for name in ("shallow_water", "water_wide", "wading_force"):
        path = "zenith/physics/" + name + ".hpp"
        require(inputs[path] != sources[path], "expected a different pre-change kernel")
    require(sha(native) != sha(prior), "same build compared against itself")
    table = dict(current=native, prior=prior, scalar=rebuilt(output, args.cold))
    return table, dict(current=status, prior=before["exit"])


def inspect(output, path, key, wide):
    # 只核对自编 x86 对象的分派边界，不把反汇编替代不同 CPU 或 Windows 上的运行。
    label = "isa-" + key
    command = ["objdump", "-d", "-C", "--no-show-raw-insn", path]
    text = invoke(output, command, label)
    sections = Counter()
    method = ""
    header = re.compile(r"^[0-9a-f]+ <(.+)>:$")
    instruction = re.compile(r"^\s*[0-9a-f]+:\s+[a-z]")
    rows = 0
    for line in text.splitlines():
        match = header.match(line)
        if match:
            method = match.group(1)
        elif instruction.match(line):
            rows += 1
            if "%zmm" in line or re.search(r"%k[0-7]\b", line):
                require("zenith::water::wide::" in method, "wide instructions outside isolated code")
                sections[method] += 1
    require(rows > 1000 and bool(sections) == wide, "unrecognized or wrong instruction set")
    return dict(total=rows, wide=dict(sections), raw_sha256=sha(output / (label + ".stdout")))


def matrix(output, args, table):
    arms = tuple(table)
    rows = {key: [] for key in arms}
    raw = []
    for r in range(3):
        for key in arms[r:] + arms[:r]:
            label = f"round-{r + 1}-{key}"
            command = [
                sys.executable, "-B", TESTS / "wading_check.py", "--worker", "--library", table[key],
                "--selection", args.selection, "--catalog", args.catalog, "--maps", args.maps,
            ]
            record = json.loads(invoke(output, command, label))
            pid = record["real"]["pid"]
            require(pid == record["flat"]["pid"], "mixed worker")
            require(len(record["states"]) == 31, "missing layers")
            rows[key].append(record)
            first = rows["current"][0]
            require(record["states"] == first["states"] and record["proof"] == first["proof"], "drift")
            raw.append(dict(label=label, pid=pid, raw_sha256=sha(output / (label + ".stdout"))))
    require(len({item["pid"] for item in raw}) == 9, "worker identity")
    data = {arm: summarize(rows[arm]) for arm in arms}
    return dict(raw=raw, latency=data, states=first["states"], proof=first["proof"])


def summarize(records):
    real = percentiles(records, "real", 31 * 144)
    flat = percentiles(records, "flat", 10000)
    times = [r["real"]["samples_ns"] for r in records]
    totals = [sum(ticks) for ticks in times]
    per_layer = []
    for i in range(31):
        per_layer.append([sum(ticks[i * 144:(i + 1) * 144]) for ticks in times])
    require(all(sum(v[i] for v in per_layer) == totals[i] for i in range(3)), "lost sample")
    return dict(real_ns=real, flat_ns=flat, actual_sum_ns=totals, actual_layer_sum_ns=per_layer)


def frozen(args, table):
    files = {
        **table, "catalog": args.catalog, "selection": args.selection,
        "current_receipt": args.cold / "receipt.json", "prior_receipt": args.reference / "receipt.json",
        "current_sources": args.cold / "inputs.json", "prior_sources": args.reference / "inputs.json",
        "pe32": args.cold / "zenith_physics.dll",
    }
    return {key: sha(path) for key, path in files.items()}


def run(args):
    output = args.output
    require(not output.is_relative_to(ROOT), "external path required")
    output.mkdir(parents=True)
    sources = provenance()
    table, exits = libraries(output, args, sources)
    hashes = frozen(args, table)
    checks = {}
    checks["current"] = inspect(output, table["current"], "current", True)
    checks["scalar"] = inspect(output, table["scalar"], "scalar", False)
    checks["pe32"] = inspect(output, args.cold / "zenith_physics.dll", "pe32", False)
    inputs = [bind(lib) for lib in table.values()]
    masked = sparse_oracle.compare(inputs)
    sources_test = sparse_oracle.source_bounds(inputs)
    result = dict(
        hashes=hashes, sources=sources, original_exits=exits, instruction_checks=checks, masks=masked,
        forcing=sources_test, stock_game=False, actual_low_end_device=False, pe32_executed=False,
    )
    result.update(matrix(output, args, table))
    stable = sources == provenance() and hashes == frozen(args, table)
    result["unchanged"] = stable
    result["exit"] = int(not stable)
    write(output / "receipt.json", result)
    elapsed = {key: detail["real_ns"] for key, detail in result["latency"].items()}
    print(json.dumps(dict(exit=result["exit"], elapsed_ns=elapsed, sha256=sha(output / "receipt.json"))))
    return result["exit"]


def main():
    parser = argparse.ArgumentParser()
    for name in ("cold", "reference", "output", "catalog", "selection", "maps"):
        parser.add_argument("--" + name, required=True, type=lambda p: Path(p).resolve())
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
