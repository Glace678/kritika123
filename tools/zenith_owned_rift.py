#!/usr/bin/env python3
# 【模块职责】用有界 WFC 与 AC-3 创建可实际步行的原创八格秘境。
# 【上游入口与下游输出】本地 CLI 接受种子与逐步指令；输出地块、门和实走凭据。
# 【线程模型与不变量】单进程、无游戏资源访问；相邻端口宽度和高度必须完全相同。
# 【安全修改指南】保留独立通行检查和预算；生成失败不是通关，也不能称为原版或 CDT。

import argparse
from collections import deque
from dataclasses import dataclass
from itertools import product
import json
from math import log
from random import Random


WIDTH, HEIGHT = 4, 2
CELLS = range(WIDTH * HEIGHT)
STEPS = ((0, -1), (1, 0), (0, 1), (-1, 0))
WORDS = "NESW"
MILESTONES = ("entrance", "elite", "treasure", "boss")
BUDGET = 2048


def opposite(direction):
    return (direction + 2) % 4


def adjacent(cell, direction):
    dx, dy = STEPS[direction]
    x = cell % WIDTH + dx
    y = cell // WIDTH + dy
    if 0 <= x < WIDTH and 0 <= y < HEIGHT:
        return y * WIDTH + x
    return None


def neighbors(cell):
    for direction in range(4):
        other = adjacent(cell, direction)
        if other is not None:
            yield direction, other


@dataclass(frozen=True)
class Tile:
    shape: str
    ports: tuple
    weight: int


def port(mask, direction, width, height):
    if mask & (1 << direction):
        return width, height
    return None


def palette():
    for mask, width, floor in product(range(1, 16), (1, 2), (0, 1)):
        exits = mask.bit_count()
        flat = tuple(port(mask, direction, width, floor) for direction in range(4))
        yield Tile("chamber", flat, max(1, 5 - exits))
        if exits != 2:
            continue
        for direction in range(4):
            if flat[direction] is None or flat[opposite(direction)] is None:
                continue
            ramp = list(flat)
            ramp[direction] = (width, 1 - floor)
            yield Tile("ramp", tuple(ramp), 1)


def extend_path(route, rng):
    if len(route) == 6:
        return route
    candidates = [other for _, other in neighbors(route[-1]) if other not in route]
    rng.shuffle(candidates)
    for cell in candidates:
        result = extend_path(route + (cell,), rng)
        if result is not None:
            return result
    return None


def skeleton(rng):
    starts = list(CELLS)
    rng.shuffle(starts)
    for start in starts:
        path = extend_path((start,), rng)
        if path is not None:
            return path, dict(zip((path[i] for i in (0, 2, 4, 5)), MILESTONES, strict=True))
    raise ValueError("no route skeleton")


def mandatory(path):
    edges = set()
    for first, second in zip(path, path[1:]):
        edges.add((first, second))
        edges.add((second, first))
    return edges


def allowed(tile, cell, edges):
    for direction, endpoint in enumerate(tile.ports):
        other = adjacent(cell, direction)
        if other is None and endpoint is not None:
            return False
        if (cell, other) in edges and endpoint is None:
            return False
    return True


def propagate(domains, arcs):
    pending = deque(arcs)
    while pending:
        first, second, direction = pending.popleft()
        matching = {tile.ports[opposite(direction)] for tile in domains[second]}
        remaining = [tile for tile in domains[first] if tile.ports[direction] in matching]
        if not remaining:
            return False
        if len(remaining) != len(domains[first]):
            domains[first] = remaining
            pending.extend(incoming(first, second))
    return True


def incoming(cell, excluded=None):
    return [(other, cell, opposite(direction)) for direction, other in neighbors(cell)
            if other != excluded]


def entropy(options):
    weight = sum(tile.weight for tile in options)
    moment = sum(tile.weight * log(tile.weight) for tile in options)
    return log(weight) - moment / weight


def ordered(options, rng):
    return sorted(options, key=lambda tile: -log(1. - rng.random()) / tile.weight)


