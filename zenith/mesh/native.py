"""【模块职责】复用既有 FE126 查看器读取器，验证可编辑的几何流并保留来源校验与未证字段边界。
【上游入口与下游输出】本地导入或用户私有压缩包提供数据；返回位置、法线、UV、骨骼及有向索引。
【线程模型与不变量】纯读取；全程不推断未知绑定尾，不回写原件，不把缺失皮肤伪装成真实骨骼。
【安全修改指南（供人类与轻量 AI 阅读）】遇新布局先扩展现有适配器的独立字节验证，不猜常量或偏移。
"""

import math
import struct
from dataclasses import dataclass

import numpy as np
from kritika_skin_addon import parse_mesh_bytes

from .oct import unit

MAX_PREVIEW_VERTICES = 65535
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_SKIN_MATRIX_ENTRIES = 8_000_000
FE126_MAGIC = 0x000FE126
FE126_NAME_OFFSET = 0x38


def _peek_fe126_vertex_count(data):
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) < FE126_NAME_OFFSET + 4:
        return None
    if struct.unpack_from("<I", data, 0)[0] != FE126_MAGIC:
        return None
    (name_len,) = struct.unpack_from("<I", data, FE126_NAME_OFFSET)
    count_offset = FE126_NAME_OFFSET + 4 + name_len
    if name_len == 0 or name_len > 65536 or name_len % 2 != 0 or count_offset + 4 > len(data):
        return None
    return struct.unpack_from("<I", data, count_offset)[0]


@dataclass(frozen=True, slots=True)
class Surface:
    name: str
    source: str
    positions: np.ndarray
    normals: np.ndarray
    faces: np.ndarray
    uv: np.ndarray
    weights: np.ndarray
    bones: np.ndarray
    materials: np.ndarray
    has_skin: bool

    def for_qem(self):
        return self.positions, self.faces, self.uv, self.weights


def read_surface(data, max_vertices=MAX_PREVIEW_VERTICES):
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Mesh exceeds offline processing limit")
    if isinstance(max_vertices, bool) or not isinstance(max_vertices, int) or max_vertices < 3:
        raise ValueError("Invalid max_vertices bound")
    limit = min(max_vertices, MAX_PREVIEW_VERTICES)
    header_vertices = _peek_fe126_vertex_count(data)
    if header_vertices is not None and not 3 <= header_vertices <= limit:
        raise ValueError("Missing usable normals, UV1, or 16-bit vertex bound")
    source = parse_mesh_bytes(data)
    count = source["vertex_count"]
    if not 3 <= count <= limit or not source["normals"] or not source["uvs"]:
        raise ValueError("Missing usable normals, UV1, or 16-bit vertex bound")
    slots, weights = skin_arrays(source, count)
    positions = np.asarray(source["positions"], dtype=np.float64)
    faces = np.asarray(source["indices"], dtype=np.int64).reshape((-1, 3))
    normals = unit(source["normals"])
    coords = np.asarray(source["uvs"], dtype=np.float64)
    materials = np.zeros(len(faces), dtype=np.int64)
    return Surface(source["name"], source["snapshot_sha256"], positions, normals,
                   faces, coords, weights, slots, materials, source["has_skin"])


def _collect_used_joints(source):
    used = set()
    for joints, values in zip(source["joints"], source["weights"]):
        for joint, weight in zip(joints, values):
            if isinstance(weight, (bool, np.bool_)) or not math.isfinite(weight) or weight < 0:
                raise ValueError("Source skin weights must be finite and non-negative")
            if weight > 0:
                used.add(joint)
    return sorted(used)


def skin_arrays(source, count):
    if not source["has_skin"]:
        # 单静态通道仅供算法统一处理，不导出为原生骨骼或真实绑定。
        return np.empty(0, dtype=np.int64), np.ones((count, 1), dtype=np.float64)
    used = _collect_used_joints(source)
    if not used or len(used) > 512:
        raise ValueError("Unusable bone palette")
    if count * len(used) > MAX_SKIN_MATRIX_ENTRIES:
        raise ValueError("Skin weight matrix exceeds memory budget")
    table = {joint: index for index, joint in enumerate(used)}
    weights = np.zeros((count, len(used)), dtype=np.float64)
    for row, (joints, values) in enumerate(zip(source["joints"], source["weights"])):
        for joint, weight in zip(joints, values):
            if weight > 0:
                weights[row, table[joint]] += weight
    total = weights.sum(axis=1, keepdims=True)
    if not np.isfinite(weights).all() or np.any(total < .999) or np.any(total > 1.001):
        raise ValueError("Source skin weights are not normalized")
    weights /= total
    return np.asarray(used, dtype=np.int64), weights
