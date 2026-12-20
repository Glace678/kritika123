"""【模块职责】在本机普通练习运行一个有延迟、有动作上限的规则对手。
【上游入口与下游输出】只观察既有原生已接收位置和HP；输出同合法双席输入字。
【线程模型与不变量】单写时钟、12帧观察延迟，任意连续60帧最多三次新按键。
【安全修改指南】不是联网机器人、原版Boss、HTN或MCTS；不读取玩家按键，也不改伤害。
"""
from collections import deque
from math import hypot

from zenith_duel_axes import world_xyz
from zenith_physics_duel import controls

DELAY = 12
PRESS_LIMIT = 3
WINDOW = 60
MIN_PRESS_GAP = 12
ATTACK_DISTANCE = .95


def visible(actor):
    x, _, z = world_xyz(actor["position"])
    return x, z, actor["fields"]["hp"]


def direction(dx, dz):
    if abs(dx) >= abs(dz):
        return (1 if dx > 0 else -1), 0
    return 0, (1 if dz > 0 else -1)


class PracticeBot:
    def __init__(self, window):
        self.window = window
        self.frames = deque(maxlen=DELAY)
        self.pressed = deque()
        self.events = []
        self.move = (0, 0)
        self.enabled = True

    def observe(self, previous):
        actors = previous["actors"]
        self.frames.append((previous["tick"], visible(actors[0]), visible(actors[1])))

    def press(self, tick, observed, action):
        while self.pressed and tick - self.pressed[0] >= WINDOW:
            self.pressed.popleft()
        if self.pressed and tick - self.pressed[-1] < MIN_PRESS_GAP:
            return False
        if len(self.pressed) >= PRESS_LIMIT:
            return False
        self.pressed.append(tick)
        self.events.append(dict(tick=tick, observedTick=observed, action=action))
        return True

    def choose(self, tick, previous):
        if self.window.focus_lost or not self.window.focused():
            self.enabled = False
        if not self.enabled:
            return 0
        self.observe(previous)
        observed, human, bot = self.frames[0]
        if tick - observed < DELAY or not human[2] or not bot[2]:
            return 0
        return self.react(tick, observed, human[0] - bot[0], human[1] - bot[1])

    def react(self, tick, observed, dx, dz):
        if hypot(dx, dz) <= ATTACK_DISTANCE:
            self.move = (0, 0)
            if self.press(tick, observed, "attack"):
                return controls(0, 0, 1, 0, 0)
            return 0
        wanted = direction(dx, dz)
        if wanted != self.move:
            self.move = (0, 0)
            names = {(1, 0): "east", (-1, 0): "west", (0, 1): "south", (0, -1): "north"}
            if self.press(tick, observed, names[wanted]):
                self.move = wanted
        return controls(*self.move, 0, 0, 0)

    def report(self):
        return dict(kind="local delayed rule opponent", delayTicks=DELAY, pressLimit=PRESS_LIMIT,
                    windowTicks=WINDOW, acceptedSchedule=self.events, focusStopped=not self.enabled)
