"""【模块职责】调用自有、明确选定的姿态索引；不读取或改写游戏进程、动作片、时间轴。
【上下游】宿主给索引的独立指纹、步行特征及原编号；选择结果保留真实编号、距离和访问数。
【不变量】非活动或未知状态完全旁路；场景授权不由名称或键位推断；已建树无写入。
【修改指南】查询和耗时验证分别记录；回调只输显示建议，不据此改结算。
"""

import ctypes as C
import numpy as np
from .p18_motion_features import checked

FP = C.POINTER(C.c_float)
DP = C.POINTER(C.c_double)
Q = C.c_uint32


class Row(C.Structure):
    _fields_ = [("values", C.c_float * 18), ("clip", Q), ("frame", Q)]


class Choice(C.Structure):
    _fields_ = [("clip", Q), ("frame", Q), ("cost", C.c_double), ("visited", Q)]


def bind(path, digest):
    lib = C.CDLL(str(checked(path, digest, 8 * 1024**2)))
    signatures = {
        "create": ([C.POINTER(Row), Q, FP], C.c_void_p),
        "destroy": ([C.c_void_p], None),
        "choose": ([C.c_void_p, Q, FP, C.POINTER(Choice)], C.c_int),
        "curve": ([C.c_double] * 4 + [DP], C.c_int),
        "sample": ([DP, C.c_double, C.c_double, DP], C.c_int),
        "lean": ([C.c_double] * 3 + [DP], C.c_int),
    }
    for name, (args, ret) in signatures.items():
        fn = getattr(lib, "p18_mm_" + name)
        fn.argtypes = args
        fn.restype = ret
    return lib


class Index:
    def __init__(self, lib, clips):
        self.lib = lib
        total = sum(len(c.frames) for c in clips)
        rows = (Row * total)()
        self.features = np.ascontiguousarray(
            np.concatenate([c.feature for c in clips]), dtype="f4"
        )
        floor = np.array([0.035] * 6 + [0.08] * 6 + [0.15] * 6, dtype="f4")
        self.scale = np.maximum(self.features.std(axis=0), floor).astype("f4")
        if self.features.shape != (total, 18):
            raise ValueError("motion rows must match the source frame count")
        packed = np.ctypeslib.as_array(rows)
        packed["values"] = self.features
        self.keys = []
        start = 0
        for tag, clip in enumerate(clips, 1):
            stop = start + len(clip.frames)
            packed["clip"][start:stop] = tag
            packed["frame"][start:stop] = clip.frames
            self.keys.extend((tag, int(frame)) for frame in clip.frames)
            start = stop
        self.index = lib.p18_mm_create(rows, total, self.scale.ctypes.data_as(FP))
        if not self.index:
            raise ValueError(
                "indexed motion features must be finite and uniquely identified"
            )

    def close(self):
        if self.index:
            self.lib.p18_mm_destroy(self.index)
            self.index = None

    def choose(self, mode, values):
        f = np.ascontiguousarray(values, dtype="f4")
        if f.shape != (18,):
            raise ValueError("expected exactly 18 motion features")
        result = Choice()
        rc = self.lib.p18_mm_choose(
            self.index, mode, f.ctypes.data_as(FP), C.byref(result)
        )
        if rc < 0:
            raise ValueError("malformed noncombat query")
        if not rc:
            return None
        return dict(
            clip=result.clip,
            frame=result.frame,
            cost=result.cost,
            visited=result.visited,
        )
