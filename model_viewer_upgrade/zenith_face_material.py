"""【模块职责】只向显式获准的原创定格网格提供本机面部 SDF 材质。
【上游入口与下游输出】由工坊验证后的剪辑会话和本机许可触发；返回有界纹理与逐角覆盖。
【线程模型与不变量】纯读数据，永不修改原网或默认材质，不信客户端回传的身份。
【安全修改指南】许可须来自资产权利人；仅名称、骨骼、程序头像或蒙皮成功不能证明 UV 适配。
"""

from base64 import b64encode
from functools import lru_cache
from hashlib import sha256
import json
import re

import numpy as np

from zenith.mesh.face import bake
from zenith.mesh.rig import require
from zenith_expressions import local_bytes

FORMAT = "zenith-owned-face-material-v1"
SOURCE_NAMES = {"mesh", "bone", "anim"}
SIZE = 64
DIRECTIONS = 24
MAX_FACES = 1024
HEX = re.compile(r"[a-f0-9]{64}\Z")
ACTION = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
IDENTITY = {"sources", "descriptor_sha256", "expression_sha256", "action", "topology_uv_sha256"}
ASCII_HEADER = {"kind", "enabled", "region"}


def digest(value):
    return sha256(value).hexdigest()


def valid_digest(value):
    return isinstance(value, str) and bool(HEX.fullmatch(value))


def approved(record):
    require(type(record) is dict and set(record) == IDENTITY | ASCII_HEADER, "Missing explicit owner authority")
    require(record["kind"] == FORMAT and record["enabled"] is True, "Explicitly opt in to the authored material")
    sources = record["sources"]
    require(type(sources) is dict and set(sources) == SOURCE_NAMES and all(map(valid_digest, sources.values())),
            "Owner must pin the same mesh, bone and clip")
    fields = IDENTITY - {"sources", "action"}
    require(all(valid_digest(record[key]) for key in fields), "Missing material provenance")
    require(isinstance(record["action"], str) and ACTION.fullmatch(record["action"]), "Unknown approved action")
    region = record["region"]
    require(type(region) is list and len(region) == 4 and all(type(v) in (int, float) for v in region),
            "Expected authored UV rectangle")
    u0, v0, u1, v1 = region
    require(.01 <= u0 < u1 <= .99 and .01 <= v0 < v1 <= .99
            and .04 <= u1 - u0 <= .48 and .04 <= v1 - v0 <= .48, "Unsafe UV chart scale/seam")
    return record


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate material authority key")
        result[key] = value
    return result


def configure_material(path, expressions):
    if path is None:
        return None
    require(expressions is not None, "Face material requires an independently selected action catalog and binding")
    result = approved(json.loads(local_bytes(path), object_pairs_hook=unique_fields))
    catalog, bindings = expressions
    clip = result["sources"]["anim"]
    require(result["expression_sha256"] == catalog["source_sha256"]
            and bindings.get(clip) == result["action"], "Face material does not bind this action")
    return result


def packed_geometry(value):
    count = value["triangles"]
    require(type(count) is int and 0 < count <= MAX_FACES and value["vertices"] == count * 3,
            "Only the approved per-corner source mesh is supported")
    raw = np.asarray(value["indices"])
    require(np.issubdtype(raw.dtype, np.integer) and raw.shape == (count * 3,)
            and np.array_equal(raw, np.arange(count * 3)), "Source corner order changed")
    uv = np.asarray(value["uv"], dtype="<f4")
    require(uv.shape == (count * 6,) and np.isfinite(uv).all() and np.all((uv >= 0) & (uv <= 1)),
            "Invalid submitted UV")
    return uv.reshape((count, 3, 2)), raw.astype("<u4")


def topology_uv_sha(value):
    uv, faces = packed_geometry(value)
    return digest(uv.tobytes() + faces.tobytes())


def corner_mask(uv, region):
    u0, v0, u1, v1 = region
    low = np.min(uv, axis=1)
    high = np.max(uv, axis=1)
    no_seam = (high[:, 0] - low[:, 0] <= .5) & (low[:, 1] > 1e-6) & (high[:, 1] < 1 - 1e-6)
    crosses_region = (low[:, 0] < u1) & (high[:, 0] > u0) & (low[:, 1] < v1) & (high[:, 1] > v0)
    selected = no_seam & crosses_region
    require(0 < np.count_nonzero(selected) < len(uv), "Authored chart covers no distinct interior faces")
    return np.repeat(selected.astype(np.uint8) * 255, 3)


@lru_cache(maxsize=1)
def atlas_bytes():
    head, _, distance = bake(SIZE, DIRECTIONS)
    # R stores signed distance in 1/8 pixel; G is the fixed head coverage.
    encoded = np.empty((DIRECTIONS, SIZE, SIZE, 2), dtype=np.uint8)
    encoded[..., 0] = np.clip(np.rint(distance * 8) + 128, 0, 255).astype(np.uint8)
    encoded[..., 1] = head.astype(np.uint8) * 255
    return encoded.tobytes()


def attachment(record, report, pose, expression_sha, action, opt_in, source_version):
    if opt_in is not True or record is None or source_version != "source":
        return None
    pinned = approved(record)
    if (pinned["sources"] != report.get("sourceSha256")
            or pinned["descriptor_sha256"] != report.get("descriptorSha256")
            or pinned["expression_sha256"] != expression_sha or pinned["action"] != action):
        return None
    value = pose["source"]
    uv, faces = packed_geometry(value)
    uv_digest = digest(uv.tobytes() + faces.tobytes())
    if uv_digest != pinned["topology_uv_sha256"]:
        return None
    motion = pose["motion"]
    supported = (motion["method"] == "lbs" and motion["faceOnly"] is False and value["skinnedSource"] is True
                 and value["sourceSha256"] == pinned["sources"]["mesh"]
                 and type(motion["frame"]) is int and 0 <= motion["frame"] < report["frames"])
    if not supported:
        return None
    positions = np.asarray(value["positions"], dtype="<f4")
    require(positions.shape == (3 * value["vertices"],) and np.isfinite(positions).all(), "Invalid posed vertices")
    corners = corner_mask(uv, pinned["region"]).tobytes()
    return {"format": FORMAT, "scope": "opt-in authored offline face preview, not native character material",
            "version": source_version, "method": motion["method"], "frame": motion["frame"],
            "meshSha256": pinned["sources"]["mesh"], "clipSha256": pinned["sources"]["anim"],
            "topologyUvSha256": uv_digest, "positionSha256": digest(positions.tobytes()),
            "uvRect": list(pinned["region"]), "atlasSha256": digest(atlas_bytes()),
            "cornerCount": value["vertices"], "cornerMaskR8": b64encode(corners).decode("ascii")}


def atlas_payload():
    data = atlas_bytes()
    return {"format": "RG8 texture-array, layer-major then row-major", "size": SIZE,
            "layers": DIRECTIONS, "digest": digest(data), "pixels": b64encode(data).decode("ascii")}
