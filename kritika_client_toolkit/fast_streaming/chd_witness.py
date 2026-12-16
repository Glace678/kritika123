# 【模块职责】独立串起原始 JSONL、最小完美散列、原生随机查找三方证据；不接触归档正文。
# 【上游入口与下游输出】输入清单、已建纯索引和自编的 chd_oracle。输出去路径的完整性与原生计时回执。
# 【线程模型与不变量】核验每个唯一键的槽位和逻辑记录，拒绝空值、重复或丢失。只启动指定的本地程序。
# 【安全修改指南（供人类与轻量 AI 阅读）】不要将同名冲突当散列碰撞，也不能把预指纹时延当作路径时延。
import argparse
import json
from pathlib import Path

from .chd_benchmark import digest, experiment
from .chd_catalog import collect
from .chd_perfect_hash import Index


def require(value, reason):
    if not value:
        raise ValueError(reason)


def private_snapshot(inventory, folder, binary):
    paths = dict(catalog=inventory, native=binary)
    for name in ("keys.txt", "archives.json", "proof.json", "fast_vfs_chd.idx"):
        paths[name] = folder / name
    for file in paths.values():
        require(file.is_file() and not file.is_symlink(), "regular files required")
    return {name: digest(file) for name, file in paths.items()}


def compare_keys(path, entries):
    with path.open("rb") as source:
        for key in sorted(entries):
            line = key.encode("utf-8") + b"\n"
            require(source.read(len(line)) == line, "incomplete or noncanonical key list")
        require(not source.read(1), "unexpected extra input key")


def typed_equal(first, second):
    left = json.dumps(first, sort_keys=True, allow_nan=False)
    right = json.dumps(second, sort_keys=True, allow_nan=False)
    return left == right


def trace(inventory, folder, before):
    with inventory.open(encoding="utf-8") as source:
        entries, archive_ids, copies = collect(source)
    require(entries, "empty input")
    names = json.loads((folder / "archives.json").read_bytes())
    require(typed_equal(names, archive_ids), "wrong archive numbering")
    compare_keys(folder / "keys.txt", entries)
    index_file = folder / "fast_vfs_chd.idx"
    with Index(index_file) as view:
        require(view.archives == len(names), "archive count")
        observed = view.prove(entries)
    size = len(entries)
    require(size == observed["table_slots"] == observed["image_size"], "non-bijective CHD")
    conflicts = {key: value for key, value in copies.items() if value > 1}
    observed.update(catalog_sha256=before["catalog"], bytes=index_file.stat().st_size,
                    rows=sum(copies.values()), sha256=before["fast_vfs_chd.idx"], archives=len(names),
                    lookup_only=True, conflicts=conflicts)
    report = json.loads((folder / "proof.json").read_bytes())
    require(typed_equal(report, observed), "claimed proof differs from direct traversal")
    observed["conflicts"] = len(conflicts)
    return observed


def native_scope(result, domain):
    process_ids = set()
    require(len(result["runs"]) >= 3, "cold repetitions")
    for row in result["runs"]:
        require(row["slots"] == domain["image_size"], "native image differs")
        require(row["conflicts"] == domain["conflicts"] and row["readable"] == 0, "native trust flags")
        require(row["batch"] * row["blocks"] >= 1_000_000, "insufficient native calls")
        require(int(row["digest"]) != 0, "zero checksum")
        process_ids.add(row["pid"])
    require(len(process_ids) == len(result["runs"]), "reused process id")


def validate(inventory, folder, binary):
    frozen = private_snapshot(inventory, folder, binary)
    domain = trace(inventory, folder, frozen)
    bench = experiment(binary, folder)
    native_scope(bench, domain)
    require(frozen == private_snapshot(inventory, folder, binary), "input drift")
    return dict(verified=frozen, domain=domain, native=bench, content_decoded=False,
                scope="All unique normalized names in this input, including non-readable conflicts.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--oracle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    folder = options.folder.resolve(strict=True)
    result = validate(options.inventory, folder, options.oracle.resolve(strict=True))
    with options.output.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, allow_nan=False)
        target.write("\n")
    print(json.dumps(result["domain"]))
    print(json.dumps(result["native"]["medians_ns"]))
    if not result["native"]["paths_below_35ns"]:
        print("Correctness verified; full path budget not met.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
