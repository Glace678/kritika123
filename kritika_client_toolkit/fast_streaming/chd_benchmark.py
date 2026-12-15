# 【模块职责】独立进程复验有限域双射、异常索引与随机寻址，保留全部分批原数。
# 【上游入口与下游输出】由 chd_catalog 的私有清单及原生只读工具生成 SHA 绑定的报告。
# 【线程模型与不变量】预散列不代替完整路径；时间为每批 1024 次随机调用的均摊墙钟，不是独立请求尾延时。
# 【安全修改指南（供人类与轻量 AI 阅读）】核验性能时同时检查每次进程 ID、命令退出码和源文件摘要。
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess

from .chd_perfect_hash import Index


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def sample(binary, folder, size, seed):
    process = subprocess.Popen([binary, "fast_vfs_chd.idx", "keys.txt", str(seed)],
                               cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, stderr = process.communicate(timeout=120)
    if process.returncode or stderr:
        raise RuntimeError(f"native probe returned {process.returncode}: {stderr[:250]}")
    header, *lines = stdout.splitlines()
    tokens = header.split()
    result = dict(zip(tokens[::2], map(int, tokens[1::2]), strict=True))
    if result["slots"] != size or result["seed"] != seed or result["batch"] * result["blocks"] < 1_000_000:
        raise ValueError("missing samples")
    result["pid"] = process.pid
    signatures = set()
    for line in lines:
        label, signature, *items = line.split()
        data = list(map(int, items))
        if len(data) != result["blocks"] or min(data) <= 0:
            raise ValueError("missing timing block")
        signatures.add(signature)
        result[label] = dict(raw_ns=data, p50_ns=statistics.median(data) / result["batch"])
    if len(lines) != 2 or len(signatures) != 1:
        raise ValueError("native mismatch")
    result["digest"] = next(iter(signatures))
    return result


def experiment(binary, folder):
    index = folder / "fast_vfs_chd.idx"
    keys = folder / "keys.txt"
    with Index(index) as view:
        size = view.total
    hashes = {f.name: digest(f) for f in (index, keys, binary)}
    runs = [sample(binary, folder, size, seed) for seed in (59021, 90137, 31003)]
    if hashes != {f.name: digest(f) for f in (index, keys, binary)}:
        raise ValueError("changed inputs")
    if len({r["pid"] for r in runs}) != len(runs):
        raise ValueError("non-unique processes")
    medians = {}
    for key in ("canonical_utf8", "prehashed"):
        values = [r[key]["p50_ns"] for r in runs]
        medians[key] = [min(values), statistics.median(values), max(values)]
    measured = medians["canonical_utf8"][1]
    return dict(files=hashes, unique_keys=size, tested_per_process=runs[0]["blocks"] * runs[0]["batch"],
                medians_ns=medians, paths_below_40ns=measured < 40, paths_below_35ns=measured < 35,
                unit="ns per lookup, medians of per-block means", runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("oracle", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    receipt = experiment(args.oracle.resolve(strict=True), args.folder.resolve(strict=True))
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
    print(json.dumps({k: v for k, v in receipt.items() if k != "runs"}))
    raise SystemExit(int(not receipt["paths_below_40ns"]))
