"""【模块职责】从真实原生回溯房间取受击检查样本，输出只读逐帧道场几何。
【上游入口与下游输出】固定摘要的已接收动作、同一房间历史查询；输出相对线段、裁剪时间与已有结果。
【线程模型与不变量】逐步查询，不写房间；横向区间只作说明，绝不覆盖原生命中判定。
【安全修改指南】不是原版技能 OBB、人体胶囊或线上延迟，勿从最终角色坐标重造回溯。
"""
import ctypes as ct
from hashlib import sha256
from math import sqrt

from zenith_duel_axes import world_xyz
from zenith_duel_caption_view import score_changes
from zenith_pad_strike_probe import CAST, EVADE, MATCHED, PROTECTED, VERTICAL, StrikeProbe, Span
from zenith_physics_duel import SIZE, decode


def horizontal(first, last, radius):
    x, _, z = first
    dx, dz = last[0] - x, last[2] - z
    speed = dx * dx + dz * dz
    if speed == 0:
        return [0., 1.] if x * x + z * z <= radius * radius else None
    cross = x * dz - z * dx
    inside = radius * radius - cross * cross / speed
    if inside < 0:
        return None
    center = -(x * dx + z * dz) / speed
    width = sqrt(inside / speed)
    lo, hi = max(0., center - width), min(1., center + width)
    return [lo, hi] if lo <= hi else None


def past(native, handle, tick):
    raw = (ct.c_uint8 * SIZE)()
    if native.kpu_duel_history(handle, tick, raw, SIZE) != SIZE:
        raise ValueError("native historical strike frame unavailable")
    row = decode(bytes(raw))
    if row["tick"] != tick:
        raise ValueError("native historical strike frame differs")
    return row


def segment(native, handle, probe, age, seat, radius):
    row = Span()
    if not probe(handle, seat, age, ct.byref(row)):
        return None
    if row.first_tick > row.last_tick or row.last_tick - row.first_tick > 1:
        raise ValueError("native strike sample time differs")
    anchor = world_xyz(past(native, handle, row.last_tick)["actors"][seat]["position"])
    start, end = list(row.relative_from), list(row.relative_to)
    vertical = list(row.time[:2]) if row.flags & VERTICAL else None
    closest = row.time[2] if vertical is not None else None
    return dict(first=row.first_tick, last=row.last_tick, anchor=anchor, relativeFrom=start, relativeTo=end,
                vertical=vertical, horizontal=horizontal(start, end, radius), closest=closest,
                matched=bool(row.flags & MATCHED), protected=bool(row.flags & PROTECTED))


def outcome(samples, evaded, scored_seat):
    if scored_seat:
        return "hit"
    if not any(row["matched"] for row in samples):
        return "miss"
    if evaded and any(row["protected"] for row in samples):
        return "protected"
    return "matched-no-score"


class StrikeFrames:
    def __init__(self, native, radius, frame_record):
        self.native_probe = StrikeProbe(native).native
        self.frame_record = frame_record
        self.radius = radius
        self.before = None
        self.frames = []
        self.raw = sha256()

    def sample_actor(self, native, handle, frame, seat, scores, evades):
        source = frame["actors"][seat]["fields"]
        samples = []
        for age in range(source["lag"] + 1):
            row = segment(native, handle, self.native_probe, age, seat, self.radius)
            if row is None:
                break
            if row["last"] != frame["tick"] - age:
                raise ValueError("native strike rewind sample order differs")
            samples.append(row)
        target = frame["actors"][1 - seat]["fields"]
        result = outcome(samples, evades > 0 and target["event"] & EVADE, 1 - seat in scores)
        if not samples:
            result = "unconfirmed"
        return dict(caster=seat, outcome=result, samples=samples)

    def __call__(self, native, handle, tick, raw):
        frame = decode(raw)
        if tick != frame["tick"] or tick != len(self.frames) + 1:
            raise ValueError("native strike source sequence differs")
        prior = self.before if self.before is not None else past(native, handle, 0)
        scores = dict(score_changes(prior, frame))
        evades = frame["counts"]["evades"] - prior["counts"]["evades"]
        row = self.frame_record(raw)
        row["strikes"] = [
            self.sample_actor(native, handle, frame, seat, scores, evades)
            for seat, actor in enumerate(frame["actors"]) if actor["fields"]["event"] & CAST
        ]
        self.frames.append(row)
        self.before = frame
        self.raw.update(raw)
