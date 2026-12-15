"""【模块职责】用真实 UV 双楔和双材质共享边验证 8D-QEM 的锁边行为及不可达目标。
【上游入口与下游输出】独创合成瓦片，不含原游戏资产；输出提交前后的拓扑、共边与拒绝统计。
【线程模型与不变量】同一共享边两侧 UV 独立，几何共边唯一；目标不足不能破坏受保护顶点。
【安全修改指南（供人类与轻量 AI 阅读）】保留可化简内区和故意不可达反例，不能将零次有效收缩当通过。
"""

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.mesh.oct import unit
from zenith.mesh.qem8 import QEM8


def tile(left, right, rows, offset):
    x, y = np.meshgrid(np.linspace(left, right, rows), np.linspace(-1, 1, rows))
    z = .045 * np.cos(x * 2) * np.sin(y * 3.2)
    points = np.stack((x, y, z), axis=2).reshape(-1, 3)
    nx = .090 * np.sin(x * 2) * np.sin(y * 3.2)
    ny = -.144 * np.cos(x * 2) * np.cos(y * 3.2)
    normal = unit(np.stack((nx, ny, np.ones_like(ny)), axis=2).reshape(-1, 3))
    local = (x - left) / (right - left)
    uv = np.stack((local, (y + 1) / 2), axis=2).reshape(-1, 2)
    faces = []
    for row in range(rows - 1):
        for column in range(rows - 1):
            first = offset + row * rows + column
            faces.extend(((first, first + 1, first + rows + 1), (first, first + rows + 1, first + rows)))
    return points, normal, uv, np.asarray(faces, dtype=np.int64)


def verify():
    side = 8
    left = tile(-1, 0, side, 0)
    right = tile(0, 1, side, side**2)
    points, normals, uv, faces = (np.concatenate((first, second)) for first, second in zip(left, right))
    weights = np.column_stack(((points[:, 0] + 1) / 2, (1 - points[:, 0]) / 2))
    materials = np.repeat([0, 1], len(faces) // 2)
    solver = QEM8((points, faces, uv, weights), normals, materials, shape_guard=False)
    baseline = np.asarray(sorted(solver.lock_edges))
    first_position = solver.world[baseline].copy()
    assert solver.initial_material_edges == side - 1
    assert solver.seam_pairs == side - 1
    _, _, reachable = solver.reduce(round(len(faces) * .65))
    assert reachable["merges"] > 10
    _, _, impossible = solver.reduce(1)
    assert not impossible["targetReached"]
    assert impossible["fixedTopologyFaceLowerBound"] > impossible["targetTriangles"]
    assert set(map(tuple, baseline)).issubset(solver.geometry.edges)
    measured = float(np.max(np.abs(first_position - solver.world[baseline])))
    assert measured == 0.0
    assert int(np.unique(solver.materials).size) == 2
    print(json.dumps({"triangles": len(faces), "reachable": reachable["triangles"],
                      "hardTarget": impossible["targetTriangles"], "actual": impossible["triangles"],
                      "lockedEdges": len(baseline), "irreducible": impossible["fixedTopologyFaceLowerBound"],
                      "exactBoundaryDrift": measured, "materials": 2, "whollyVerifiedSharedEdges": side - 1}))


if __name__ == "__main__":
    verify()
