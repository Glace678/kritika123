"""【模块职责】冷测分块后的索引、骨骼表、权重和着色前位置的真实回映，覆盖两条极限。
【上游入口与下游输出】读取已授权两件 ZIP 网格和一件原选装，写摘要而不复制原件。
【线程模型与不变量】测试构造六万五千以上顶点越界；所有 16 位分块与 58 骨边界均可证伪。
【安全修改指南（供人类与轻量 AI 阅读）】不得把离线局部数组测试当作原生着色器上传实测。
"""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.loose import read_selected, selected_assets
from zenith.mesh.native import read_surface
from zenith.mesh.partition import audit, batches
from zenith.mesh.refine import refine
from zenith_mesh_compile import source_bytes
from zenith_mesh_oracle import rejects, require

MEMBERS = ("03_real_native_character_rigs/F_Rogue/F_Rogue_Upper_C001_D2.Mesh",
           "03_real_native_character_rigs/M_Warrior/M_Warrior_Upper_C022_D2.Mesh")


def batch_case(faces, weights, bones):
    begin = time.perf_counter_ns()
    packed = list(batches(faces, weights, bones))
    built = time.perf_counter_ns() - begin
    report = audit(packed, faces, weights, bones)
    for batch in packed:
        require(batch.triangles.dtype == np.dtype("<u2"), "Output needs genuine 16-bit triplets")
        require(batch.slots.dtype == np.uint8, "Palette id is not a four-slot byte record")
        require(batch.triangles.max() < len(batch.vertices) <= 65535, "Local vertex overflow")
        require(len(batch.palette) <= 58, "Local bone overflow")
    report["packNs"] = built
    return packed, report


def vertex_limit():
    faces = np.arange(65538, dtype=np.int64).reshape(-1, 3)
    weights = np.ones((len(faces) * 3, 1), dtype=np.float64)
    empty = np.empty(0, dtype=np.int64)
    packed, report = batch_case(faces, weights, empty)
    require(report["verticesPerBatch"] == [65535, 3], "Did not split the 16-bit overflow")
    require(report["paletteSizes"] == [0, 0], "Invented a palette for the static source")
    require(packed[0].triangles.max() == 65534 and packed[1].triangles.max() == 2, "Overflow was not remapped")
    wrong = packed[0].triangles.copy()
    wrong[0] = wrong[0, ::-1]
    rejects(audit, [replace(packed[0], triangles=wrong), packed[1]], faces, weights, empty)
    rejects(lambda: list(batches(faces, weights, empty, vertices_limit=65536)))
    rejects(lambda: list(batches(faces, weights, empty, vertices_limit=65535.0)))
    shared = np.asarray([[0, 1, 2], [0, 2, 3]])
    shared_batches = batches(shared, weights[:4], empty, vertices_limit=3)
    split = audit(shared_batches, shared, weights[:4], empty)
    require(split["copiedBoundaryVertices"] == 2, "Cross-batch vertices were dropped instead of copied")
    report["sharedBoundary"] = split
    return report


def shared_palette_limit():
    faces = np.arange(66, dtype=np.int64).reshape(-1, 3)
    source = np.r_[np.arange(57), [5, 20, 57], [58, 59, 60], [60, 61, 62]]
    weights = np.eye(63)[source]
    labels = np.arange(900_000, 900_063, dtype=np.int64)[::-1]
    packed, report = batch_case(faces, weights, labels)
    require(report["paletteSizes"] == [58, 5], "More than 58 bones were not separated")
    first_bad = replace(packed[0], slots=np.roll(packed[0].slots, 1, axis=0))
    rejects(audit, [first_bad, packed[1]], faces, weights, labels)
    rejects(lambda: list(batches(faces, weights, labels, bones_limit=2)))
    rejects(lambda: list(batches(faces, weights, labels, bones_limit=59)))
    rejects(lambda: list(batches(faces, weights, np.zeros(63, dtype=np.int64))))
    return report


def pose_oracle(packed, surface):
    seed = np.random.default_rng(1430)
    pose = seed.uniform(-.15, .15, size=(len(surface.bones), 3, 4))
    matrix_addresses = {int(joint): matrix for joint, matrix in zip(surface.bones, pose)}
    position = np.column_stack((surface.positions, np.ones(len(surface.positions))))
    full = np.einsum("vb,bcq,vq->vc", surface.weights, pose, position, optimize=True)
    maximum = 0.0
    for batch in packed:
        selected = np.asarray([matrix_addresses[int(value)] for value in batch.palette])[batch.slots]
        local = np.einsum("vk,vkcq,vq->vc", batch.weights, selected, position[batch.vertices], optimize=True)
        maximum = max(maximum, float(np.max(np.abs(local - full[batch.vertices]))))
    require(maximum <= 1e-12, "Reindexed shader simulation moved source vertices")
    return maximum


def measured(label, mesh):
    original = read_surface(mesh)
    refined, _ = refine(original)
    values = []
    for surface in (original, refined):
        require(surface.has_skin, "Selected mesh has no actual influences")
        packed, report = batch_case(surface.faces, surface.weights, surface.bones)
        report["cpuPaletteProjectionMaxSourceUnits"] = pose_oracle(packed, surface)
        values.append(report)
    return {"name": label, "meshSha256": original.source, "original": values[0], "refined": values[1]}


def main():
    options = argparse.ArgumentParser(description=__doc__)
    for name in ("reference", "selection", "output"):
        options.add_argument("--" + name, type=Path, required=True)
    args = options.parse_args()
    folder, catalog = selected_assets(args.selection)
    chosen = "F_Lolita_Upper_001.Mesh"
    values = []
    for name in MEMBERS:
        values.append(measured(Path(name).name, source_bytes(args.reference, name)))
    values.append(measured(chosen, read_selected(folder, catalog[chosen], ".mesh")))
    result = {"pid": os.getpid(), "meshCases": values,
              "vertexLimit": vertex_limit(), "paletteLimit": shared_palette_limit(),
              "negativeControls": 7, "scope": "read-only original mesh; live D3D9 format and uploads untested"}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print([r["refined"]["verticesPerBatch"] for r in values], result["vertexLimit"]["maxVertices"])


if __name__ == "__main__":
    main()
