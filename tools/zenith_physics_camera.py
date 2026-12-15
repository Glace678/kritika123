# 【模块职责】用原生相机控制器驱动自有三角场景或授权 FE126 地形，按帧返回几何、画幅和角色消隐。
# 【上游入口与下游输出】physics camera 读取米制几何和弧度制操作，逐帧输出真实扫掠及可见性结果。
# 【线程模型与不变量】本地单写相机；原图只读，加载后 C 层持有独立副本，失败不伪造安全位姿。
# 【安全修改指南（供人类与轻量 AI 阅读）】地形剖分是本客户端约定，不含未提交的建筑或人物外壳。
import ctypes as ct
from itertools import chain
import struct

from zenith_physics import integer, number, vector


Word = ct.c_uint32
Real = ct.c_double
Triplet = Real * 3
WordPtr = ct.POINTER(Word)
PointPtr = ct.POINTER(Real)
HeightPtr = ct.POINTER(ct.c_float)


class Geometry(ct.Structure):
    _fields_ = [
        ("xyz", PointPtr), ("triangles", WordPtr), ("vertex_count", Word), ("face_count", Word),
        ("heights", HeightPtr), ("width", Word), ("height", Word), ("dx", Real), ("dz", Real),
    ]


class Probe(ct.Structure):
    _fields_ = [("fraction", Real), ("normal", Triplet), ("face", Word), ("tests", Word)]


class Control(ct.Structure):
    _fields_ = [
        ("first", Triplet), ("second", Triplet), ("yaw", Real), ("pitch", Real), ("length", Real),
        ("minimum", Real), ("maximum", Real), ("fov_x", Real), ("aspect", Real), ("focus", Real),
        ("seconds", Real), ("air_height", Real),
    ]


class Pose(ct.Structure):
    _fields_ = [
        ("eye", Triplet), ("length", Real), ("velocity", Real), ("yaw", Real), ("pitch", Real),
        ("slide", Real), ("live", Word),
    ]


class Frame(ct.Structure):
    _fields_ = [
        ("pivot", Triplet), ("forward", Triplet), ("primary", Real * 2), ("secondary", Real * 2),
        ("fov_x", Real), ("desired", Real), ("limit", Real), ("opacity", Real), ("avoidance", Real),
        ("whiskers", Real * 16), ("fade_mask", ct.c_uint64), ("flags", Word), ("casts", Word), ("tests", Word),
    ]


def configure(native):
    handle = ct.c_void_p
    native.kpu_camera_create.argtypes = [ct.POINTER(Geometry)]
    native.kpu_camera_create.restype = handle
    native.kpu_camera_cast.argtypes = [handle, PointPtr, PointPtr, Real, ct.POINTER(Probe)]
    native.kpu_camera_cast.restype = ct.c_int
    native.kpu_camera_step.argtypes = [handle, ct.POINTER(Control), ct.POINTER(Pose), ct.POINTER(Frame)]
    native.kpu_camera_step.restype = ct.c_int
    native.kpu_camera_release.argtypes = [handle]
    native.kpu_camera_release.restype = None
    native.kpu_camera_noise.argtypes = [ct.POINTER(ct.c_uint8), Word]
    native.kpu_camera_noise.restype = ct.c_int


def height_data(model):
    width, rows, dx, dz, at = model.terrain()
    if width * rows > 4194304:
        raise ValueError("oversized camera terrain")
    samples = (ct.c_float * (width * rows))()
    for i in range(width * rows):
        samples[i] = struct.unpack_from("<f", model.body, at + 36 * (1 + i))[0]
    return samples, width, rows, dx, dz


def geometry(data, ground=None):
    vertices = data.get("positions", [])
    faces = data.get("triangles", [])
    size = integer(len(vertices), 0, 1048576)
    count = integer(len(faces), 0, 524288)
    if any(len(tri) != 3 for tri in faces):
        raise ValueError("triangles required")
    numbers = chain.from_iterable(vector(point, 3) for point in vertices)
    xyz = (Real * (3 * size))(*numbers)
    checked = (integer(i, 0, size - 1) for i in chain.from_iterable(faces))
    indices = (Word * (3 * count))(*checked)
    terrain = (None, 0, 0, 0, 0) if ground is None else ground
    return Geometry(xyz, indices, size, count, *terrain)


def parameters(item):
    first = vector(item["first"], 3)
    second = vector(item.get("second", item["first"]), 3)
    defaults = dict(
        yaw=0, pitch=-.15, length=5, minimum=.2, maximum=30, fov_x=1.35,
        aspect=16 / 9, focus=.3 if "second" in item else 0, seconds=1 / 60, air_height=0,
    )
    values = [number(item.get(key, default)) for key, default in defaults.items()]
    return Control(first, second, *values)


def fields(state):
    output = {}
    for name, _ in state._fields_:
        value = getattr(state, name)
        output[name] = value[:] if isinstance(value, ct.Array) else value
    return output


def camera(api, data, path):
    ground = None
    digest = None
    if path:
        from p9_map_water_unlocker import Map

        model = Map(path.read_bytes())
        ground = height_data(model)
        digest = model.sha
    native = api.library
    configure(native)
    world = geometry(data, ground)
    commands = data["frames"]
    integer(len(commands), 1, 108000)
    room = native.kpu_camera_create(world)
    if not room:
        raise ValueError("camera geometry rejected")
    pose = Pose()
    output = []
    try:
        for tick, item in enumerate(commands, 1):
            result = Frame()
            status = native.kpu_camera_step(room, parameters(item), pose, result)
            if status != 1:
                raise ValueError(f"camera step {tick} rejected with status {status}")
            output.append(dict(tick=tick, pose=fields(pose), image=fields(result)))
    finally:
        native.kpu_camera_release(room)
    return dict(
        frames=output, terrain_sha256=digest, explicit_triangles=world.face_count,
        terrain_only=bool(path and not world.face_count), complete_game_scene=False,
    )
