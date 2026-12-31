"""【模块职责】复验闭壳体积约束、独立体积/梯度真值、固定锐边与真实原片段的摆幅及默认兼容。
【上游入口与下游输出】使用自主合成的可证闭壳和已授权原衣/脸；只输出数值和散列。
【线程模型与不变量】独立进程持有单份原件；不保存角色像素、顶点文件或任何衍生资产。
【安全修改指南（供人类与轻量 AI 阅读）】保留开口、反向、不可行和跨壳负对照；不得把签名体积叫实机体积。
"""

import argparse
import itertools
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "model_viewer_upgrade"))

from zenith.mesh.analytic import equal_area_directions, sphere
from zenith.mesh.cotangent import cotangent, smooth
from zenith.mesh.loose import loose_motion, selected_assets
from zenith.mesh.native import Surface
from zenith.mesh.partition import audit, batches
from zenith.mesh.refine import refine, refine_indices
from zenith.mesh.rig import mesh_at
from zenith.mesh.volume import closed_domain, fair, gradient, project
from zenith_mesh_oracle import orient_hull, rejects, require
from zenith_motion_view import face_authority


def signed_volume(points, faces):
    shifted = points - np.mean(points, axis=0)
    return float(sum(np.linalg.det(shifted[faces])) / 6)


def radius_changes(before, after, faces):
    baseline, current = signed_volume(before, faces), signed_volume(after, faces)
    mean_drift = float(np.mean(np.linalg.norm(after, axis=1) - np.linalg.norm(before, axis=1)))
    return {"signedVolumeRelativeChange": current / baseline - 1,
            "equivalentRadiusDriftPct": (np.cbrt(current / baseline) - 1) * 100,
            "meanRadialShapeDriftPct": 100 * mean_drift,
            "maxVertexTravelSourceUnits": float(np.max(np.linalg.norm(after - before, axis=1)))}


def verify_gradients(vertices, faces):
    direction = np.sin(np.arange(vertices.size)).reshape(vertices.shape)
    differential = 1e-6
    front = signed_volume(vertices + direction * differential, faces)
    back = signed_volume(vertices - direction * differential, faces)
    true_grad = (front - back) / (2 * differential)
    actual = float(np.sum(gradient(vertices, faces) * direction))
    residual = abs(true_grad - actual)
    require(residual < 5e-8 and abs(actual) > 1e-3, "Independent volume gradient control")
    return residual


def control(vertices, faces, pin):
    adj, degree, _ = cotangent(vertices, faces)
    start = time.perf_counter_ns()
    projected, proof = fair(vertices, vertices, faces, adj, degree, pin, 20)
    exact_ns = time.perf_counter_ns() - start
    start = time.perf_counter_ns()
    standard = smooth(vertices, adj, degree, pin, 20)
    standard_ns = time.perf_counter_ns() - start
    result = radius_changes(vertices, projected, faces)
    require(abs(result["signedVolumeRelativeChange"]) < 3e-10, "Independent hull volume displaced")
    require(np.array_equal(vertices[pin], projected[pin]), "Pinned vertex drifted")
    movement = result["maxVertexTravelSourceUnits"]
    require(movement > 1e-5 and not np.array_equal(projected, standard), "Constraint degenerated to no-op")
    return {"triangles": len(faces), "vertices": len(vertices), "projectedNs": exact_ns, "plainNs": standard_ns,
            "projected": result, "plain": radius_changes(vertices, standard, faces), "proof": proof}


def projected_cases(seed):
    random = np.random.default_rng(seed)
    cases = []
    for rows in (8, 9, 10, 11, 12):
        original, boundary, _ = sphere(rows, 2 * rows, azimuth_bias=random.uniform(-np.pi, np.pi))
        cases.append((original, boundary))
    for count in (4096, 16_384):
        points = equal_area_directions(count, random.random())
        azimuth = np.arctan2(points[:, 1], points[:, 0])
        skew = .25 * np.sin(3 * azimuth)
        cosine, sine = np.cos(skew), np.sin(skew)
        old_x, old_y = points[:, 0].copy(), points[:, 1].copy()
        points[:, 0] = old_x * cosine - old_y * sine
        points[:, 1] = old_x * sine + old_y * cosine
        cases.append((points, orient_hull(points)))
    reports = []
    for vertices, faces in cases:
        pin = np.zeros(len(vertices), dtype=bool)
        pin[[np.argmin(vertices[:, 2]), np.argmax(vertices[:, 2])]] = True
        reports.append(control(vertices, faces, pin))
    return reports


def topology_negatives():
    vertices, faces, _ = sphere(8, 16)
    base = closed_domain(vertices, faces)
    rejects(closed_domain, vertices, faces[:-1])
    inverted = faces.copy()
    inverted[0] = inverted[0, ::-1]
    rejects(closed_domain, vertices, inverted)
    rejects(closed_domain, vertices, faces[:, ::-1])
    dual = np.concatenate((vertices, vertices + [3, 0, 0]))
    second = np.concatenate((faces, faces + len(vertices)))
    rejects(closed_domain, dual, second)
    saved = np.ones(len(vertices), dtype=bool)
    rejects(project, base, vertices * 1.01, saved)
    rejects(project, base, vertices, saved.astype(np.int32))
    return {"rejected": 6, "independentDerivativeResidual": verify_gradients(vertices, faces)}


def decorated_mesh(points, faces, coordinates):
    unit = points / np.linalg.norm(points, axis=1, keepdims=True)
    weights = np.column_stack((.5 + .25 * coordinates[:, 0], .5 - .25 * coordinates[:, 0]))
    return Surface("independent closed fixture", "synthetic", points, unit, faces, coordinates,
                   weights, np.asarray([3, 17]), np.zeros(len(faces), dtype=np.int64), True)


