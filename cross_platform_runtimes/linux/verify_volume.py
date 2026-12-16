# 【模块职责】从归档目录清单独立复原索引记录，逐个检查 Linux 混合大小写查找与冲突拒绝。
# 【上游入口与下游输出】输入固定摘要的目录清单和 CHD 文件，输出查找数量；不读取或写入资源净荷。
# 【线程模型与不变量】单进程，无业务状态。同名冲突必须继续拒绝，不能把元数据命中报成游戏读取成功。
# 【安全修改指南（供人类与轻量 AI 阅读）】热包字节验证另走 fold。不要从索引自身生成预期记录或忽略歧义。

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT), str(PROJECT / "tools")]

from kritika_client_toolkit.fast_streaming.chd_catalog import collect
from kritika_client_toolkit.fast_streaming.chd_perfect_hash import BLOCKED, INDEX_ONLY, Index
from zenith_linux_volume import folded, names, require
from zenith_linux_fold import SPELLINGS, variant


def pin(path, expected, limit):
    require(path.is_file() and path.resolve(strict=True) == path.absolute(), "use an unaliased local file")
    require(0 < path.stat().st_size <= limit, "source size outside local budget")
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 << 10), b""):
            digest.update(chunk)
    require(digest.hexdigest() == expected, "source digest changed")


def check(index, entries, copies, style):
    lookup = names(entries)
    require(len(lookup) == index.total, "key inventory mismatch")
    marked = bytearray(index.total)
    rejected = 0
    changed = 0
    for name, expected in entries.items():
        probe = variant(name, style)
        changed += int(probe != name)
        actual = lookup.get(folded(probe))
        require(actual == name, "wrong virtual resource")
        slot, record = index.locate(actual)
        require(not marked[slot] and record == expected, "wrong or repeated index record")
        marked[slot] = 1
        if copies[name] > 1:
            require(record == BLOCKED, "ambiguous resource is not blocked")
            rejected += 1
        else:
            require(record.codec == INDEX_ONLY, "unverified bytes were labeled as trusted")
    require(all(marked), "unvisited directory record")
    return dict(lookup_only=True, payloads_checked=0, formal_acceptance=False, style=style,
                rows=sum(copies.values()), slots=len(marked), changed_queries=changed,
                unambiguous=len(marked) - rejected, blocked_slots=rejected,
                duplicates=sum(v - 1 for v in copies.values()))


def run(args):
    pin(args.inventory, args.inventory_sha256, 256 << 20)
    pin(args.index, args.index_sha256, 256 << 20)
    with args.inventory.open(encoding="utf-8") as rows:
        entries, containers, copies = collect(rows)
    with Index(args.index) as index:
        require(len(containers) == index.archives, "archive count mismatch")
        result = check(index, entries, copies, args.spelling)
        result["archives"] = index.archives
    pin(args.inventory, args.inventory_sha256, 256 << 20)
    pin(args.index, args.index_sha256, 256 << 20)
    return result


def main():
    p = ArgumentParser(description="Mixed-case CHD inventory check; metadata only")
    p.add_argument("--inventory", required=True, type=Path)
    p.add_argument("--inventory-sha256", required=True)
    p.add_argument("--index", required=True, type=Path)
    p.add_argument("--index-sha256", required=True)
    p.add_argument("--spelling", choices=SPELLINGS, required=True)
    try:
        print(json.dumps(run(p.parse_args()), sort_keys=True))
        return 0
    except (ValueError, KeyError, OSError, RuntimeError) as problem:
        print("volume:", problem, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
