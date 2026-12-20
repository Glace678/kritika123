"""【模块职责】绑定作者地图物件与同一 CHD 包中的明确 FE126 静态网格。
【上游入口与下游输出】固定地图和本机 sidecar，输出经明确作者刚体位姿处理的顶点索引。
【线程模型与不变量】只在当前地图解析时读取，不保存旧图或退回本机散文件。
【安全修改指南】不解读 .modelinfo；只接受作者声明且与原矩阵一致的竖轴四分之一转，不支持缩放；摘要或索引失配拒绝整次显示。
"""
from base64 import b64encode
from hashlib import sha256
import json
from math import isfinite
import re
from struct import unpack_from

from kritika_client_toolkit.fast_streaming.chd_hash import canonical
from kritika_skin_addon import parse_mesh_bytes
from p9_texture_budget_auditor import inspect as inspect_dds

MESH_LIMIT = 128 * 1024
POSE = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
UPRIGHT = (
    POSE,
    (0, 0, 1, 0, 0, 1, 0, 0, -1, 0, 0, 0),
    (-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, -1, 0),
    (0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0),
)


def unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate authored mesh field")
    return value


def binding(row, maps, rigid=False):
    fields = {"map", "mapSha256", "index", "object", "mesh", "meshSha256"}
    optional = {"texture", "reflector", "surface"}
    if rigid:
        optional.add("yawQuarterTurns")
    if not isinstance(row, dict) or set(row) - optional != fields:
        raise ValueError("authored mesh entry format")
    pair = row["map"], row["mapSha256"]
    index, object_key, mesh, digest = (row[key] for key in ("index", "object", "mesh", "meshSha256"))
    if pair not in maps or type(index) is not int or not 0 <= index < 4096:
        raise ValueError("authored mesh requires a verified map and placement")
    if not isinstance(object_key, str) or not object_key or len(object_key) > 512:
        raise ValueError("authored placement name")
    if not isinstance(mesh, str) or mesh != canonical(mesh) or not mesh.endswith(".mesh"):
        raise ValueError("authored mesh key")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("authored mesh digest")
    texture = texture_binding(row["texture"]) if "texture" in row else None
    reflector = row.get("reflector", False)
    if type(reflector) is not bool or (reflector and texture is None):
        raise ValueError("author reflector requires a bound texture")
    surface = row.get("surface")
    if surface is not None and (surface != "author-mud" or texture is None):
        raise ValueError("Author mud requires an explicitly bound terrain texture")
    yaw = row.get("yawQuarterTurns")
    if "yawQuarterTurns" in row and (type(yaw) is not int or not 0 <= yaw < len(UPRIGHT)):
        raise ValueError("Expected explicit authored upright quarter turns in 0..3")
    return pair, index, object_key, mesh, digest, texture, reflector, surface, yaw


def texture_binding(row):
    if not isinstance(row, dict) or set(row) != {"key", "sha256", "width", "height", "uv"}:
        raise ValueError("authored texture entry format")
    key, digest, width, height, uv = (row[k] for k in ("key", "sha256", "width", "height", "uv"))
    if not isinstance(key, str) or key != canonical(key) or not key.endswith((".rgba", ".dds")):
        raise ValueError("expected a canonical RGBA or DXT1 DDS texture key")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("authored texture digest")
    if any(type(n) is not int or not 1 <= n <= 64 for n in (width, height)):
        raise ValueError("authored texture dimensions")
    if not isinstance(uv, list) or not 1 <= len(uv) <= 1024 or not all(uv_pair(point) for point in uv):
        raise ValueError("authored texture UV bounds")
    return key, digest, width, height, uv


def uv_pair(point):
    return (isinstance(point, list) and len(point) == 2
            and all(type(n) in (float, int) and 0 <= n <= 1 for n in point))


def dxt1_levels(raw, width, height):
    if raw[84:88] != b"DXT1" or min(width, height) < 4 or width % 4 or height % 4:
        raise ValueError("expected a block-aligned flat DXT1 mip")
    start, levels = inspect_dds(raw)
    actual_width, actual_height, _, _ = levels[0]
    if (actual_width, actual_height) != (width, height):
        raise ValueError("authored DDS dimensions differ from the bound mip")
    blocks = []
    for mip_width, mip_height, size, _ in levels:
        if any(axis > 2 and axis % 4 for axis in (mip_width, mip_height)):
            # Some legal DDS shapes cannot supply a complete S3TC chain to WebGL.
            return blocks[:1]
        blocks.append(b64encode(raw[start:start + size]).decode("ascii"))
        start += size
    return blocks


