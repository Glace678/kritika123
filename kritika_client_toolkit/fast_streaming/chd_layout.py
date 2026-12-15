# 【模块职责】以 CHD 双散列构造无空隙的有限集合地址表，压缩高位位移。
# 【上游入口与下游输出】唯一 XXH64 键序列进入，返回桶标签、槽到输入记录的双射以及范围参数。
# 【线程模型与不变量】按桶长降序、相同长度按桶号，位移按自然数从零试，不以哈希表替代失败案例。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更位移后核对 Python 与原生整表映射、位置越界和外来键测试。
from collections import defaultdict
from struct import pack

from .chd_hash import avalanche


BLOCK = 64
ESCAPE = 224


def parts(fingerprint, count, salt):
    word = avalanche(fingerprint ^ salt) if salt else fingerprint
    bucket = ((word & 0xffffffff) * count) >> 32
    return bucket, word >> 32, ((word >> 17) ^ word) & 0xffffff


def address(first, second, seed, total):
    return (first + (seed & 255) * second + (seed >> 8)) % total


def try_bucket(group, assigned):
    total = len(assigned)
    if len(group) == 1:
        start, step, _ = group[0]
        for seed in range(min(total * 256, 1 << 23)):
            pos = address(start, step, seed, total)
            if assigned[pos] < 0:
                return seed, [pos]
        return None
    if len({(start % total, step % total) for start, step, _ in group}) != len(group):
        return None
    for seed in range(min(total * 256, 1 << 18)):
        chosen = []
        for start, step, _ in group:
            pos = address(start, step, seed, total)
            if assigned[pos] >= 0 or pos in chosen:
                break
            chosen.append(pos)
        else:
            return seed, chosen
    return None


def map_rows(fingerprints, salt):
    total = len(fingerprints)
    count = (total + 3) // 4
    buckets = defaultdict(list)
    for ordinal, fingerprint in enumerate(fingerprints):
        bucket, start, step = parts(fingerprint, count, salt)
        buckets[bucket].append((start, step, ordinal))
    assigned = [-1] * total
    seeds = [0] * count
    for number in sorted(buckets, key=lambda i: (-len(buckets[i]), i)):
        group = buckets[number]
        pair = try_bucket(group, assigned)
        if not pair:
            return None
        seeds[number], positions = pair
        for pos, (_, _, ordinal) in zip(positions, group):
            assigned[pos] = ordinal
    if sorted(assigned) != list(range(total)):
        raise ValueError("not a bijection")
    return seeds, assigned


def encode(seeds):
    primary = bytearray()
    previous = bytearray()
    overflow = bytearray()
    rare = bytearray()
    for i, seed in enumerate(seeds):
        if i % BLOCK == 0:
            previous += pack("<I", len(overflow))
        if seed < ESCAPE:
            primary.append(seed)
            continue
        delta = seed - ESCAPE
        primary.append(ESCAPE + (delta & 31))
        high = delta >> 5
        overflow.append(min(high, 255))
        if high >= 255:
            rare += pack("<II", i, seed)
    directory = pack("<I", len(rare) // 8)
    return bytes(primary + previous + directory + overflow + rare), len(overflow), len(rare) // 8


def construct(fingerprints):
    total = len(fingerprints)
    if not 0 < total <= 4_000_000 or len(set(fingerprints)) != total:
        raise ValueError("empty, excessive or duplicate fingerprint vector")
    for salt in range(64):
        result = map_rows(fingerprints, salt)
        if result:
            seeds, assigned = result
            labels, exceptions, rare = encode(seeds)
            return labels, exceptions, rare, salt, assigned
    raise ValueError("CHD placement failed within the search budget")
