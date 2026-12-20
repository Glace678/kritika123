# 【模块职责】用现有 WFC 秘境、门规则和逐帧高度驱动本地终端玩家。
# 【上游入口与下游输出】键入 N/E/S/W，每次移动经过真实门中心；终端图反映角色即时位置。
# 【线程模型与不变量】单玩家固定步长；共享门的两侧高度一致，抵达后方可推进里程碑。
# 【安全修改指南】仅原创终端几何，不是原版单位或 CDT；保留墙和高度检查。

import argparse
import sys
from time import sleep

from zenith_owned_rift import WIDTH, HEIGHT, MILESTONES, STEPS, WORDS, generate, walking


FRAMES = 12


def center(cell):
    return cell % WIDTH + .5, cell // WIDTH + .5


def floor(tile, cell, x, z):
    cx, cz = center(cell)
    if tile.shape != "ramp":
        return next(port[1] for port in tile.ports if port is not None)
    for side, (dx, dz) in enumerate(STEPS):
        if tile.ports[side] is not None and tile.ports[side][1] == 1:
            return .5 + dx * (x - cx) + dz * (z - cz)
    raise ValueError("ramp has no high port")


def stride(field, start, stop):
    ax, az = center(start)
    bx, bz = center(stop)
    door = (ax + bx) * .5, (az + bz) * .5
    if floor(field[start], start, *door) != floor(field[stop], stop, *door):
        raise ValueError("shared door height mismatch")
    for tick in range(1, FRAMES + 1):
        scale = tick / FRAMES
        x, z = ax + (bx - ax) * scale, az + (bz - az) * scale
        cell = start if scale <= .5 else stop
        yield x, floor(field[cell], cell, x, z), z


def render(field, roles, xyz, progress):
    x, y, z = xyz
    print(f"xyz {x:.6f} {y:.6f} {z:.6f} · {MILESTONES[progress]}", flush=True)
    if not sys.stdout.isatty():
        return
    active = int(z) * WIDTH + int(x)
    marks = {"entrance": "E", "elite": "X", "treasure": "T", "boss": "B"}
    for row in range(HEIGHT):
        band = []
        for column in range(WIDTH):
            cell = row * WIDTH + column
            tile = field[cell]
            rooms = "".join(letter if tile.ports[i] else "·" for i, letter in enumerate(WORDS))
            label = marks.get(roles.get(cell), ".")
            if cell == active:
                label = "@"
            slope = "/" if tile.shape == "ramp" else "_"
            band.append(f"{label}{slope}{rooms}")
        print("   ".join(band))
    print("N/E/S/W + Enter", flush=True)


def play(seed):
    field, roles, entry, _, _ = generate(seed)
    state = (entry, 0)
    x, z = center(entry)
    render(field, roles, (x, floor(field[entry], entry, x, z), z), 0)
    while state[1] != 3:
        move = sys.stdin.read(1).upper()
        if not move:
            return 1
        if move not in WORDS:
            continue
        new = walking(field, roles, state, WORDS.index(move))
        if new is None:
            print("Blocked", flush=True)
            continue
        for point in stride(field, state[0], new[0]):
            if sys.stdout.isatty():
                print("\x1b[2J\x1b[H", end="")
            render(field, roles, point, state[1])
            sleep(.025)
        state = new
        print(f"Arrived {state[0]} · {MILESTONES[state[1]]}", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description="Walk the generated local rift in the terminal")
    parser.add_argument("--seed", type=int, required=True)
    args = parser.parse_args()
    if not 0 <= args.seed <= 4294967295:
        parser.error("seed outside 32-bit unsigned range")
    return play(args.seed)


if __name__ == "__main__":
    raise SystemExit(main())
