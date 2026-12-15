# 【模块职责】从同一张 FE126 地图复用无名称的环境特效，先在内存中拼接，再用独立解析结果反向还原。
# 【上游入口与下游输出】显式启用地图规划才会运行；向预热报告添加前后 SHA、偏移变化和复原凭据，不写入游戏。
# 【线程模型与不变量】拒绝陌生样式、非空环境层和不安全的锚点；只变换平移，保留属性、朝向、地形和陌生字段。
# 【安全修改指南（供人类与轻量 AI 阅读）】先核对真实 SB4 类型与属性尾界，再运行 test_zenith_effect_overlay.py；字节往返不等于 D3D9 上机。

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from itertools import chain
import math
from struct import pack_into, unpack_from

from p9_map_water_unlocker import Map
from p9_sb4 import chunk_name_hash as tag
from zenith_effect_map import cell, emitter_array, emitters, one
from zenith_effect_sampler import rounded


# FE126 环境样本八字段布局；未识别的字段按定位而非猜测名称，禁止改动。
SHAPE = (
    tag("Filename"), 0x6844D, tag("Orientation"), 0x1F90C23,
    tag("Color"), 0x2D8773A, 0x26BECC3, tag("Properties"),
)
FLAGS = 0x198CE8E
MAX_COPIES = 128
MAX_GROWTH = 1 << 20


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def clear_environment(view):
    env = view.root.child("ExportedEnvironment")
    if env is None:
        return False
    layer = env.child("Effects")
    return layer is not None and not layer.entries and not layer.children


def visit(node):
    yield from node.entries
    for child in node.children:
        yield from visit(child)


def relocate(node, boundary, delta, limit):
    def moved(offset):
        if boundary <= offset < limit:
            return offset + delta
        return offset

    for field in visit(node):
        field.vec_a = tuple(map(moved, field.vec_a))


def check_record_header(body, at, expected, version=0):
    check(0 <= at <= len(body) - 12, "truncated record header")
    check(unpack_from("<III", body, at) == (expected, version, 0), "unsupported type or version")


def text_end(body, cursor, limit):
    check(0 <= cursor <= limit - 4 and limit <= len(body), "truncated text length")
    size = unpack_from("<I", body, cursor)[0]
    end = cursor + 4 + size
    check(2 <= size <= 4096 and not size % 2 and end <= limit, "property bounds")
    value = body[cursor + 4:end].decode("utf-16le")
    check(value[-1] == "\0" and "\0" not in value[:-1], "invalid string")
    return value[:-1], end


def properties(body, node, start, end):
    check_record_header(body, start, FLAGS)
    entry = node.field("item")
    check(len(node.entries) == 1 and entry is not None, "property sequence missing")
    count = len(node.children)
    check(1 <= count <= 2 and entry.field4 == count, "property count")
    check(len(entry.vec_a) == count and entry.vec_b == tuple(range(count)), "property indexes")
    cursor = start + 12
    keys = set()
    for at, child in zip(entry.vec_a, node.children):
        check(at == cursor and len(child.entries) == 2 and not child.children, "property extent")
        check_record_header(body, cursor, tag("pair"))
        check(one(child, "key") == cursor + 12, "property key")
        key, cursor = text_end(body, cursor + 12, end)
        check(key in {"Performance", "VisibilityRange"} and key not in keys, "unexpected key")
        keys.add(key)
        check(one(child, "value") == cursor, "property value")
        _, cursor = text_end(body, cursor, end)
    check(cursor == end, "unaccounted emitter bytes")


def field_layout(body, item, start, end):
    check_record_header(body, start, tag("Effect"), 1)
    check(tuple(f.name_hash for f in item.entries) == SHAPE and len(item.children) == 2, "layout")
    check(all(f.field4 == len(f.vec_a) == 1 for f in item.entries), "variable emitter layout")
    check(all(start <= p < end for f in visit(item) for p in f.vec_a), "cross-emitter offset")
    _, after_file = text_end(body, start + 12, end)
    name, pose = text_end(body, after_file, end)
    check(not name, "named emitter cannot be duplicated")
    fixed = (start + 12, after_file, pose, pose + 76, pose + 80, pose + 96, pose + 100, pose + 104)
    check(tuple(f.vec_a[0] for f in item.entries) == fixed, "non-contiguous emitter")
    check_record_header(body, pose, tag("float4x4"))
    matrix = item.children[0]
    check(len(matrix.entries) == 4 and not matrix.children, "matrix layout")
    for i in range(4):
        check(one(matrix, "Row" + str(i + 1)) == pose + 12 + i * 16, "matrix row")
    properties(body, item.children[1], pose + 104, end)
    return pose


