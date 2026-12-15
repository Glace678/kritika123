# 【模块职责】把已授权骨骼的 20 个世界标记接入固定步长披风、发束与服饰垂带求解器。
# 【上游入口与下游输出】physics cloth 接收原始关键帧或本地标记数组，输出时间轴、世界点和材料应变。
# 【线程模型与不变量】一次只持有一个角色。源样率在驱动前转成 240Hz，不以渲染末帧重复填充。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅输出自有试衣网的测量；原骨架、贴图和商业网格不随本工具提供。
import ctypes as ct
import hashlib

from zenith_physics import integer, number, vector


Real = ct.c_double
Word = ct.c_uint32
Wide = ct.c_uint64
Triplet = Real * 3
COUNT = 168
FPS = 240


class Pose(ct.Structure):
    _fields_ = [("landmarks", Triplet * 20), ("wind", Triplet), ("roll", Real)]


class Snapshot(ct.Structure):
    _fields_ = [
        ("tick", Wide), ("corrections", Wide), ("anchor_adjustments", Wide), ("recoveries", Wide),
        ("origin", Triplet), ("basis", Triplet * 3), ("tubes", (Real * 9) * 14),
        ("xyz", Triplet * COUNT), ("directors", (Real * 4) * 42),
        ("stretch", Real), ("shear", Real), ("bend", Real), ("twist", Real),
    ]


def configure(native):
    model = ct.c_void_p
    pointer = ct.POINTER(Pose)
    native.kpu_fabric_create.argtypes = [pointer]
    native.kpu_fabric_create.restype = model
    native.kpu_fabric_due.argtypes = [model, Wide, Word]
    native.kpu_fabric_due.restype = ct.c_int
    native.kpu_fabric_advance.argtypes = [model, pointer, Word]
    native.kpu_fabric_advance.restype = ct.c_int
    native.kpu_fabric_read.argtypes = [model, ct.POINTER(Snapshot), Word]
    native.kpu_fabric_read.restype = ct.c_int
    native.kpu_fabric_release.argtypes = [model]
    native.kpu_fabric_release.restype = None


def original(path, owner, row, skeleton):
    import numpy as np
    from zenith_physics_capture import LANDMARKS, capture, payload

    labels, world, meta = capture(payload(path.parent, row), skeleton, FPS)
    order = [labels.index("Bip01 " + name) for name in LANDMARKS]
    points = world[:, order][:, :, :3, 3]
    stream = np.zeros((len(world), 64), dtype=np.float64)
    stream[:, :60] = points.reshape((-1, 60))
    samples = (Pose * len(stream)).from_buffer_copy(stream.tobytes())
    meta.update(sha256=row["sha256"], owner=owner, microposes=len(stream))
    return samples, meta


def read_stream(data):
    source = data["poses"]
    count = integer(len(source), 2, 43201)
    result = (Pose * count)()
    for index, frame in enumerate(source):
        landmarks = frame["landmarks"]
        if len(landmarks) != 20:
            raise ValueError("expected twenty body points")
        values = (Triplet * 20)(*(vector(point, 3) for point in landmarks))
        wind = vector(frame.get("wind", [0, 0, 0]), 3)
        roll = number(frame.get("roll", 0))
        result[index] = Pose(values, wind, roll)
    return result


def read(native, handle):
    out = Snapshot()
    if native.kpu_fabric_read(handle, out, ct.sizeof(out)) != 1:
        raise ValueError("missing fabric state")
    return out


def advance(native, handle, poses, tick, count):
    pointer = ct.cast(ct.byref(poses, tick * ct.sizeof(Pose)), ct.POINTER(Pose))
    return native.kpu_fabric_advance(handle, pointer, count)


def render(native, handle, poses, rate):
    current = 0
    last = len(poses) - 1
    trace = hashlib.sha256()
    schedule = []
    for frame in range(1, (last * rate + FPS - 1) // FPS + 1):
        due = native.kpu_fabric_due(handle, frame, rate)
        if due <= 0:
            raise ValueError("invalid render cadence")
        count = min(due, last - current)
        status = advance(native, handle, poses, current + 1, count)
        if status != 1:
            raise ValueError(f"fabric input {current + 1}..{current + count} failed with code {status}")
        current += count
        result = read(native, handle)
        if result.tick != current:
            raise ValueError("fabric time drift")
        trace.update(bytes(result))
        schedule.append(count)
    if current != last:
        raise ValueError("incomplete fabric samples")
    return schedule, trace.hexdigest()


def cloth(api, data):
    native = api.library
    configure(native)
    poses = read_stream(data)
    response = None
    if "response" in data:
        from zenith_physics_pose import drive

        poses, response = drive(native, poses, data)
    rate = integer(data.get("fps", 60), 30, 240)
    handle = native.kpu_fabric_create(poses[0])
    if not handle:
        raise ValueError("fabric binding rejected")
    try:
        schedule, digest = render(native, handle, poses, rate)
        final = read(native, handle)
        result = dict(
            fps=rate, steps=schedule, hz=FPS, ticks=final.tick,
            state_sha256=hashlib.sha256(bytes(final)).hexdigest(),
            recoveries=final.recoveries,
            corrections=final.corrections, adjusted_anchors=final.anchor_adjustments, frames_sha256=digest,
            stretch=final.stretch, shear=final.shear, twist=final.twist, bend=final.bend,
            xyz=[list(point) for point in final.xyz], geometry="custom panel and decorative rods",
        )
        if response is not None:
            result["response"] = response
        return result
    finally:
        native.kpu_fabric_release(handle)
