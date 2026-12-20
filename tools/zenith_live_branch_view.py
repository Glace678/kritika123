"""【模块职责】核验同窗练习的两条原生时间线并导出共同可比较区间。
【上游入口与下游输出】固定摘要的本机回执及可信库，输出道场已有的时间线对照格式。
【线程模型与不变量】独立原生双房按接受字重演，发布前验证完整轨迹和共同前缀。
【安全修改指南】只发布原生位姿与状态摘要，不发布席位身份、控制字、录像或成绩。
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from zenith_physics import bind, integer
from zenith_physics_duel import duel, owners
from zenith_practice_tape import require
from zenith_round_replay import RoundTimeline

MAX_TICKS = 3600
MAX_RECEIPT_BYTES = 32 << 20
MAX_NATIVE_BYTES = 32 << 20
# 和 zenith_life_replay.js 的上传上限一致，包含末尾换行。
MAX_VIEW_BYTES = 384 * 1024
DIGEST = re.compile(r"[a-f0-9]{64}")


def hashes(values):
    return all(isinstance(value, str) and DIGEST.fullmatch(value) for value in values)


def receipt(path, expected):
    require(path.is_file() and not path.is_symlink(), "expected an ordinary local receipt file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_RECEIPT_BYTES + 1)
    require(len(raw) <= MAX_RECEIPT_BYTES and sha256(raw).hexdigest() == expected, "receipt pin differs")
    data = json.loads(raw)
    require(isinstance(data, dict) and data.get("schema") == "zenith-live-same-window-branch-v1"
            and data.get("rated") is False, "expected an unranked same-window branch receipt")
    return data


def verify_library(path, expected):
    require(path.is_file() and not path.is_symlink(), "expected a trusted local native library file")
    digest = sha256()
    remaining = MAX_NATIVE_BYTES
    with path.open("rb") as stream:
        while block := stream.read(min(1 << 20, remaining + 1)):
            remaining -= len(block)
            require(remaining >= 0, "native library exceeds the offline size limit")
            digest.update(block)
    require(digest.hexdigest() == expected, "native library pin differs")


def timeline(section, remaining):
    words, expected = section["frames"], section["sha256_by_tick"]
    require(isinstance(words, list) and len(words) <= remaining and isinstance(expected, list)
            and len(expected) == len(words) and hashes(expected), "invalid accepted timeline")
    return words, expected


def native_view(api, seats, words, expected, first):
    view = RoundTimeline(first)
    native = duel(api, dict(uids=seats, frames=words), observe=view)
    require(native["sha256_by_tick"] == expected, "native accepted timeline differs")
    return view.frames


def compare(api, data, source_hash):
    seats = owners(data)
    words, expected = timeline(data["original"], MAX_TICKS)
    branch = data["branch"]
    require(isinstance(branch, dict), "the original practice did not start a branch")
    fork = integer(branch["seed"]["tick"], 1, len(words))
    seed = branch["seedSha256"]
    require(seed == expected[fork - 1], "branch seed differs from the original prefix")
    suffix, suffix_hashes = timeline(branch["suffix"], MAX_TICKS - len(words))
    original = native_view(api, seats, words, expected, fork)
    alternate = native_view(api, seats, words[:fork] + suffix, expected[:fork] + suffix_hashes, fork)
    shown = min(len(original), len(alternate), 601)
    original_hash = sha256(b"".join(map(bytes.fromhex, expected))).hexdigest()
    return dict(schema="zenith-local-fork-view-v1", rated=False, hz=60, sourceKind="live-branch-receipt",
                tapeSha256=source_hash, acceptedSha256=original_hash, forkTick=fork, verifiedPrefixTicks=fork,
                original=dict(frames=original[:shown]), branch=dict(frames=alternate[:shown]))


def serialize_view(view):
    """Choose the longest prefix that fits only after both native runs have been verified."""
    original = view["original"]["frames"]
    branch = view["branch"]["frames"]
    low, high = 1, len(original)
    chosen = None
    while low <= high:
        mid = (low + high) // 2
        trial = dict(view, original=dict(frames=original[:mid]), branch=dict(frames=branch[:mid]))
        text = json.dumps(trial, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        if len(text.encode("utf-8")) <= MAX_VIEW_BYTES:
            chosen = text
            low = mid + 1
        else:
            high = mid - 1
    require(chosen is not None, "even the branch tick exceeds the browser limit")
    return chosen


def main():
    parser = argparse.ArgumentParser(description="Verify and export an unranked live practice branch")
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--library-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        require(hashes((args.receipt_sha256, args.library_sha256)), "two lowercase SHA-256 pins required")
        source = receipt(args.receipt, args.receipt_sha256)
        verify_library(args.library, args.library_sha256)
        view = compare(bind(args.library), source, args.receipt_sha256)
        verify_library(args.library, args.library_sha256)
        text = serialize_view(view)
        with args.output.open("x", encoding="utf-8", newline="\n") as target:
            target.write(text)
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
        print(f"live branch view: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
