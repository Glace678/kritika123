# 【模块职责】用原生相机控制器驱动自有三角场景或授权 FE126 地形，按帧返回几何、画幅和角色消隐。
# 【上游入口与下游输出】physics camera 读取米制几何和弧度制操作，逐帧输出真实扫掠及可见性结果。
# 【线程模型与不变量】本地单写相机；原图只读，加载后 C 层持有独立副本，失败不伪造安全位姿。
# 【安全修改指南（供人类与轻量 AI 阅读）】地形剖分是本客户端约定，不含未提交的建筑或人物外壳。
import ctypes as ct
from itertools import chain
import struct

from zenith_physics import integer, number, vector
from zenith_duel_axes import world_xyz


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
        ("slide", Real), ("live", Word), ("fit", Real),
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
    bounded = getattr(native, "kpu_camera_step_ground_domain", None)
    if bounded is not None:
        bounded.argtypes = native.kpu_camera_step.argtypes
        bounded.restype = ct.c_int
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


def surface(path):
    if path and not hasattr(path, "read_bytes"):
        from zenith_preload_ground import GroundKey

        if not isinstance(path, GroundKey):
            raise ValueError("expected a map or ground identity")
        return path.load()
    ground = None
    digest = None
    if path:
        from p9_map_water_unlocker import Map

        model = Map(path.read_bytes())
        ground = height_data(model)
        digest = model.sha
    return ground, digest


def fade_target(options):
    if "self_fade" not in options:
        return None
    request = options["self_fade"]
    if not isinstance(request, dict) or set(request) != {"height", "origin"}:
        raise ValueError("self_fade requires height and origin")
    origin = request["origin"]
    if origin not in ("top-left", "bottom-left"):
        raise ValueError("unexpected raster origin")
    return integer(request["height"], 1, 32768), int(origin == "bottom-left")


def fade_binding(mask, target):
    # JSON 数值在一些视口逻辑中只保留 53 位有效数字；从 C 层完整字拆分，不往返浮点。
    integer(mask, 0, (1 << 64) - 1)
    height, flip = target
    return dict(entry="SelfFadeMask", binding=1, words=[mask & 0xFFFFFFFF, mask >> 32, height, flip])


def camera(api, data, path):
    ground, digest = surface(path)
    native = api.library
    configure(native)
    world = geometry(data, ground)
    closed_ground = data.get("closed_ground_domain", False)
    if type(closed_ground) is not bool:
        raise ValueError("closed_ground_domain must be an explicit Boolean")
    step = native.kpu_camera_step
    if closed_ground:
        step = getattr(native, "kpu_camera_step_ground_domain", None)
        if ground is None or step is None:
            raise ValueError("closed ground mode requires an explicit height grid and native support")
    target = fade_target(data)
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
            status = step(room, parameters(item), pose, result)
            if status != 1:
                raise ValueError(f"camera step {tick} rejected with status {status}")
            image = fields(result)
            if target:
                image["self_fade"] = fade_binding(result.fade_mask, target)
            output.append(dict(tick=tick, pose=fields(pose), image=image))
    finally:
        native.kpu_camera_release(room)
    return dict(
        frames=output, terrain_sha256=digest, explicit_triangles=world.face_count,
        terrain_only=bool(path and not world.face_count), complete_game_scene=False,
    )


