# 【模块职责】把自有 C++20 姿态、镜头与丝带算子接入统一命令及原有离线特效管线。
# 【上游入口与下游输出】physics blend / spring / trail 读取本地 JSON，输出完整采样或更新状态。
# 【线程模型与不变量】每次命令独占状态，不改写源轨迹，不把连续峰值当作显示帧尾实际采样。
# 【安全修改指南（供人类与轻量 AI 阅读）】位移用米、角度用弧度、时间用秒；改变通道顺序须复核 ctypes 布局。
import ctypes as ct

from zenith_physics import Vector, integer, number, vector


class Sample(ct.Structure):
    _fields_ = [
        ("center", ct.c_double * 3), ("tangent", ct.c_double * 3), ("normal", ct.c_double * 3),
        ("left", ct.c_double * 3), ("right", ct.c_double * 3), ("time", ct.c_double),
        ("distance", ct.c_double),
    ]


def blend(native, data):
    function = native.kpu_blend
    function.restype = ct.c_int
    function.argtypes = [ct.c_double] * 4 + [Vector]
    out = (ct.c_double * 4)()
    args = [number(data[key]) for key in ("initial", "velocity", "window", "elapsed")]
    if not function(*args, out):
        raise ValueError("infeasible or invalid monotone blend")
    return dict(value=out[0], velocity=out[1], acceleration=out[2], effective=out[3], shortened=out[3] < args[2])


def spring(native, data):
    function = native.kpu_camera_spring
    function.restype = ct.c_int
    function.argtypes = [Vector, Vector, ct.c_double, Vector]
    state = vector(data["state"], 8)
    kick = vector(data["kick"], 4)
    peak = (ct.c_double * 4)()
    if not function(state, kick, number(data["seconds"]), peak):
        raise ValueError("invalid spring channels or duration")
    return dict(state=state[:], signed_peak_per_channel=peak[:])


def trajectory(native, points, up, rate, intervals, half_width, source_rate=None):
    function = native.kpu_ribbon if source_rate is None else native.kpu_ribbon_keys
    function.restype = ct.c_int
    function.argtypes = [
        Vector, ct.c_uint32, Vector, ct.c_uint32, ct.c_uint32, ct.c_double, ct.POINTER(Sample), ct.c_uint32,
    ]
    if not isinstance(points, list) or not 2 <= len(points) <= 4096:
        raise ValueError("expected 2..4096 control points")
    integer(intervals, len(points) - 1, 65535)
    integer(rate, 240, 480)
    flat = []
    for point in points:
        flat.extend(vector(point, 3))
    xyz = (ct.c_double * len(flat))(*flat)
    samples = (Sample * (intervals + 1))()
    parameter = intervals
    if source_rate is not None:
        parameter = integer(source_rate, 1, 480)
        if rate % parameter or intervals != (len(points) - 1) * (rate // parameter):
            raise ValueError("source rate and interval count disagree")
    if not function(xyz, len(points), vector(up, 3), rate, parameter, number(half_width), samples, len(samples)):
        raise ValueError("invalid rate, width or singular curve")
    return samples


def trail(native, data):
    rate = data["rate"]
    samples = trajectory(native, data["points"], data["up"], rate, data["intervals"], data["half_width"],
                         data.get("source_rate"))
    rows = [
        dict(time=row.time, distance=row.distance, center=row.center[:], tangent=row.tangent[:],
             normal=row.normal[:], left=row.left[:], right=row.right[:]) for row in samples
    ]
    return dict(rate=rate, samples=rows)


def motion(api, name, data):
    actions = {"blend": blend, "spring": spring, "trail": trail}
    return actions[name](api.library, data)