def texture_pixels(reader, descriptor, vertices):
    key, digest, width, height, uv = descriptor
    _, record = reader.index.locate(key)
    compressed = key.endswith(".dds")
    budget = width * height * 4
    if len(uv) != vertices or not 0 < record.decoded <= budget:
        raise ValueError("authored texture byte or UV count mismatch")
    if not compressed and record.decoded != budget:
        raise ValueError("authored raw RGBA byte count mismatch")
    raw = reader.read(key)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("authored texture SHA-256 mismatch")
    result = dict(sha256=digest, width=width, height=height, uv=uv)
    if compressed:
        result["dxt1"] = dxt1_levels(raw, width, height)
    else:
        if any(alpha != 255 for alpha in raw[3::4]):
            raise ValueError("expected opaque author RGBA texture")
        result["rgba"] = b64encode(raw).decode("ascii")
    return result


def entries(path, maps):
    if path is None:
        return ()
    if not path.is_file() or path.is_symlink():
        raise ValueError("select a local authored mesh binding file")
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if not 0 < len(raw) <= 16384:
        raise ValueError("authored mesh manifest length")
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict) or data.keys() != {"format", "placements"}:
        raise ValueError("authored mesh manifest schema")
    rows = data["placements"]
    version = data["format"]
    versions = ("zenith-author-map-mesh-v1", "zenith-author-map-mesh-v2")
    if version not in versions or not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError("authored mesh manifest version or count")
    result = tuple(binding(row, maps, version == versions[1]) for row in rows)
    if len({row[:2] for row in result}) != len(rows):
        raise ValueError("ambiguous authored mesh mapping")
    return result


def load_mesh(reader, key, digest):
    _, record = reader.index.locate(key)
    if not 0 < record.decoded <= MESH_LIMIT:
        raise ValueError("authored mesh exceeds preview limit")
    raw = reader.read(key)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("authored mesh SHA-256 mismatch")
    mesh = parse_mesh_bytes(raw)
    if mesh["has_skin"] or mesh["vertex_count"] > 1024 or mesh["triangle_count"] > 2048:
        raise ValueError("authored preview requires a small unskinned mesh")
    return mesh


def placed(point, row, pose):
    index, resource, position, translation_y_offset = point
    _, expected, name, mesh, digest, _, _, _, yaw = row
    # Map.objects reports the y field's byte offset (float index 13), not a world coordinate.
    matrix = unpack_from("<16f", pose, translation_y_offset - 13 * 4)
    basis = POSE if yaw is None else UPRIGHT[yaw]
    if (index, resource) != (expected, name) or matrix[:12] != basis or matrix[15] != 1:
        raise ValueError("authored mesh placement does not match the declared exact upright basis")
    if matrix[12:15] != tuple(position):
        raise ValueError("authored mesh pivot does not match the map translation")
    return index, position, mesh, digest, matrix


def map_vertex(vertex, matrix):
    # First-party FE126 convention: local row vector times basis, then pivot translation.
    return tuple(sum(vertex[axis] * matrix[axis * 4 + column] for axis in range(3)) + matrix[12 + column]
                 for column in range(3))


def compiled(reader, point, row, pose):
    index, position, key, digest, matrix = placed(point, row, pose)
    mesh = load_mesh(reader, key, digest)
    if row[8] is None:
        points = [tuple(v + t for v, t in zip(vertex, position, strict=True)) for vertex in mesh["positions"]]
    else:
        points = [map_vertex(vertex, matrix) for vertex in mesh["positions"]]
    if any(not isfinite(v) or abs(v) > 1.e6 for vertex in points for v in vertex):
        raise ValueError("authored mesh exceeds preview coordinates")
    result = dict(index=index, key=key, sha256=digest, position=position, vertices=points, indices=mesh["indices"])
    if row[5] is not None:
        result["texture"] = texture_pixels(reader, row[5], len(points))
    if row[6]:
        result["reflectorY"] = reflection_height(points, mesh["indices"])
    if row[7] == "author-mud":
        result["mudY"] = reflection_height(points, mesh["indices"])
    return result


def reflection_height(points, indices):
    height = points[0][1]
    if not indices or any(point[1] != height for point in points):
        raise ValueError("author horizontal terrain vertices must share a horizontal plane")
    for start in range(0, len(indices), 3):
        a, b, c = (points[index] for index in indices[start:start + 3])
        up = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])
        if up <= 0:
            raise ValueError("author horizontal terrain requires upward nondegenerate faces")
    return height


def attach(layout, source, reader, profiles):
    pair = layout["map"], layout["sourceSha256"]
    selected = {row[1]: row for row in profiles if row[0] == pair}
    if not selected:
        return
    mesh_rows = []
    for point in source.objects():
        row = selected.pop(point[0], None)
        if row is not None:
            mesh_rows.append(compiled(reader, point, row, source.body))
    if selected:
        raise ValueError("authored mesh index missing from verified map")
    if sum("reflectorY" in row for row in mesh_rows) > 1:
        raise ValueError("author map supports only one verified reflector plane")
    layout["authoredMeshes"] = mesh_rows