def integrated_case(surface, label):
    finished, proof = refine(surface, conserve_volume=True)
    draw = audit(batches(finished.faces, finished.weights, finished.bones),
                 finished.faces, finished.weights, finished.bones)
    retained = finished.positions[:len(surface.positions)]
    old_travel = float(np.max(np.linalg.norm(retained - surface.positions, axis=1)))
    # 内容已细分：这里按真正输出拓扑再次核验，而不把截取旧顶点当作新壳的体积。
    baseline = signed_volume(surface.positions, surface.faces)
    geometric = signed_volume(finished.positions, finished.faces)
    require(abs(geometric / baseline - 1) <= 3e-10, "Integrated refinement changed closed reference volume")
    return {"label": label, "wholeVolumeRelativeError": geometric / baseline - 1,
            "maxOriginalVertexTravel": old_travel,
            "hardCreaseRetention": proof["minimumCreaseRetention"], "palette": draw,
            "constraint": proof["closedShellVolume"], "pinnedVertices": proof["pinVertices"]}


def verify_refined_index_patterns():
    faces = np.asarray(((5, 2, 9),), dtype=np.int64)
    edges = ((2, 5), (2, 9), (5, 9))
    expected = (
        ((5, 2, 9),),
        ((5, 10, 9), (10, 2, 9)),
        ((2, 11, 5), (11, 9, 5)),
        ((5, 10, 9), (2, 11, 10), (11, 9, 10)),
        ((9, 12, 2), (12, 5, 2)),
        ((9, 12, 10), (12, 5, 10), (10, 2, 9)),
        ((2, 11, 5), (9, 12, 11), (12, 5, 11)),
        ((5, 10, 12), (10, 2, 11), (12, 11, 9), (10, 11, 12)),
    )
    for mask, triangles in enumerate(expected):
        mapped = {key: 10 + index for index, key in enumerate(edges) if mask & (1 << index)}
        refined, origins = refine_indices(faces, mapped)
        np.testing.assert_array_equal(refined, triangles)
        np.testing.assert_array_equal(origins, np.zeros(len(triangles), dtype=np.int64))


def integrated():
    verify_refined_index_patterns()
    points, faces, coords = sphere(8, 16)
    sphere_test = integrated_case(decorated_mesh(points, faces, coords), "analytic two-influence sphere")
    box = np.asarray(list(itertools.product((-1., 1.), repeat=3)), dtype=np.float64)
    cube = integrated_case(decorated_mesh(box, orient_hull(box), (box[:, :2] + 1) * .5), "sharp box")
    require(cube["hardCreaseRetention"] is not None and cube["hardCreaseRetention"] >= .98, "Lost sharp box edge")
    return [sphere_test, cube]


def per_frame(motion, surface):
    first = mesh_at(motion, 0, surface)
    span = float(np.linalg.norm(np.ptp(first.positions, axis=0)))
    movements = []
    samples = []
    for frame in range(len(motion.skin)):
        start = time.perf_counter_ns()
        moved = mesh_at(motion, frame, surface)
        displacement = np.linalg.norm(moved.positions - first.positions, axis=1)
        samples.append(time.perf_counter_ns() - start)
        movements.append([float(np.max(displacement)), float(np.quantile(displacement, .95))])
    return {"initialBoundingDiagonal": span, "samplesNs": samples, "perFrameMaxAndP95": movements,
            "peakDisplacementSourceUnits": max(row[0] for row in movements)}


def swing(motion):
    source = motion.source
    refined, plain = refine(source)
    recovered, explicit = refine(source, conserve_volume=False)
    for field in ("positions", "faces", "normals", "uv", "weights", "bones", "materials"):
        same = np.array_equal(getattr(refined, field), getattr(recovered, field))
        require(same, "Disabled volume option changed output: " + field)
    require(plain == explicit and "closedShellVolume" not in plain, "Disabled options changed receipt")
    rejects(lambda: refine(source, conserve_volume=True))
    local = batches(refined.faces, refined.weights, refined.bones)
    palette = audit(local, refined.faces, refined.weights, refined.bones)
    original = per_frame(motion, source)
    improved = per_frame(motion, refined)
    require(original["peakDisplacementSourceUnits"] > 1e-4, "Original did not move")
    return {"name": source.name, "verifiedFrames": len(motion.skin), "original": original, "refined": improved,
            "refinedPalette": palette, "openVolumeRejected": True, "disabledOptionExact": True}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for field in ("selection", "reference", "capture", "output"):
        args.add_argument("--" + field, type=Path, required=True)
    args.add_argument("--seed", type=int, required=True)
    quiz = args.parse_args()
    root, entries = selected_assets(quiz.selection)
    body = loose_motion(root, entries, "F_Lolita_Upper_001.Mesh", "F_Lolita.bone", "F_Lolita_FastRun.anim")
    face, _ = face_authority(quiz.selection, quiz.reference, quiz.capture)
    proof = {"pid": os.getpid(), "seed": quiz.seed, "synthetic": projected_cases(quiz.seed),
             "integrated": integrated(), "computedNegative": topology_negatives(),
             "originalSweep": [swing(body), swing(face)],
             "scope": "independent CPU, opt-in closed-shell signed volume; original open models keep default"}
    with quiz.output.open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, indent=2, allow_nan=False)
        stream.write("\n")
    frame_counts = [x["verifiedFrames"] for x in proof["originalSweep"]]
    print(proof["pid"], "closed opt-in, real open refused, frames", frame_counts)


if __name__ == "__main__":
    main()
