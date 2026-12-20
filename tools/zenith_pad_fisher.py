"""【模块职责】根据延迟后的本机可见横向位移学习两个移动轴的选择权重。
【上游入口与下游输出】已接收的世界坐标差，不看当帧按键；仅提供合法走向。
【线程模型与不变量】单房顺序，概率在[.25,.75]，原生防刷时间窗独立。
【安全修改指南】两类阻尼 Fisher，不是原版Boss或Java三类策略逐位替代。
"""
from math import exp, log

DAMPING, STEP = .05, .45
MIN_MOTION, AXIS_MIN = .025, .32
MAX_LOG_ODDS = log(3.)


class AdaptiveMove:
    def __init__(self):
        self.log_odds = 0.
        self.previous = None
        self.updates = []
        self.choices = []

    @property
    def probability(self):
        return 1 / (1 + exp(-self.log_odds))

    def observe(self, tick, observed, human):
        x, z, _ = human
        prior, self.previous = self.previous, (observed, x, z)
        if prior is None or prior[0] != observed - 1:
            return
        dx, dz = abs(x - prior[1]), abs(z - prior[2])
        total = dx + dz
        if total < MIN_MOTION:
            return
        advantage = (dx - dz) / total
        before = self.probability
        f = before * (1 - before)
        # F = p(1-p)[[1,-1],[-1,1]], g = p(1-p)*A*[1,-1].
        update = f * advantage / (2 * f + DAMPING)
        log_odds = self.log_odds + 2 * STEP * update
        self.log_odds = max(-MAX_LOG_ODDS, min(MAX_LOG_ODDS, log_odds))
        self.updates.append(dict(tick=tick, observedTick=observed, advantage=advantage,
                                 fisher=f, delta=update, before=before, after=self.probability))

    def direction(self, dx, dz, direct):
        if min(abs(dx), abs(dz)) < AXIS_MIN:
            return direct
        p = self.probability
        # The bounded categorical policy uses its mode, with the original geometry breaking ties.
        if p > .5:
            return (1 if dx > 0 else -1), 0
        if p < .5:
            return 0, (1 if dz > 0 else -1)
        return direct

    def chosen(self, tick, observed, direction, geometric):
        self.choices.append(dict(tick=tick, observedTick=observed, direction=direction,
                                 geometric=geometric, pHorizontal=self.probability))

    def report(self):
        return dict(kind="two-axis damped categorical Fisher, local only", damping=DAMPING, step=STEP,
                    pHorizontal=self.probability, updates=self.updates, directions=self.choices)
