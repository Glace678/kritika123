# 【模块职责】把自有闭合物件或当前室内真实碎块交给同一个双侧剖面引擎，返回局部顶点、属性及封盖统计。
# 【上游入口与下游输出】physics slice 或 slice-room 加载显式提供的本地桥；不读写商业素材或存档。
# 【线程模型与不变量】每次持有单份网格句柄，在释放前拷出两个独立顶点池；错误时不生成半成品。
# 【安全修改指南（供人类与轻量 AI 阅读）】使用真实拓扑索引；不得把自动补洞后的几何标记为原始闭合模型。
import ctypes as ct

from zenith_physics import integer, vector

Word = ct.c_uint32
Vec = ct.c_double * 3
Face = Word * 3
Handle = ct.c_void_p


class Vertex(ct.Structure):
    _fields_ = [("xyz", Vec), ("normal", Vec), ("tangent", Vec), ("uv", ct.c_double * 2)]


class Part(ct.Structure):
    _fields_ = [
        ("vertices", ct.POINTER(Vertex)), ("triangles", ct.POINTER(Face)),
        ("vertex_count", Word), ("triangle_count", Word), ("cap_begin", Word), ("euler", ct.c_int32),
        ("loops", Word), ("holes", Word), ("perturbed", Word), ("reserved", Word),
        ("normal", Vec), ("tangent", Vec), ("volume", ct.c_double),
        ("original_volume", ct.c_double), ("relative_error", ct.c_double),
    ]


class Piece(ct.Structure):
    _fields_ = [
        ("vertices", Word), ("faces", Word), ("neighbors", Word), ("volume", ct.c_float),
        ("position", Vec), ("quaternion", ct.c_double * 4), ("residual", ct.c_double * 4),
        ("xyz", Vec * 64), ("tri", Face * 128),
    ]


def signature(native, name, result, *types):
    api = getattr(native, "kpu_" + name)
    api.restype = result
    api.argtypes = types


def configure(native):
    signature(native, "mesh_slice", ct.c_int, ct.POINTER(Vertex), Word, ct.POINTER(Face), Word,
              ct.POINTER(ct.c_double), ct.POINTER(Handle))
    signature(native, "mesh_part", ct.c_int, Handle, Word, ct.POINTER(Part), Word)
    signature(native, "mesh_release", None, Handle)


def prepare(data):
    points, triangles = data["positions"], data["triangles"]
    if not isinstance(points, list) or not isinstance(triangles, list):
        raise ValueError("indexed arrays required")
    integer(len(points), 4, 65535)
    integer(len(triangles), 4, 131072)
    vertices = (Vertex * len(points))()
    faces = (Face * len(triangles))()
    for index, point in enumerate(points):
        vertices[index].xyz = vector(point, 3)
    for label, key, width in (("normals", "normal", 3), ("tangents", "tangent", 3), ("uv", "uv", 2)):
        if label in data:
            if not isinstance(data[label], list) or len(data[label]) != len(points):
                raise ValueError(f"attribute count mismatch: {label}")
            for index, values in enumerate(data[label]):
                setattr(vertices[index], key, vector(values, width))
    for index, triangle in enumerate(triangles):
        if not isinstance(triangle, list) or len(triangle) != 3:
            raise ValueError("triangles must have three vertex indices")
        faces[index] = Face(*(integer(i, 0, len(points) - 1) for i in triangle))
    return vertices, faces


def part(native, handle, side):
    view = Part()
    if not native.kpu_mesh_part(handle, side, ct.byref(view), ct.sizeof(view)):
        raise RuntimeError("mesh view unavailable")
    vertices = view.vertices[:view.vertex_count]
    return dict(
        positions=[p.xyz[:] for p in vertices], normals=[p.normal[:] for p in vertices],
        tangents=[p.tangent[:] for p in vertices], uv=[p.uv[:] for p in vertices],
        triangles=[tri[:] for tri in view.triangles[:view.triangle_count]],
        cap_begin=view.cap_begin, cap_normal=view.normal[:], cap_tangent=view.tangent[:],
        euler=view.euler, loops=view.loops, holes=view.holes, perturbed=view.perturbed,
        volume=view.volume, original_volume=view.original_volume, relative_error=view.relative_error,
    )


def split(native, vertices, faces, plane):
    configure(native)
    handle = Handle()
    status = native.kpu_mesh_slice(vertices, len(vertices), faces, len(faces), plane, ct.byref(handle))
    if status != 1:
        reasons = {
            0: "invalid geometry", -1: "not a closed oriented manifold", -2: "plane misses",
            -3: "cannot seal both sides", -4: "volume error", -5: "insufficient memory",
        }
        raise ValueError(reasons.get(status, "mesh slice rejected"))
    try:
        return dict(lower=part(native, handle, 0), upper=part(native, handle, 1))
    finally:
        native.kpu_mesh_release(handle)


def active_pieces(native, seed):
    signature(native, "create", Handle, Word)
    signature(native, "release", None, Handle)
    signature(native, "step", ct.c_int, Handle)
    signature(native, "metric", ct.c_uint64, Handle, ct.c_int)
    signature(native, "shard", ct.c_int, Handle, Word, ct.POINTER(Piece), Word)
    room = native.kpu_create(seed)
    if not room:
        raise RuntimeError("cannot create room")
    try:
        for _ in range(180):
            if not native.kpu_step(room):
                raise RuntimeError("invalid native frame")
            count = native.kpu_metric(room, 13)
            if count:
                break
        if not 1 <= count <= 32:
            raise RuntimeError("no valid fracture")
        pieces = [Piece() for _ in range(count)]
        for index, piece in enumerate(pieces):
            if not native.kpu_shard(room, index, ct.byref(piece), ct.sizeof(piece)):
                raise RuntimeError("invalid room fragment")
        return native.kpu_metric(room, 0), pieces
    finally:
        native.kpu_release(room)


def geometry(piece):
    points = [p[:] for p in piece.xyz[:piece.vertices]]
    triangles = [tri[:] for tri in piece.tri[:piece.faces]]
    return dict(positions=points, triangles=triangles)


def slice_mesh(api, data, room):
    plane = vector(data["plane"], 4)
    native = api.library
    if not room:
        return split(native, *prepare(data), plane)
    seed = integer(data["seed"], 0, 2**32 - 1)
    tick, pieces = active_pieces(native, seed)
    index = integer(data["piece"], 0, len(pieces) - 1)
    piece = pieces[index]
    result = split(native, *prepare(geometry(piece)), plane)
    result.update(seed=seed, tick=tick, piece=index, piece_count=len(pieces), residual=piece.residual[:],
                  position=piece.position[:], quaternion=piece.quaternion[:], neighbor_mask=piece.neighbors)
    return result
