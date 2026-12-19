# 【模块职责】检查 FE126 地图特效的文件名、世界变换和方向光；把已有发射器映射到八米体素。
# 【上游入口与下游输出】地图依赖编译器传入已通过字节往返的 Map；输出可追踪的实例、预热引用和覆盖率。
# 【线程模型与不变量】只读且无共享状态；同类型多实例的熵也可能为零，只有实例计数为零才允许补全。
# 【安全修改指南（供人类与轻量 AI 阅读）】改字段先跑 test_zenith_effects.py，复核无特效、同类密集、无效路径、有限仿射和负坐标。

from collections import Counter, defaultdict
from math import asin, degrees, floor, isfinite, log2, sqrt
from struct import unpack_from

from p6_assets import key
from p9_sb4 import chunk_name_hash

VOXEL_METRES = 8.0


def resource_name(value):
    path = value.replace("\\", "/")
    if path.startswith("/"):
        path = path[1:]
    if path.casefold().startswith("resource/"):
        path = path[9:]
    if len(path) > 512 or any(ord(value) < 32 for value in path):
        raise ValueError("unsafe environment resource")
    return key(path).casefold()


def one(node, name):
    matches = [entry for entry in node.entries if entry.name_hash == chunk_name_hash(name)]
    if len(matches) != 1 or len(matches[0].vec_a) != 1:
        raise ValueError("expected exactly one field: " + name)
    return matches[0].vec_a[0]


def emitter_array(view):
    group = view.root.child("ExportedEffect")
    if group is None:
        raise ValueError("missing effect group")
    data = group.child("Effects")
    if data is None:
        raise ValueError("missing effect array")
    if not data.entries and not data.children:
        return data, ()
    entry = data.field("item")
    if len(data.entries) != 1 or entry is None:
        raise ValueError("unknown effect container")
    count = len(data.children)
    if count != entry.field4 or tuple(range(count)) != entry.vec_b:
        raise ValueError("unsupported emitter vector")
    if count != len(entry.vec_a) or any(x >= y for x, y in zip(entry.vec_a, entry.vec_a[1:])):
        raise ValueError("overlapping emitter data")
    return data, entry.vec_a


def filename(body, at):
    size = unpack_from("<I", body, at)[0]
    start = at + 4
    if size < 4 or size > 2048 or size % 2 or start + size > len(body):
        raise ValueError("invalid effect string extent")
    text = body[start:start + size].decode("utf-16le").removesuffix("\x00")
    name = resource_name(text)
    if not name.endswith(".effectinfo"):
        raise ValueError("unexpected effect format")
    return name


def transform(body, at):
    if unpack_from("<I", body, at)[0] != chunk_name_hash("float4x4"):
        raise ValueError("not a 4x4 matrix")
    matrix = unpack_from("<16f", body, at + 12)
    if not all(map(isfinite, matrix)) or matrix[3::4] != (0.0, 0.0, 0.0, 1.0):
        raise ValueError("expected a finite, affine transform")
    return matrix


def emitters(view):
    node, offsets = emitter_array(view)
    for index, start in enumerate(offsets):
        item = node.children[index]
        at = one(item, "Filename")
        pose = one(item, "Orientation")
        if at != start + 12 or not at < pose:
            raise ValueError("unsupported effect layout")
        path = filename(view.body, at)
        matrix = transform(view.body, pose)
        yield dict(index=index, path=path, matrix=matrix, xyz=matrix[12:15])


def sunlight(view):
    group = view.root.child("ExportedLight")
    if group is None or group.child("DirectionalLight") is None:
        return None
    light = group.child("DirectionalLight")
    x, y, z = unpack_from("<3f", view.body, one(light, "Direction"))
    magnitude = sqrt(x * x + y * y + z * z)
    if not isfinite(magnitude) or magnitude < 1e-10:
        return None
    # 光线从光源指向场景，向上的遮挡查询需沿反方向。这里只是方向，不证明有开口。
    return dict(direction=(x, y, z), elevation=degrees(asin(-y / magnitude)))


def cell(point):
    if len(point) != 3 or not all(map(isfinite, point)):
        raise ValueError("invalid point")
    return tuple(floor(value / VOXEL_METRES) for value in point)


def occupancy(rows):
    cells = defaultdict(Counter)
    for row in rows:
        cells[cell(row["xyz"])][row["path"]] += 1
    return dict(cells)


def entropy(counter):
    total = sum(counter.values())
    if not total:
        return 0.0
    probabilities = (count / total for count in counter.values() if count)
    return -sum(p * log2(p) for p in probabilities)


def effect_coverage(view):
    return coverage_rows(list(emitters(view)))


def coverage_rows(rows):
    voxels = occupancy(rows)
    names = Counter(row["path"] for row in rows)
    single = sum(1 for count in voxels.values() if entropy(count) == 0.0)
    return dict(instances=len(rows), paths=dict(names), occupied=len(voxels), zeroEntropyOccupied=single)