class DuelCamera:
    """将练习房间状态投给相机；最大回滚 10 帧，额外留两个槽保存起点和前态。"""

    def __init__(self, native, view, path, count):
        if not isinstance(view, dict):
            raise ValueError("camera requires an object")
        self.native = native
        configure(native)
        self.origin = vector(view["origin"], 3)
        self.options = dict(view)
        self.target = fade_target(view)
        self.history = [None] * 12
        self.history[0] = (0, Pose())
        self.frames = [None] * count
        self.steps = 0
        self.latest = 0
        self.hud = None
        if "viewport" in view:
            from zenith_physics_hud import DuelHud

            self.hud = DuelHud(native, view["viewport"])
        ground, self.digest = surface(path)
        self.presenter = None
        if "presentation" in view:
            from zenith_position_timeline import RemotePresentation

            self.presenter = RemotePresentation(view["presentation"], ground, count)
        self.scene = native.kpu_camera_create(geometry(view, ground))
        if not self.scene:
            raise ValueError("duel camera geometry rejected")

    def _offset(self, point):
        return [v + offset for offset, v in zip(self.origin, point)]

    def locate(self, actor):
        return self._offset(world_xyz(actor["position"]))

    def submit(self, tick, snapshot, *, orbit=None):
        prior = self.history[(tick - 1) % len(self.history)]
        if not 1 <= tick <= min(self.latest + 1, len(self.frames)) or snapshot["tick"] != tick:
            raise RuntimeError("camera correction outside saved timeline")
        if prior is None or prior[0] != tick - 1:
            raise RuntimeError("camera correction outside saved timeline")
        pose = Pose.from_buffer_copy(prior[1])
        image = Frame()
        a, b = snapshot["actors"]
        first_world = world_xyz(a["position"])
        second_world = world_xyz(b["position"])
        first = self._offset(first_world)
        second = self._offset(second_world)
        height = max(first_world[1], second_world[1])
        delayed = None
        if self.presenter:
            points = [first, second]
            delayed = self.presenter.project(tick, snapshot, points)
            first, second = points
            height = max(first[1], second[1]) - self.origin[1]
        control = dict(self.options, first=first, second=second, seconds=1. / 60., air_height=height)
        if orbit is not None:
            pitch, arm = orbit
            control["pitch"] = max(-1.5, min(1.5, control["pitch"] + pitch))
            control["length"] = max(control["minimum"], min(control["maximum"], control["length"] + arm))
        status = self.native.kpu_camera_step(self.scene, parameters(control), pose, image)
        if status == -1:
            raise ValueError("invalid duel camera input")
        frame = dict(tick=tick, status=status)
        if delayed is not None:
            frame["presentation"] = delayed
        if status == 1:
            frame.update(
                eye=pose.eye[:], yaw=pose.yaw, pitch=pose.pitch, arm=pose.length, opacity=image.opacity,
                fov_x=image.fov_x, flags=image.flags, primary=image.primary[:], secondary=image.secondary[:],
            )
            if self.target:
                frame["self_fade"] = fade_binding(image.fade_mask, self.target)
        if self.hud:
            self.hud.submit(tick, snapshot, frame)
        self.frames[tick - 1] = frame
        self.history[tick % len(self.history)] = (tick, pose)
        self.latest = tick
        self.steps += 1

    def result(self):
        if self.latest != len(self.frames):
            raise RuntimeError("camera timeline incomplete")
        return dict(
            terrain_sha256=self.digest, frames=self.frames, corrected_steps=self.steps - len(self.frames),
            rejected=sum(row["status"] != 1 for row in self.frames), original_world=False,
        )

    def close(self):
        self.native.kpu_camera_release(self.scene)
        self.scene = None


class Plan(ct.Structure):
    _fields_ = [("wxyz", Real * 16), ("pivot", Triplet), ("arm", Real), ("requested", Real)]


class Schedule(ct.Structure):
    _fields_ = [("seconds", Real), ("jerk_bound", Real), ("speed_bound", Real), ("probes", Word)]


class Image(ct.Structure):
    _fields_ = [("wxyz", Real * 4), ("eye", Triplet), ("forward", Triplet), ("up", Triplet)]


def shot_api(native):
    handle = ct.c_void_p
    native.kpu_camera_shot.restype = ct.c_int
    native.kpu_camera_shot.argtypes = [handle, ct.POINTER(Plan), ct.POINTER(handle), ct.POINTER(Schedule)]
    native.kpu_camera_sample.restype = ct.c_int
    native.kpu_camera_sample.argtypes = [handle, Real, ct.POINTER(Image)]
    native.kpu_camera_cut.restype = None
    native.kpu_camera_cut.argtypes = [handle]


def camera_take(api, data, path):
    import math

    native = api.library
    configure(native)
    shot_api(native)
    ground, digest = surface(path)
    keys = data["knots"]
    if not isinstance(keys, list) or len(keys) != 4:
        raise ValueError("expected four unit quaternions")
    rotation = (Real * 16)(*chain.from_iterable(vector(q, 4) for q in keys))
    plan = Plan(rotation, vector(data["pivot"], 3), number(data["arm"]), number(data["seconds"]))
    rate = integer(data.get("fps", 60), 15, 480)
    room = native.kpu_camera_create(geometry(data, ground))
    if not room:
        raise ValueError("scene rejected")
    handle = ct.c_void_p()
    schedule = Schedule()
    try:
        status = native.kpu_camera_shot(room, plan, ct.byref(handle), schedule)
        if status != 1:
            raise ValueError(f"shot rejected with status {status}")
        count = math.ceil(schedule.seconds * rate)
        frames = []
        image = Image()
        for i in range(count + 1):
            t = min(i / rate, schedule.seconds)
            if not native.kpu_camera_sample(handle, t, image):
                raise ValueError("time outside planned duration")
            frames.append(dict(seconds=t, **fields(image)))
        return dict(
            schedule=fields(schedule), frames=frames, fps=rate, terrain_sha256=digest, original_world=False,
        )
    finally:
        native.kpu_camera_cut(handle)
        native.kpu_camera_release(room)
