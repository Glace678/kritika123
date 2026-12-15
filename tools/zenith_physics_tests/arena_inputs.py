# 【模块职责】生成固定的双人练习流，包括独立种子的迟到防守、顿帧、换位和节奏变化。
# 【上游入口与下游输出】arena_check.py 将本模块的同一组原始小端动作字分发给 Java 与三个 C++ 后端。
# 【线程模型与不变量】只生成合法动作；每个种子独立初始化，所有迟到输入均位于第 35 帧。
# 【安全修改指南（供人类与轻量 AI 阅读）】不得把该流解释为原版客户端职业技能、真人操作或网络抓包。
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zenith_physics_duel import controls

OWNERS = [2**56 + 631, 2**55 + 932]
PAIR = struct.Struct("<II")


def walk(randomizer):
    return randomizer.randint(-1, 1)


def full_trace():
    randomizer = random.Random(632615)
    frames = []
    for tick in range(1, 1001):
        direction = 1 if tick < 120 else walk(randomizer)
        left = 1 if tick in (17, 28, 39, 50, 61, 72, 94, 105, 116) else 0
        right = 8 if tick == 74 else 0
        if tick in (94, 116):
            right = 2 if tick == 94 else 4
        z = walk(randomizer) if tick % 4 == 0 else 0
        a = controls(direction, z, left, 220, 50)
        b = controls(-direction, 0, right, 160, 30)
        if 120 <= tick <= 350:
            a = controls(-1, 1, 1 if tick % 31 == 0 else 0, 2000, 100)
            b = controls(1, -1, 2 if tick % 52 == 0 else 0, 34, 10)
        if tick > 350:
            a = controls(1, -1, 1 if tick % 59 == 0 else 0, 80, 15)
            b = controls(-1, 1, 4 if tick % 71 == 0 else 0, 200, 35)
        frames.append([a, b])
    return frames


def correction(seed, freeze):
    draw = random.Random(seed)
    frames = []
    for tick in range(1, 45):
        x = walk(draw)
        z = walk(draw)
        pair = [controls(x, z, 0, draw.randint(0, 300), 0) for _ in range(2)]
        if 19 <= tick <= 35:
            sign = 1 if freeze else -1
            pair = [controls(sign, 0, 0, 100, 0), controls(-sign, 0, 0, 100, 0)]
        if tick == 35:
            index = seed & 1
            command = 1 if freeze else draw.choice((2, 4))
            owner = -sign if index else sign
            pair[index] = controls(owner, 0, command, draw.randint(100, 600), draw.randint(0, 50))
            other = 0 if freeze else 1
            pair[1 - index] = controls(-owner, 0, other, draw.randint(300, 2000), draw.randint(0, 100))
        frames.append(pair)
    return frames


def save(path):
    regular = full_trace()
    with path.open("xb") as output:
        output.write(struct.pack("<QQ", *OWNERS))
        for pair in regular:
            output.write(PAIR.pack(*pair))
        for seed in range(1, 20001):
            output.write(struct.pack("<I", seed))
            for pair in correction(seed, seed > 10000):
                output.write(PAIR.pack(*pair))
    return regular
