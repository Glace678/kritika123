"""【模块职责】对授权的用户本地 FE126 编译可测的曲率升维和四级锁边 LOD，只生成离线预览中间件。
【上游入口与下游输出】提供松散网格或明确 ZIP 成员；输出新目录的源散列、几何与原始时间证据。
【线程模型与不变量】只读原件；不绕过骨骼/顶点限额，不把未达目标的保守停机记成通过。
【安全修改指南（供人类与轻量 AI 阅读）】不得把私有 NPZ 中含的原始资产数据提交仓库；只打包源码和摘要。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from p10_assets_surface import directed
from zenith.mesh.cache import optimize
from zenith.mesh.native import MAX_FILE_BYTES, read_surface
from zenith.mesh.oct import decode, outline
from zenith.mesh.qem8 import QEM8
from zenith.mesh.refine import refine
from zenith.mesh.tangent import bake as bake_tangent

RATIOS = (1.0, .55, .28, .12)
BONE_LIMIT = 58


def require(value, message):
    if not value:
        raise ValueError(message)


def source_bytes(path, member):
    path = path.resolve(strict=True)
    if member is None:
        require(path.suffix.lower() == ".mesh" and 0 < path.stat().st_size <= MAX_FILE_BYTES, "Unexpected source")
        return path.read_bytes()
    with zipfile.ZipFile(path, "r") as bundle:
        entry = bundle.getinfo(member)
        require(not entry.is_dir() and 0 < entry.file_size <= MAX_FILE_BYTES, "Unexpected archive member")
        require(Path(entry.filename).suffix.lower() == ".mesh", "Choose an FE126 mesh member")
        return bundle.read(entry)


def bone_clusters(faces, weights, slot_limit=BONE_LIMIT):
    active = [set(row) for row in map(np.flatnonzero, weights)]
    palettes = []
    pending = set()
    face_counts = []
    count = 0
    for face in faces:
        joints = active[face[0]] | active[face[1]] | active[face[2]]
        require(len(joints) <= slot_limit, "Single triangle exceeds bone limit")
        if count and len(joints | pending) > slot_limit:
            palettes.append(len(pending))
            face_counts.append(count)
            pending = set()
            count = 0
        pending.update(joints)
        count += 1
    if count:
        palettes.append(len(pending))
        face_counts.append(count)
    require(sum(face_counts) == len(faces), "Lost bone-cluster face")
    require(np.max(np.count_nonzero(weights, axis=1)) <= 4, "Too many vertex weights")
    require(np.allclose(weights.sum(axis=1), 1.0, rtol=0, atol=1e-12), "Weights are not normalized")
    return {"count": len(palettes), "paletteSizes": palettes, "faceCounts": face_counts,
            "maxBones": max(palettes), "maxVertices": len(weights)}


def outline_audit(surface):
    code, info = outline(surface.positions, surface.faces, surface.normals)
    vertices, groups = np.unique(surface.positions, axis=0, return_inverse=True)
    order = np.argsort(groups.ravel(), kind="stable")
    same = np.diff(groups.ravel()[order]) == 0
    colors = code[order]
    require(np.all(np.diff(colors, axis=0)[same] == 0), "Exact seam copies did not share oct code")
    direction = decode(code)
    source_box = float(np.linalg.norm(np.ptp(surface.positions, axis=0)))
    offset = surface.positions + direction * (.005 * source_box)
    errors = np.linalg.norm(np.diff(offset[order], axis=0)[same], axis=1)
    info["decodedSeamGapMaxSourceUnits"] = float(np.max(errors, initial=0.0))
    info["decodedSeamPairs"] = int(np.sum(same))
    info["directionDtype"] = str(code.dtype)
    return code, info


def mesh_save(path, surface, oct_code, tbn, tangent):
    data = {"positions": surface.positions, "indices": surface.faces, "normals": surface.normals,
            "uv": surface.uv, "skinWeights": surface.weights, "boneIds": surface.bones, "oct16": oct_code,
            "materialIds": surface.materials, "oct16Tangent": tbn,
            "tangentSign": tangent}
    with path.open("xb") as output:
        np.savez_compressed(output, **data)


def metrics(source, lod, info, normals, duration, ratio):
    world, faces, _, weights = lod
    permutation, cache = optimize(faces)
    require(np.array_equal(np.sort(permutation), np.arange(len(faces))), "Triangle permutation is not bijective")
    palette = bone_clusters(faces[permutation], weights)
    require(np.isfinite(normals).all() and np.allclose(np.linalg.norm(normals, axis=1), 1.0), "Bad LOD normals")
    base = (source.positions, source.faces)
    finished = (world, faces)
    span = np.linalg.norm(np.ptp(source.positions, axis=0))
    offset = directed(base, finished), directed(finished, base)
    return trip_report(info, ratio, duration, cache, palette, offset, span, len(source.faces))


def trip_report(info, ratio, duration, cache, palette, offset, span, initial_triangles):
    keys = ("targetReached", "targetTriangles", "triangles", "lockedVertices", "lockedEdges",
            "hardCreases", "exactPinnedPositions", "sampledShapeBudgetNormalized", "minAcceptedNormalCosine",
            "minAcceptedFloat32NormalCosine", "quadricDimensions", "rejectionBreakdown",
            "fixedTopologyFaceLowerBound")
    subset = {key: info[key] for key in keys}
    subset.update({"targetRatio": ratio, "actualRatio": info["triangles"] / initial_triangles,
                   "elapsedNs": duration, "cache": cache, "boneClusters": palette,
                   "surfaceSampleCount": [sample[1] for sample in offset],
                   "sampledSurfaceErrorNormalized": [sample[0] / span for sample in offset],
                   "indexedTopology": {key: info[key] for key in ("euler", "boundaryLoops", "components")}})
    return subset


def levels(refined):
    simplifier = QEM8(refined.for_qem(), refined.normals, refined.materials)
    receipts = []
    for ratio in RATIOS:
        begin = time.perf_counter_ns()
        lod, normals, info = simplifier.reduce(round(len(refined.faces) * ratio))
        duration = time.perf_counter_ns() - begin
        summary = metrics(refined, lod, info, normals, duration, ratio)
        receipts.append(summary)
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    return receipts


def build(options):
    target = options.output.resolve()
    require(not target.exists() and not target.is_relative_to(ROOT), "Use a fresh private output outside Git")
    require(shutil.disk_usage(target.parent).free >= 512 * 1024 * 1024, "Low disk space")
    target.mkdir()
    data = source_bytes(options.mesh, options.member)
    before = time.perf_counter_ns()
    original = read_surface(data)
    middle = time.perf_counter_ns()
    refined, info = refine(original)
    elapsed = time.perf_counter_ns()
    source_oct, source_outline = outline_audit(original)
    refined_oct, refined_outline = outline_audit(refined)
    source_tbn, source_tangent, source_frame = bake_tangent(original, source_oct)
    refined_tbn, refined_tangent, refined_frame = bake_tangent(refined, refined_oct)
    result = {"pid": os.getpid(), "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
              "decodeNs": middle - before, "refineNs": elapsed - middle, "refinement": info,
              "sourceOutline": source_outline, "refinedOutline": refined_outline,
              "sourceTangentOct16": source_frame, "refinedTangentOct16": refined_frame,
              "sourceBones": bone_clusters(original.faces, original.weights),
              "refinedBones": bone_clusters(refined.faces, refined.weights),
              "scope": "Authorized private geometry only; not native game asset encoding"}
    if options.intermediate:
        mesh_save(target / "source-private.npz", original, source_oct, source_tbn, source_tangent)
        mesh_save(target / "refined-private.npz", refined, refined_oct, refined_tbn, refined_tangent)
    if not options.no_lod:
        result["lod"] = levels(refined)
    with (target / "geometry-report.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print("FE126", original.source[:14], "source/refined", len(original.faces), len(refined.faces), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path, required=True)
    parser.add_argument("--member")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--intermediate", action="store_true")
    parser.add_argument("--no-lod", action="store_true")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