def walking(field, roles, state, direction):
    cell, progress = state
    other = adjacent(cell, direction)
    opening = field[cell].ports[direction]
    if other is None or opening is None or field[other].ports[opposite(direction)] != opening:
        return None
    rank = MILESTONES.index(roles.get(other, "entrance"))
    if rank > progress + 1:
        return None
    return other, max(progress, rank)


def validate(field, roles, entry):
    for cell in CELLS:
        if not allowed(field[cell], cell, set()):
            return None
        for direction, other in neighbors(cell):
            if field[cell].ports[direction] != field[other].ports[opposite(direction)]:
                return None
    first = (entry, 0)
    pending = deque([(first, "")])
    visited = {first}
    victory = None
    while pending:
        here, history = pending.popleft()
        if here[1] == 3 and victory is None:
            victory = history
        for direction in range(4):
            state = walking(field, roles, here, direction)
            if state is not None and state not in visited:
                visited.add(state)
                pending.append((state, history + WORDS[direction]))
    if {cell for cell, _ in visited} == set(CELLS):
        return victory
    return None


def collapse(domains, roles, entry, rng, left):
    if left[0] <= 0:
        raise ValueError("WFC search budget exhausted")
    left[0] -= 1
    uncertain = [
        (entropy(options), rng.random(), cell)
        for cell, options in enumerate(domains)
        if len(options) > 1
    ]
    if not uncertain:
        field = [options[0] for options in domains]
        route = validate(field, roles, entry)
        if route is not None:
            return field, route
        return None
    _, _, cell = min(uncertain)
    for tile in ordered(domains[cell], rng):
        trial = domains.copy()
        trial[cell] = [tile]
        if not propagate(trial, incoming(cell)):
            continue
        found = collapse(trial, roles, entry, rng, left)
        if found is not None:
            return found
    return None


def generate(seed):
    rng = Random(seed)
    path, roles = skeleton(rng)
    edges = mandatory(path)
    tiles = tuple(dict.fromkeys(palette()))
    domains = []
    arcs = []
    for cell in CELLS:
        domains.append([tile for tile in tiles if allowed(tile, cell, edges)])
        arcs.extend(incoming(cell))
    if not propagate(domains, arcs):
        raise ValueError("no mutually compatible layout")
    left = [BUDGET]
    result = collapse(domains, roles, path[0], rng, left)
    if result is None:
        raise ValueError("no walkable layout")
    field, route = result
    return field, roles, path[0], route, BUDGET - left[0]


def walk(field, roles, entry, moves):
    if len(moves) > 128 or any(letter not in WORDS for letter in moves):
        raise ValueError("walk must consist of at most 128 NESW moves")
    state = (entry, 0)
    history = [state]
    for letter in moves:
        state = walking(field, roles, state, WORDS.index(letter))
        if state is None:
            raise ValueError("walk blocked by wall or unreached milestone")
        history.append(state)
    return history


def main():
    parser = argparse.ArgumentParser(description="Generate and walk a bounded first-party rift")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--walk", help="route of NESW moves, or 'solution' to walk the verified route")
    args = parser.parse_args()
    try:
        if not 0 <= args.seed <= 4294967295:
            raise ValueError("seed outside 32-bit unsigned range")
        field, roles, entry, route, search = generate(args.seed)
        moves = route if args.walk == "solution" else (args.walk or "")
        history = walk(field, roles, entry, moves)
    except ValueError as exc:
        parser.exit(2, f"rift generation or movement refused: {exc}\n")
    tiles = [{"cell": cell, "kind": tile.shape, "role": roles.get(cell), "portsNESW": tile.ports}
             for cell, tile in enumerate(field)]
    print(json.dumps({"width": WIDTH, "height": HEIGHT, "seed": args.seed, "searchNodes": search,
                      "scope": "first-party tile game", "tiles": tiles, "verifiedRoute": route,
                      "walk": history, "won": history[-1][1] == 3}, sort_keys=True))


if __name__ == "__main__":
    main()
