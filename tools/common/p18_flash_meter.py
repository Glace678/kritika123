"""【职责】无显示地评估线性 SDR 连续帧的区域亮度转折，输出一秒内大面积变化的工程代理值。
【上下游】有序时间戳与 18×32 线性 RGB 采样；按单调区段积累，不只看相邻两帧瞬时差。
【不变量】只做观察，不触发白闪提示；红色代理值与亮度分列，不宣称等同规范红闪或诊疗。
【修改指南】代理阈值不决定是否启用保护。关闭面积估计或采样失败时，主着色器限速仍生效。
"""

from collections import deque
import numpy as np
from .p18_accessible_colour import LUMA


class Channel:
    def __init__(self, shape):
        self.prev = None
        self.anchor = np.zeros(shape)
        self.dir = np.zeros(shape, dtype="i1")
        self.fired = np.zeros(shape, dtype=bool)
        self.events = deque()
        self.maximum = 0
        self.peak_area = 0.0

    def step(self, x, t, minimum, dark_cap):
        if self.prev is None:
            self.prev = x.copy()
            self.anchor = x.copy()
            return
        sign = np.sign(x - self.prev).astype("i1")
        reversal = (sign != 0) & (sign != self.dir)
        self.anchor = np.where(reversal, self.prev, self.anchor)
        self.fired[reversal] = False
        self.dir = np.where(sign == 0, self.dir, sign)
        hit = (
            (~self.fired)
            & (abs(x - self.anchor) >= minimum)
            & (np.minimum(x, self.anchor) < dark_cap)
        )
        self.fired |= hit
        self.prev = x.copy()
        positive = np.count_nonzero(hit & (self.dir > 0)) / x.size
        negative = np.count_nonzero(hit & (self.dir < 0)) / x.size
        self.peak_area = max(self.peak_area, positive, negative)
        direction = 0
        if max(positive, negative) >= 0.25:
            direction = 1 if positive >= negative else -1
        while self.events and t - self.events[0][0] >= 1:
            self.events.popleft()
        if direction and (not self.events or self.events[-1][1] != direction):
            self.events.append((t, direction))
        self.maximum = max(self.maximum, len(self.events) // 2)


class FlashAreaMeter:
    def __init__(self):
        self.last = -1.0
        self.n = 0
        self.luma = Channel((18, 32))
        self.red_proxy = Channel((18, 32))

    def update(self, grid, t):
        c = np.asarray(grid, dtype=float)
        if (
            c.shape != (18, 32, 3)
            or not np.isfinite(c).all()
            or c.min() < 0
            or c.max() > 1
        ):
            raise ValueError("expected 18x32 linear SDR sample; no display is created")
        if not np.isfinite(t) or t <= self.last:
            raise ValueError("monotone distinct seconds required")
        self.last = t
        self.n += 1
        self.luma.step(c @ LUMA, t, 0.10, 0.80)
        red = np.maximum(0, c[..., 0] - c[..., 1] - c[..., 2])
        self.red_proxy.step(red, t, 0.16, 2.0)

    def summary(self):
        return dict(
            frames=self.n,
            grid=[32, 18],
            broad_luminance_pairs_per_s=self.luma.maximum,
            broad_red_proxy_pairs_per_s=self.red_proxy.maximum,
            peak_luma_area=float(self.luma.peak_area),
            peak_red_proxy_area=float(self.red_proxy.peak_area),
            threshold_area=0.25,
            normative_conformance=False,
            never_displayed_sequence=True,
        )


def register(commands):
    p = commands.add_parser(
        "display-audit", help="不显示内容，只测已选定的线性 SDR 亮度采样流"
    )
    p.add_argument("--linear-rgb-u8", required=True, nargs=2, metavar=("RAW", "SHA256"))
    p.add_argument("--fps", required=True, type=float)
    p.set_defaults(run=run)


def run(a):
    from .p18_accessible_render import checked

    nbytes = 32 * 18 * 3
    p = checked(*a.linear_rgb_u8, nbytes * 14400)
    if p.stat().st_size % nbytes or not 10 <= a.fps <= 240:
        raise ValueError("whole 32x18 sampled frames at 10–240 Hz required")
    meter = FlashAreaMeter()
    with p.open("rb") as f:
        for i in range(p.stat().st_size // nbytes):
            meter.update(
                np.frombuffer(f.read(nbytes), dtype="u1").reshape(18, 32, 3) / 255,
                i / a.fps,
            )
    return meter.summary()
