"""【模块职责】由本机练习实际世界速度驱动作者滑橇坐骑的视觉倾斜。
【上游入口与下游输出】已接收的 DUL1 速度、画面中的角色锚点和固定 60Hz。
【线程模型与不变量】一帧一测；失焦、停下、新局均回正，不改任何物理状态。
【安全修改指南】不用原版坐骑或玩家档案；轮廓只用于 Linux 首方练习预览。
"""

from math import atan, atan2, cos, hypot, radians, sin

from zenith_duel_axes import world_xyz

LEFT_STICK = 7  # SDL_CONTROLLER_BUTTON_LEFTSTICK，未绑定给原有技能槽。
COLOR = (252, 192, 62)
MAX_LEAN = radians(20)
GRAVITY = 9.81
MIN_SPEED = .10
# 作者滑橇侧视线框：甲板、两条滑轨与垂直支撑。这些是显示像素，不是碰撞尺寸。
LINES = (((-18, -4), (18, -4)), ((-22, 4), (22, 4)), ((-19, 8), (19, 8)),
         ((-12, -4), (-12, 8)), ((12, -4), (12, 8)), ((-22, 4), (-18, -4)), ((22, 4), (18, -4)))


def velocity(actor):
    x, _, z = world_xyz(actor["velocity"])
    return x, z


def tilt(before, now):
    x, z = now
    prior_x, prior_z = before
    speed = hypot(x, z)
    if speed < MIN_SPEED or hypot(prior_x, prior_z) < MIN_SPEED:
        return 0.
    change = atan2(prior_x * z - prior_z * x, prior_x * x + prior_z * z)
    angle = atan(speed * change * 60 / GRAVITY)
    return max(-MAX_LEAN, min(MAX_LEAN, angle))


class MountLean:
    def __init__(self, toggle=False):
        self.active = not toggle
        self.held = True
        self.clear_motion()

    def clear_motion(self):
        self.last_tick = None
        self.last_velocity = (0., 0.)
        self.angle = 0.

    def toggle_button(self, down, focused):
        if not focused:
            self.active = False
            self.held = True
            self.clear_motion()
            return
        if down and not self.held:
            self.active = not self.active
            self.clear_motion()
        self.held = down

    def observe(self, snapshot, focused):
        now = velocity(snapshot["actors"][0])
        tick = snapshot["tick"]
        self.angle = 0.
        if focused and self.last_tick == tick - 1:
            self.angle = tilt(self.last_velocity, now)
        self.last_tick = tick if focused else None
        self.last_velocity = now

    def draw(self, view, at):
        sine, cosine = sin(self.angle), cos(self.angle)
        cx, cy = at

        def position(point):
            x, y = point
            return round(cx + cosine * x - sine * y), round(cy + sine * x + cosine * y)

        view.color(COLOR)
        for start, end in LINES:
            view.line(position(start), position(end))
