# 【模块职责】从已核准的条目清单构建完美哈希；同名不同内容的条目保留冲突，禁止静默覆盖。
# 【上游入口与下游输出】UTF-8 JSONL 一行一项，生成只读索引、冲突证明和源目录映射，不读取或分发原归档内容。
# 【线程模型与不变量】逻辑名称不作为本地输出路径。仅对输入键域做双射证明，未验内容不可作为热包。
# 【安全修改指南（供人类与轻量 AI 阅读）】用空目录输出，运行 chd_oracle 和实测原生查找；未知 codec 不得猜测。
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from .chd_hash import canonical
from .chd_perfect_hash import BLOCKED, INDEX_ONLY, Record, build


def field(row, key, limit):
    num = row[key]
    if type(num) is not int or not 0 <= num < limit:
        raise ValueError("out of range: " + key)
    return num


def collect(lines):
    entries = {}
    copies = Counter()
    archive_ids = {}
    for number, line in enumerate(lines):
        if len(line) > 65536 or number >= 4_000_000:
            raise ValueError("excess input")
        row = json.loads(line)
        key = canonical(row["path"])
        archive = canonical(row["pair"])
        if not key.startswith(archive + "/"):
            raise ValueError("entry outside declared archive")
        archive_id = archive_ids.setdefault(archive, len(archive_ids))
        record = Record(field(row, "offset", 1 << 63), field(row, "zsize", 1 << 32),
                        field(row, "size", 1 << 32), archive_id, INDEX_ONLY, 0, 0)
        copies[key] += 1
        entries[key] = record if copies[key] == 1 else BLOCKED
    return entries, archive_ids, copies


def catalog(input_file, folder):
    with input_file.open(encoding="utf-8") as lines:
        entries, archive_ids, copies = collect(lines)
    folder.mkdir(mode=0o700)
    result = build(entries.items(), len(archive_ids), folder / "fast_vfs_chd.idx")
    with input_file.open("rb") as raw:
        result["catalog_sha256"] = hashlib.file_digest(raw, "sha256").hexdigest()
    result.update(rows=sum(copies.values()), archives=len(archive_ids), lookup_only=True,
                  conflicts={k: value for k, value in copies.items() if value > 1})
    for name, obj in (("proof", result), ("archives", archive_ids)):
        (folder / (name + ".json")).write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    with (folder / "keys.txt").open("x", encoding="utf-8", newline="\n") as keys:
        for key in sorted(entries):
            keys.write(key + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify a private inventory, without expanding archives.")
    parser.add_argument("input_file", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(catalog(args.input_file, args.folder)))
