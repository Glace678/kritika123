"""【模块职责】将两段独立、已核准步行在同一局部坐标下比较；展示留出姿态而不替代原帧钟。
【上下游】命令行/工坊宿主固定已核验库、训练和另段观测；网页只选记录编号和模式。
【不变量】纯展示：未知与战斗保留原片。任何一维零穿越无法兼容二阶入边界就暂缓切换。
【修改指南】平面脚跟是观察量，不能据此假造骨骼姿态、原版关节或无滑脚成绩。
"""

import ctypes as C
import numpy as np
from .p18_motion_features import make_features
from .p18_motion_match import bind, Index

D = C.c_double
MODE = {"walk": 1, "combat": 2, "unknown": 0}


def local_heels(clip, i):
    p = clip.pose[i]
    # Use the measured hip axis, even if the recording is mirrored in laboratory coordinates.
    axes = p[6:10].reshape(2, 2)
    return (p[2:6].reshape(2, 2) - p[:2]) @ axes.T


def view(clip, i):
    return dict(
        frame=int(clip.frames[i]),
        heels=local_heels(clip, i).tolist(),
        path=clip.feature[i, :6].reshape(3, 2).tolist(),
    )


def foot_derivatives(clip, i):
    if (
        i <= 0
        or i + 1 >= len(clip.frames)
        or int(clip.frames[i + 1]) - int(clip.frames[i - 1]) != 2
    ):
        return None
    prev, now, nxt = (local_heels(clip, k).ravel() for k in (i - 1, i, i + 1))
    rate = clip.report["rate_hz"]
    return np.array((now, 0.5 * (nxt - prev) * rate, (nxt + prev - 2 * now) * rate**2))


def curves(lib, old, new):
    if old is None or new is None:
        return {"state": "defer-boundary"}
    offsets = old - new
    for t in (0.22, 0.2, 0.18, 0.16, 0.14, 0.12, 0.10, 0.08):
        polynomials = []
        for values in offsets.T:
            coeff = (D * 6)()
            if lib.p18_mm_curve(*values, t, coeff) != 1:
                break
            polynomials.append(coeff)
        else:
            return {
                "state": "C2",
                "seconds": t,
                "coeff": [list(x) for x in polynomials],
            }
    return {"state": "defer-incompatible"}


class Room:
    def __init__(self, inputs):
        lib, lsha, train, tsha, observe, osha = inputs
        if tsha == osha:
            raise ValueError("use a second observation, not the same recording")
        self.lib = bind(lib, lsha)
        self.train = make_features(train, tsha)
        self.observe = make_features(observe, osha)
        self.index = Index(self.lib, [self.train])
        self.train_ix = {int(frame): i for i, frame in enumerate(self.train.frames)}

    def metadata(self):
        return dict(
            train=self.train.report,
            holdout=self.observe.report,
            dimensions=18,
            axes="forward,right",
            feature_order="3 future XY, 3 future direction XY, L/R heel planar velocity, pelvis planar velocity",
            owner="visual observation only; no original animation or gameplay clock",
        )

    def at(self, i, mode):
        if not 0 <= i < len(self.observe.frames) or mode not in MODE:
            raise ValueError("unknown observation or mode")
        observed = view(self.observe, i)
        match = self.index.choose(MODE[mode], self.observe.feature[i])
        if match is None:
            return dict(
                mode=mode,
                index=i,
                observed=observed,
                match=None,
                transition={"state": "bypass"},
            )
        j = self.train_ix[match["frame"]]
        transition = curves(
            self.lib, foot_derivatives(self.observe, i), foot_derivatives(self.train, j)
        )
        match["pose"] = view(self.train, j)
        return dict(
            mode=mode, index=i, observed=observed, match=match, transition=transition
        )

    def close(self):
        self.index.close()


def register(commands):
    p = commands.add_parser(
        "motion-room", help="两段已授权非战斗步行的姿态匹配；不接原版战斗"
    )
    p.add_argument("--library", required=True, nargs=2, metavar=("FILE", "SHA256"))
    p.add_argument("--index", required=True, nargs=2, metavar=("TRC", "SHA256"))
    p.add_argument("--observe", required=True, nargs=2, metavar=("TRC", "SHA256"))
    p.add_argument("--row", type=int, default=0)
    p.add_argument("--mode", choices=tuple(MODE), default="walk")
    p.set_defaults(run=run)


def run(args):
    room = Room((*args.library, *args.index, *args.observe))
    try:
        return {"scope": room.metadata(), "observation": room.at(args.row, args.mode)}
    finally:
        room.close()
