"""【模块职责】显示实际本机练习双席每帧状态和近60秒唯一技能的确认伤害。
【上游入口与下游输出】只消费 SDL 的同次原生已接收快照；输出状态轨及整数和。
【线程模型与不变量】每局/焦点间隔单线程且不重复累计；未见前帧不推断命中。
【安全修改指南】不从按键猜技能、取消窗口或原版攻击盒，不向计分或战斗写入。
"""
from collections import deque
from itertools import compress

from zenith_duel_caption_view import score_changes
from zenith_pad_camera import glyph

STEPS = 96
DAMAGE_WINDOW = 60 * 60
COLORS = ((87, 214, 243), (242, 178, 57), (105, 236, 158), (177, 153, 249), (239, 126, 106))
TRACKS = ("cast", "evade/dash", "guard", "freeze", "cooldown")


def activity(actor):
    state = actor["fields"]
    return (bool(state["event"] & 2), bool(state["dash"] or state["event"] & 4),
            state["guard"] > 0, bool(state["stop"] or state["event"] & 1), state["cooldown"] > 0)


class FrameData:
    def __init__(self):
        self.clear()

    def clear(self):
        self.previous = None
        self.rows = deque(maxlen=STEPS)
        self.damage = deque()
        self.totals = [0, 0]

    def take(self, snapshot, focused):
        if not focused:
            self.clear()
            return
        tick = snapshot["tick"]
        if self.previous is not None and tick == self.previous["tick"]:
            return
        if self.previous is not None and tick != self.previous["tick"] + 1:
            self.clear()
        while self.damage and tick - self.damage[0][0] >= DAMAGE_WINDOW:
            _, seat, amount = self.damage.popleft()
            self.totals[seat] -= amount
        if self.previous is not None:
            try:
                attacks = score_changes(self.previous, snapshot)
            except ValueError:
                self.clear()
                attacks = ()
            for target, amount in attacks:
                seat = 1 - target
                self.damage.append((tick, seat, amount))
                self.totals[seat] += amount
        self.rows.append(tuple(activity(actor) for actor in snapshot["actors"]))
        self.previous = snapshot

    def draw(self, view):
        for seat, start in enumerate((32, 488)):
            view.box(start, 44, STEPS * 2, 43, (28, 39, 54))
            self.draw_tracks(view, seat, start)
            for i, digit in enumerate(str(self.totals[seat])):
                x = start + STEPS * 2 + 5 + i * 10
                glyph(view, dict(rect=(x, 47, x + 8, 61), glyph=int(digit)))

    def draw_tracks(self, view, seat, start):
        # Transpose once per seat. Adjacent equal-color SDL rectangles never overlap.
        columns = zip(*(row[seat] for row in self.rows))
        for lane, samples in enumerate(columns):
            paint_lane(view, start, 45 + lane * 8, COLORS[lane], samples)

    def caption(self):
        totals = " / ".join(map(str, self.totals))
        tracks = " ".join(TRACKS)
        return f" | Skill damage 60s {totals} | Tracks top to bottom: {tracks}"


def paint_lane(view, x, y, color, samples):
    first = end = -1
    for index in compress(range(len(samples)), samples):
        if index == end:
            end += 1
            continue
        if first >= 0:
            view.box(x + first * 2, y, (end - first) * 2, 6, color)
        first = index
        end = index + 1
    if first >= 0:
        view.box(x + first * 2, y, (end - first) * 2, 6, color)
