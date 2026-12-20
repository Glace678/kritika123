"""【模块职责】在本机练习显示已确认击中、闪避、爆气的近期多样性。
【上游入口与下游输出】接受同一原生房间的前后帧，只输出 D/C/B/A 和本地文字。
【线程模型与不变量】单线程每局两席独立，严格帧序，每类每帧至多一次。
【安全修改指南】阈值跟随 PracticeStyle.java；不改胜负、动作、奖励或裁判，勿宣称位级相同。
"""
from math import log

from zenith_duel_caption_view import score_changes

EVENTS = (8, 4, 16)  # Arena Score / Evade / Escape.
HALF_LIFE, QUIET = 240, 120
GRADES = "DCBA"
CUES = ("", "Clean hit", "Clean evade", "Burst escape", "Mix it up")


def authoritative(previous, current):
    score_changes(previous, current)
    words = [actor["fields"]["event"] for actor in current["actors"]]
    for key, bit in zip(("evades", "escapes"), EVENTS[1:], strict=True):
        count = current["counts"][key] - previous["counts"][key]
        if count != sum(bool(word & bit) for word in words):
            raise ValueError("native style event disagrees with room totals")
    return words


class SeatStyle:
    def __init__(self):
        self.weights = [0., 0., 0.]
        self.tick = 0
        self.last_cue = -QUIET
        self.peak = self.grade = self.cue = self.cues = 0

    def band(self):
        total = sum(self.weights)
        if total < .8:
            return 0
        entropy = 0.
        distinct = 0
        for amount in self.weights:
            p = amount / total
            if p > 0:
                entropy -= p * log(p)
            distinct += amount >= .3
        if distinct == 3 and entropy >= .8 and total >= 3.:
            return 3
        if total >= 2.:
            return 2
        return 1

    def announce(self, event, improved):
        candidate = 0
        if event & 16:
            candidate = 3
        elif event & 4:
            candidate = 2
        elif event & 8:
            candidate = 4 if improved else 1
        if candidate and candidate != self.cue:
            self.cue, self.last_cue = candidate, self.tick
            self.cues += 1

    def observe(self, tick, event):
        if tick <= self.tick:
            raise ValueError("style frames must be strictly ordered")
        decay = .5 ** ((tick - self.tick) / HALF_LIFE)
        self.tick = tick
        self.weights = [amount * decay + bool(event & bit)
                        for bit, amount in zip(EVENTS, self.weights, strict=True)]
        self.grade = self.band()
        improved = self.grade > self.peak
        self.peak = max(self.peak, self.grade)
        if tick - self.last_cue >= QUIET:
            self.announce(event, improved)

    def report(self):
        return dict(grade=GRADES[self.grade], peak=GRADES[self.peak], cue=CUES[self.cue], announcements=self.cues)


class LiveStyle:
    def __init__(self, view):
        self.view = view
        self.seats = SeatStyle(), SeatStyle()
        self.disabled_reason = None

    def report(self):
        return [seat.report() for seat in self.seats]

    def frame(self, previous, current):
        if self.disabled_reason is not None:
            return
        try:
            events = authoritative(previous, current)
            for seat, event in zip(self.seats, events, strict=True):
                seat.observe(current["tick"], event)
        except ValueError as error:
            self.disabled_reason = str(error)
            self.view.style = ()
            return
        self.view.style = tuple((GRADES[seat.grade], CUES[seat.cue]) for seat in self.seats)
