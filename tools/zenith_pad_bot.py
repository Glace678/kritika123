"""【模块职责】在本机普通练习运行一个有延迟、有动作上限的规则对手。
【上游入口与下游输出】只观察既有原生已接收位置和HP；输出同合法双席输入字。
【线程模型与不变量】单写时钟、12帧观察延迟，任意连续60帧最多三次新按键。
【安全修改指南】不是联网机器人、原版Boss、HTN或MCTS；不读取玩家按键，也不改伤害。
"""
from collections import deque
from math import hypot

from zenith_duel_axes import world_xyz
from zenith_physics_duel import controls
from zenith_pad_fisher import AdaptiveMove

DELAY = 12
PRESS_LIMIT = 3
WINDOW = 60
MIN_PRESS_GAP = 12
ATTACK_DISTANCE = .95
WARNING_TICKS = 22


def visible(actor):
    x, _, z = world_xyz(actor["position"])
    return x, z, actor["fields"]["hp"]


def direction(dx, dz):
    if abs(dx) >= abs(dz):
        return (1 if dx > 0 else -1), 0
    return 0, (1 if dz > 0 else -1)


class PracticeBot:
    def __init__(self, window, adaptive=False):
        self.window = window
        self.adaptive = AdaptiveMove() if adaptive else None
        self.clear_round()

    def clear_round(self):
        self.frames = deque(maxlen=DELAY)
        self.pressed = deque()
        self.events = []
        self.move = (0, 0)
        self.enabled = True
        self.pending = None
        self.visible_tick = None
        self.signals = []
        self.canceled_warnings = 0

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

    def mark_visible(self, tick):
        if self.pending is not None and self.visible_tick is None:
            self.visible_tick = tick
            self.signals.append(tick)

    def cancel(self):
        if self.pending is not None:
            self.canceled_warnings += 1
        self.pending, self.visible_tick = None, None

    def can_continue(self, active):
        return active and not self.window.focus_lost and self.window.focused()

    def choose(self, tick, previous, active=True):
        if not self.can_continue(active):
            self.enabled = False
            self.cancel()
        if not self.enabled:
            return 0
        self.observe(previous)
        observed, human, bot = self.frames[0]
        if tick - observed < DELAY:
            return 0
        if not human[2] or not bot[2]:
            self.cancel()
            return 0
        if self.adaptive is not None:
            self.adaptive.observe(tick, observed, human)
        if self.pending is not None:
            return self.fire(tick)
        return self.react(tick, observed, human[0] - bot[0], human[1] - bot[1])

    def fire(self, tick):
        heard = self.visible_tick
        if heard is None or tick - heard < WARNING_TICKS:
            return 0
        if not self.press(tick, self.pending, "attack"):
            return 0
        self.events[-1]["warningTick"] = heard
        self.pending, self.visible_tick = None, None
        return controls(0, 0, 1, 0, 0)

    def react(self, tick, observed, dx, dz):
        if hypot(dx, dz) <= ATTACK_DISTANCE:
            self.move = (0, 0)
            self.pending = observed
            return 0
        direct = direction(dx, dz)
        wanted = self.adaptive.direction(dx, dz, direct) if self.adaptive is not None else direct
        if wanted != self.move:
            self.move = (0, 0)
            names = {(1, 0): "east", (-1, 0): "west", (0, 1): "south", (0, -1): "north"}
            if self.press(tick, observed, names[wanted]):
                self.move = wanted
                if self.adaptive is not None:
                    self.adaptive.chosen(tick, observed, wanted, direct)
        return controls(*self.move, 0, 0, 0)

    def report(self):
        report = dict(kind="local delayed rule opponent", delayTicks=DELAY, pressLimit=PRESS_LIMIT,
                    windowTicks=WINDOW, acceptedSchedule=self.events, focusStopped=not self.enabled,
                    minimumWarningTicks=WARNING_TICKS, visibleWarnings=self.signals,
                    canceledWarnings=self.canceled_warnings)
        if self.adaptive is not None:
            report["adaptation"] = self.adaptive.report()
        return report


class TacticalBot(PracticeBot):
    """用延迟的可见施法提示尝试一次守势，不探查真人动作队列或冷却。"""

    CAST_EVENT = 2
    GUARD_DISTANCE = 1.8

    def __init__(self, window):
        super().__init__(window)
        self.public_cast = deque(maxlen=DELAY)

    def observe(self, previous):
        super().observe(previous)
        human = previous["actors"][0]["fields"]
        self.public_cast.append((previous["tick"], bool(human["event"] & self.CAST_EVENT)))

    def react(self, tick, observed, dx, dz):
        past_tick, cast = self.public_cast[0]
        # Base choose() resolves an already-visible strike before this optional tactic.
        if ((past_tick, cast) == (observed, True) and hypot(dx, dz) <= self.GUARD_DISTANCE
                and self.press(tick, observed, "guard")):
            self.move = (0, 0)
            return controls(0, 0, 4, 0, 0)
        return super().react(tick, observed, dx, dz)

    def report(self):
        result = super().report()
        result["kind"] = "local delayed movement, guard and warned strike"
        return result


class DefenseCourse(PracticeBot):
    """同一个可见预警陪练，课后逐次报告原生结果，不判定未出招或未确认命中。"""

    def __init__(self, window):
        super().__init__(window)

    def clear_round(self):
        super().clear_round()
        self.results = []
        self.armed_epoch = None

    def can_continue(self, active):
        return active and self.window.focused() and self.armed_epoch == self.window.focus_epoch

    def choose_frame(self, tick, previous, pad, report, word, sampled_epoch):
        if not self.enabled:
            return 0
        if self.armed_epoch is None:
            if word or report["events"] or report["pending"] or report["projected_request"] is not None:
                self.enabled = False
                return 0
            if sampled_epoch is None or not self.can_arm(pad, sampled_epoch):
                return 0
            # SDL 的累计失焦只在课程尚未观察任何帧时不作本轮取消依据。
            self.armed_epoch = sampled_epoch
        return self.choose(tick, previous, pad.enabled)

    def can_arm(self, pad, sampled_epoch):
        return (pad.enabled and pad.armed and pad.neutral() and self.window.focused()
                and sampled_epoch == self.window.focus_epoch)

    def accepted(self, before, after):
        if not self.events:
            return
        action = self.events[-1]
        if action["tick"] != after["tick"] or action["action"] != "attack":
            return
        prior = before["actors"][0]["fields"]
        actor = after["actors"][0]["fields"]
        opponent = after["actors"][1]["fields"]
        self.results.append(dict(tick=after["tick"], warningTick=action["warningTick"],
                                 hpBefore=prior["hp"], hpAfter=actor["hp"], guard=actor["guard"],
                                 playerEvent=actor["event"], opponentEvent=opponent["event"],
                                 evadeDelta=after["counts"]["evades"] - before["counts"]["evades"]))

    def caption(self):
        if not self.results:
            return " | Defense: Right shoulder to parry"
        row = self.results[-1]
        if row["hpAfter"] < row["hpBefore"]:
            outcome = f"Hit, {row['hpBefore'] - row['hpAfter']} HP lost"
        elif row["guard"] and row["playerEvent"] & 4 and row["evadeDelta"] == 1:
            outcome = "Parried"
        else:
            outcome = "No confirmed hit or parry"
        return f" | Defense frame {row['tick']}: {outcome}"

    def report(self):
        result = super().report()
        result["kind"] = "local timed-defense course"
        result["defenseAttempts"] = self.results
        return result
