"""【模块职责】读取原生普通道场实际检查点；不推断离线片段里未保存的布局。
【上游入口与下游输出】接已接收本机房间与计分状态，输出 SDL 标记和测试用只读数据。
【线程模型与不变量】同一模拟线程步进后才读；读函数不写房间，不把旧标记移到新位置。
【安全修改指南】零延迟本机模式仅检查当前点，绝不声称为扫掠 OBB 或原版判定体积。
"""
import ctypes as ct

from zenith_duel_caption_view import score_changes

XYZ = ct.c_double * 3
CAST, EVADE = 2, 4
VERTICAL, MATCHED, PROTECTED = 1, 2, 4
COLORS = {"hit": (86, 196, 255), "guard": (255, 204, 73), "evade": (255, 204, 73),
          "miss": (198, 196, 215), "no score": (198, 196, 215)}


class Span(ct.Structure):
    _fields_ = [("first_tick", ct.c_uint64), ("last_tick", ct.c_uint64),
                ("relative_from", XYZ), ("relative_to", XYZ), ("time", XYZ), ("flags", ct.c_uint32)]


def classify(target, scores, evade_delta, flags, seat):
    if seat in scores:
        return "hit"
    if flags & MATCHED and flags & PROTECTED and target["event"] & EVADE and evade_delta > 0:
        return "guard" if target["guard"] else "evade"
    if not flags & MATCHED:
        return "miss"
    return "no score"


class StrikeProbe:
    def __init__(self, library):
        self.native = getattr(library, "kpu_duel_strike_span", None)
        if self.native is None:
            raise ValueError("local strike probe native ABI unavailable")
        self.native.argtypes = (ct.c_void_p, ct.c_uint32, ct.c_uint32, ct.POINTER(Span))
        self.native.restype = ct.c_int

    def read(self, handle, before, current):
        actors = current["actors"]
        if not any(actor["fields"]["event"] & CAST for actor in actors):
            return []
        scores = dict(score_changes(before, current))
        evade_delta = current["counts"]["evades"] - before["counts"]["evades"]
        output = []
        for seat, source in enumerate(actors):
            if not source["fields"]["event"] & CAST or source["fields"]["lag"]:
                continue
            exact = Span()
            if not self.native(handle, seat, 0, ct.byref(exact)):
                continue
            if exact.first_tick != current["tick"] or exact.last_tick != current["tick"]:
                continue
            target = 1 - seat
            outcome = classify(actors[target]["fields"], scores, evade_delta, exact.flags, target)
            output.append(dict(tick=current["tick"], castSeat=seat, target=target,
                               relative=list(exact.relative_to), outcome=outcome))
        return output


def paint_strike(view, snapshot, frame, row):
    seat = row["target"]
    point = view.locate(snapshot["actors"][seat], seat, frame)
    if point is None:
        return
    x, y = point
    view.color(COLORS[row["outcome"]])
    for start, end in (((x - 11, y), (x - 3, y)), ((x + 3, y), (x + 11, y)),
                       ((x, y - 11), (x, y - 3)), ((x, y + 3), (x, y + 11))):
        view.line(start, end)
