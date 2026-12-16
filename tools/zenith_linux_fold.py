# 【模块职责】以指定的混合大小写读取完整 CHD 热包，对照原始来源逐项校验过的独立有序摘要。
# 【上游入口与下游输出】fold 命令接收已固定的目录摘要与净荷摘要，逐项走实际查询，输出可核验数量。
# 【线程模型与不变量】单线程、一轮一种请求拼写。未找到、重复槽或任一散列不匹配均失败。
# 【安全修改指南（供人类与轻量 AI 阅读）】不可从当前被测包临时生成期望值。该结果不证明 Wine、DXVK 或显卡性能。

from hashlib import sha256
import json
from pathlib import Path
import sys

from zenith_linux_volume import CachedNames, require

SPELLINGS = ("upper", "alternating", "backslash")


def upper_here(style, index):
    if style == "upper":
        return True
    if style == "alternating":
        return index % 2 == 0
    return index % 2 == 1


def variant(label, style):
    require(style in SPELLINGS, "unsupported spelling")
    parts = []
    count = 0
    for char in label:
        if "a" <= char <= "z":
            if upper_here(style, count):
                char = char.upper()
            count += 1
        elif char == "/" and style == "backslash":
            char = "\\"
        parts.append(char)
    return "".join(parts)


def cache_keys(root, expected):
    require(root.absolute() == root.resolve(strict=True), "cache parent alias")
    for filename in ("keys.txt", "fast_vfs_chd.idx", "warmup.blk"):
        entry = root / filename
        require(not entry.is_symlink() and entry.is_file(), "invalid pack member")
    listing = root / "keys.txt"
    require(0 < listing.stat().st_size <= 64 << 20, "invalid directory size")
    with listing.open("rb") as stream:
        raw = stream.read((64 << 20) + 1)
    require(len(raw) <= 64 << 20 and sha256(raw).hexdigest() == expected, "directory digest mismatch")
    entries = raw.decode("utf-8").splitlines()
    require(0 < len(entries) <= 20000, "directory capacity")
    return entries


def measure(cache, entries, style, digest):
    table = CachedNames(cache, entries)
    order = []
    visited = set()
    changes = 0
    total = 0
    for original in sorted(entries):
        probe = variant(original, style)
        actual = table.lookup(probe)
        require(original == actual, "case miss")
        changes += int(original != probe)
        slot, _ = cache.index.locate(actual)
        require(slot not in visited, "aliasing slot")
        visited.add(slot)
        block = table.read(probe)
        order.append([original, len(block), sha256(block).hexdigest()])
        total += len(block)
    evidence = json.dumps(order, ensure_ascii=True, separators=(",", ":")).encode()
    proof = sha256(evidence).hexdigest()
    require(proof == digest, "payloads differ from independent source witness")
    return dict(mode=style, records=len(visited), changed_queries=changes, decoded_bytes=total,
                ordered_sha256=proof, formal_acceptance=False, scope="local case-fold cache only")


def run(args):
    from kritika_client_toolkit.fast_streaming.chd_pack import ResourceCache
    try:
        entries = cache_keys(args.cache, args.keys_sha256)
        with ResourceCache(args.cache) as cache:
            result = measure(cache, entries, args.spelling, args.ordered_sha256)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        print("fold:", exc, file=sys.stderr)
        return 2


def register(subparsers):
    parser = subparsers.add_parser("fold", help="read a mixed-case CHD cache against a source witness")
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--keys-sha256", required=True)
    parser.add_argument("--ordered-sha256", required=True)
    parser.add_argument("--spelling", choices=SPELLINGS, required=True)
    parser.set_defaults(handler=run)