def area(view):
    check(clear_environment(view), "extra environment layer")
    group = view.root.child("ExportedEffect")
    begin = one(view.root, "ExportedEffect")
    check_record_header(view.body, begin, tag("ExportedEffect"), 1)
    check(len(group.entries) == len(group.children) == 1, "ambiguous effect group")
    check(one(group, "Effects") == begin + 12, "group layout")
    check_record_header(view.body, begin + 12, tag("array"))
    data, starts = emitter_array(view)
    check(starts and starts[0] == begin + 24, "no effect block")
    offsets = chain.from_iterable(f.vec_a for f in view.root.entries)
    end = min((a for a in offsets if a > begin), default=len(view.body))
    check(starts[-1] < end, "truncated effect block")
    for sibling in view.root.children:
        if sibling is not group:
            check(not any(begin <= a < end for f in visit(sibling) for a in f.vec_a), "offset alias")
    return data, starts, end


def copy_with_pose(view, data, starts, end, source, target, point):
    start = starts[source]
    stop = (starts + (end,))[source + 1]
    check(0 < stop - start <= 8192, "emitter too large")
    item = deepcopy(data.children[source])
    pose = field_layout(view.body, item, start, stop)
    changed = view.body[start:stop]
    pack_into("<3f", changed, pose + 60 - start, *point)
    relocate(item, start, target - start, stop)
    return item, changed


@dataclass(frozen=True)
class Insert:
    donor: int
    xyz: tuple


def check_points(rows, planned):
    points = [v["xyz"] for v in rows]
    keys = {cell(p) for p in points}
    for item in planned:
        check(type(item.donor) is int and 0 <= item.donor < len(rows), "invalid donor")
        check(rounded(item.xyz) == item.xyz, "position would change precision")
        check(cell(item.xyz) not in keys, "occupied")
        check(all(math.dist(p, item.xyz) >= 6.0 for p in points), "spacing")
        keys.add(cell(item.xyz))
        points.append(item.xyz)


def update_block(view, data, starts, nodes, left, right, payload):
    size = len(view.body)
    delta = len(payload) - (right - left)
    check(0 < abs(delta) <= MAX_GROWTH, "unreasonable growth")
    relocate(view.root, right, delta, size)
    view.body[left:right] = payload
    pack_into("<I", view.body, 4, len(view.body))
    items = data.field("item")
    items.vec_a = tuple(starts)
    items.vec_b = tuple(range(len(starts)))
    items.field4 = len(starts)
    data.children[:] = nodes


def build(raw, source_sha, planned):
    check(1 <= len(planned) <= MAX_COPIES, "invalid batch")
    view = Map(raw)
    check(view.sha == source_sha, "stale plan")
    rows = list(emitters(view))
    check_points(rows, planned)
    data, starts, end = area(view)
    nodes = list(data.children)
    offsets = list(starts)
    encoded = bytearray()
    for job in planned:
        position = end + len(encoded)
        clone, payload = copy_with_pose(view, data, starts, end, job.donor, position, job.xyz)
        nodes.append(clone)
        offsets.append(position)
        encoded.extend(payload)
    update_block(view, data, offsets, nodes, end, end, encoded)
    return view.dump()


def restore(compiled, expected_compiled, source_sha, count):
    check(sha256(compiled).hexdigest() == expected_compiled, "overlay changed")
    candidate = Map(compiled)
    data, starts, end = area(candidate)
    check(type(count) is int and 1 <= count < len(starts), "invalid original count")
    check(len(starts) - count <= MAX_COPIES, "oversize rollback")
    update_block(candidate, data, starts[:count], data.children[:count], starts[count], end, b"")
    output = candidate.dump()
    check(sha256(output).hexdigest() == source_sha, "rollback mismatch")
    return output


def audit(view, additions):
    if not additions:
        return dict(result="unmodified", restored=view.sha)
    check(len(additions) <= MAX_COPIES, "too many insertions")
    jobs = [Insert(p["support"]["template"], tuple(p["xyz"])) for p in additions]
    raw = view.dump()
    output = build(raw, view.sha, jobs)
    result = Map(output)
    old = list(emitters(view))
    now = list(emitters(result))
    check(now[:len(old)] == old and len(old) + len(jobs) == len(now), "emitter mismatch")
    for item, before, after in zip(jobs, additions, now[len(old):]):
        check(after["path"] == old[item.donor]["path"] == before["effect"], "wrong texture owner")
        check(after["matrix"][:12] == old[item.donor]["matrix"][:12], "basis changed")
        check(after["xyz"] == item.xyz, "pose not preserved")
    restored = restore(output, result.sha, view.sha, len(old))
    check(restored == raw, "rollback mismatch")
    return dict(result="in_memory_only", sha256=result.sha, bytes=len(output),
                added=len(jobs), restored=sha256(restored).hexdigest(), nativeVerified=False)
