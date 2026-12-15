# 【模块职责】逐图核对真实高度字节和射线交点；在授权训练地形上用实际动作标记驱动观测点。
# 【上游入口与下游输出】两次独立扫描的回执、私有地形和骨架片段只读，输出逐图数值及摘要。
# 【线程模型与不变量】每次只建一棵树，双端步进与原图文件分开；无包围盒替代、无原物件自动拼装。
# 【安全修改指南（供人类与轻量 AI 阅读）】明确区分真实高度、约定剖分、合成放置与完整场景或角色验证。
from collections import Counter
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import numpy as np

from verify import ROOT, write

sys.path.insert(0, str(ROOT / "tools"))
from camera_oracle import require
from zenith_physics_camera import Control, Frame, Geometry, Pose, Probe, Triplet, geometry
from zenith_physics_capture import capture, joints, payload, selected
from zenith_physics_catalog import archive_maps


def inventory(path, archive):
    records, digest = archive_maps(archive)
    maps = {}
    with path.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n") or b'"terrain"' not in line:
                continue
            entry = json.loads(line)
            if entry["kind"] != "terrain":
                continue
            key = entry["source"].lower()
            require(key not in maps and key in records, "nonmatching map path")
            require(records[key]["sha256"] == entry["sha256"] and records[key]["roundtrip"], "raw mismatch")
            require(records[key]["grid"] == entry["grid"], "grid disagreement")
            maps[key] = entry
    require(len(maps) == len(records) and maps, "partial terrain selection")
    return maps, digest


def read_field(record, root):
    checksum = record["height_sha256"]
    require(len(checksum) == 64 and all(c in "0123456789abcdef" for c in checksum), "hash shape")
    require(record["local"] == f"heights/{checksum}.f32", "unexpected raw file")
    path = root / record["local"]
    width, rows, dx, dz = record["grid"]
    require(2 <= width <= 4096 and 2 <= rows <= 4096 and width * rows <= 4194304, "dimensions")
    require(not path.is_symlink() and path.stat().st_size == 4 * width * rows, "height size")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == checksum, "height checksum")
    heights = np.frombuffer(data, "<f4").reshape(rows, width)
    raw = (ct.c_float * (width * rows)).from_buffer_copy(data)
    field = Geometry(None, None, 0, 0, raw, width, rows, dx, dz)
    return heights, field


def height(h, u, v):
    x, z = int(u), int(v)
    s, t = u - x, v - z
    a, b = map(float, h[z, x:x + 2])
    c, d = map(float, h[z + 1, x:x + 2])
    if s + t <= 1:
        return (1 - s - t) * a + s * b + t * c
    return (s + t - 1) * d + (1 - t) * b + (1 - s) * c


def vertical(native, room, position, top, bottom):
    x, reference, z = position
    p = Triplet(x, top, z)
    q = Triplet(x, bottom, z)
    hit = Probe()
    require(native.kpu_camera_cast(room, p, q, 0., hit) == 1, "missed terrain ray")
    measured = top + (bottom - top) * hit.fraction
    require(native.kpu_camera_cast(room, p, q, .28, hit) == 1, "missed terrain sphere")
    raised = top + (bottom - top) * hit.fraction
    require(raised >= reference + .28 - 1.e-7, "late lens collision")
    return abs(reference - measured), raised - reference, hit.tests


def single(native, room, h, field, seed):
    rng = random.Random(seed)
    minimum, maximum = float(h.min()), float(h.max())
    top, bottom = maximum + 5, minimum - 5
    peak = 0.
    gap = math.inf
    examined = 0
    for index in range(8):
        u = rng.randrange(field.width - 1) + (.17 if index % 2 else .73)
        v = rng.randrange(field.height - 1) + (.21 if index % 3 else .69)
        position = (u * field.dx, height(h, u, v), v * field.dz)
        error, lift, tests = vertical(native, room, position, top, bottom)
        peak = max(peak, error)
        gap = min(gap, lift)
        examined += tests
    z, x = map(int, np.unravel_index(h.argmax(), h.shape))
    base = Triplet(x * field.dx, maximum + 1.8, z * field.dz)
    command = Control(base, base, rng.uniform(-3., 3.), .38, 5, .1, 15, 1.4, 16 / 9, 0, 1 / 60, 0)
    pose = Pose()
    frame = Frame()
    require(native.kpu_camera_step(room, command, pose, frame) == 1, "highest point camera rejected")
    require(peak < 1.e-7, "ray not on expected triangle")
    return dict(
        vertical=8, max_error=peak, min_lift=gap, examined=examined, visible=bool(frame.flags & 8),
        casts=frame.casts, corner_limited=bool(frame.flags & 1),
    )


def terrain(native, path, archive, output):
    maps, inventory_hash = inventory(path, archive)
    records = []
    for seed, item in enumerate(maps.values(), 1):
        grid, field = read_field(item, path.parent)
        room = native.kpu_camera_create(field)
        require(room, f"invalid surface {seed}")
        try:
            record = single(native, room, grid, field, seed)
            record.update(sha256=item["sha256"], heights=item["height_sha256"], vertices=grid.size)
            records.append(record)
        finally:
            native.kpu_camera_release(room)
    write(output / "terrain.json", records)
    return dict(
        paths=len(records), distinct_maps=len({r["sha256"] for r in records}),
        distinct_heights=len({r["heights"] for r in records}), vertices=sum(r["vertices"] for r in records),
        max_error=max(r["max_error"] for r in records), min_lift=min(r["min_lift"] for r in records),
        vertical_per_kind=sum(r["vertical"] for r in records),
        tree_triangles_tested=sum(r["examined"] for r in records),
        limited=sum(r["corner_limited"] for r in records), inventory_sha256=inventory_hash,
        full_world=False, original_diagonal_known=False,
    )


def markers(native, room, point, labels, world, fps, field, heights):
    out = Counter()
    pose = Pose()
    frame = Frame()
    head = labels.index("Bip01 Head")
    collar = labels.index("Bip01 Neck")
    locations = (world[:, head, :3, 3] + world[:, collar, :3, 3]) * .5
    for i, location in enumerate(locations):
        eye = Triplet(*(point + location))
        command = Control(eye, eye, .25 + i * .007, -.12, 4., .25, 10., 1.4, 16 / 9, 0, 1 / fps, 0)
        lower = height(heights, eye[0] / field.dx, eye[2] / field.dz)
        below = eye[1] < lower
        previous = (bytes(pose), bytes(frame))
        status = native.kpu_camera_step(room, command, pose, frame)
        out["anchor_below"] += below
        require((status == -4) == below, "ground violation not identified")
        if status != 1:
            require(previous == (bytes(pose), bytes(frame)), "failed pose was committed")
            out["rejected_" + str(status)] += 1
            continue
        require(math.dist(frame.pivot, eye) < 1.e-12, "anchor differs")
        out["accepted"] += 1
        out["safe_frame"] += bool(frame.flags & 8)
        out["clipped"] += bool(frame.flags & 4)
        out["casts"] += frame.casts
    return out


def motion(native, path, output):
    with path.open("rb") as stream:
        rows = [json.loads(line) for line in stream if b'"original":"maps/RgEvent_Training05.exportedmap"' in line]
    require(len(rows) == 1, "missing Training05")
    heights, field = read_field(rows[0], path.parent)
    setup = np.array([60 * field.dx, float(heights[50, 60]), 50 * field.dz])
    owners, clips = selected(path, ("F_Lolita", "F_Rogue", "M_Warrior"))
    skeletons = {key: joints(payload(path.parent, value)) for key, value in owners.items()}
    records = []
    room = native.kpu_camera_create(field)
    require(room, "bad training grid")
    total = Counter()
    try:
        for owner, clip in clips:
            data = payload(path.parent, clip)
            labels, world, meta = capture(data, skeletons[owner])
            result = markers(native, room, setup, labels, world, meta["fps"], field, heights)
            total.update(result)
            meta.update(clip_sha256=clip["sha256"], bone_sha256=owners[owner]["sha256"], result=result)
            records.append(meta)
    finally:
        native.kpu_camera_release(room)
    write(output / "markers.json", records)
    return dict(
        clips=len(records), selected_frames=sum(r["frames"] for r in records), observations=total,
        identical_names=sum(r["full_name_match"] for r in records),
        outside_nonfinite_clips=sum(r["nonfinite_outside_selected"] > 0 for r in records),
        outside_nonfinite_scalars=sum(r["nonfinite_outside_selected"] for r in records),
        no_explicit_links=sum(not r["explicit_link_table"] for r in records),
        map_sha256=rows[0]["sha256"], marker_scope="named chain only; local placement; no full character",
    )


def plane_fractions(p, delta, triangles):
    # 独立的双面 Möller–Trumbore，整个网格暴力处理，不借用生产树或面编号。
    a = triangles[:, 0]
    e = triangles[:, 1] - a
    f = triangles[:, 2] - a
    h = np.cross(delta, f)
    det = np.einsum("ij,ij->i", e, h)
    active = np.abs(det) > 1.e-18
    inverse = np.divide(1., det, out=np.zeros_like(det), where=active)
    s = p - a
    u = np.einsum("ij,ij->i", s, h) * inverse
    q = np.cross(s, e)
    v = (q @ delta) * inverse
    t = np.einsum("ij,ij->i", f, q) * inverse
    valid = active & (u >= -1.e-12) & (v >= -1.e-12) & (u + v <= 1. + 1.e-12) & (t >= 0)
    return float(t[valid].min())


def nearest(p, triangles):
    a = triangles[:, 0]
    b = triangles[:, 1]
    c = triangles[:, 2]
    edges = np.roll(triangles, -1, axis=1) - triangles
    relative = p - triangles
    square = np.sum(edges ** 2, axis=2)
    offset = np.sum(relative * edges, axis=2) / square
    difference = relative - edges * np.clip(offset, 0., 1.)[:, :, None]
    edge = float(np.linalg.norm(difference, axis=2).min())
    normals = np.cross(b - a, c - a)
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    sides = np.cross(edges, relative)
    interior = np.all(np.sum(normals[:, None, :] * sides, axis=2) >= -1.e-14, axis=1)
    distances = np.abs(np.einsum("ij,ij->i", p - a, normals))
    return min(edge, float(distances[interior].min(initial=math.inf)))


def cast_mesh(native, scene, triangles, center, normal):
    p = center + normal
    delta = -2. * normal
    a = Triplet(*p)
    b = Triplet(*(p + delta))
    hit = Probe()
    ray = plane_fractions(p, delta, triangles)
    require(native.kpu_camera_cast(scene, a, b, 0., hit) == 1, "prop ray miss")
    error = abs(hit.fraction - ray)
    require(native.kpu_camera_cast(scene, a, b, .28, hit) == 1, "prop lens miss")
    require(hit.fraction <= min(.36, ray) + 1.e-8, "lens after ray or target")
    d = nearest(p + hit.fraction * delta, triangles)
    gap = abs(d - .28) if hit.fraction else max(0., d - .28)
    return error, gap, hit.tests, int(hit.fraction == 0.)


def prop(native, mesh, info):
    points = mesh["positions"].astype(np.float64)
    faces = mesh["indices"].reshape(-1, 3)
    triangles = points[faces]
    require(len(faces) == info["facets"], "wrong original mesh count")
    data = dict(positions=points.tolist(), triangles=faces.tolist())
    room = native.kpu_camera_create(geometry(data))
    require(room, "invalid source mesh")
    results = []
    try:
        for tri in triangles:
            normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            normal /= np.linalg.norm(normal)
            center = tri.mean(axis=0)
            for direction in (normal, -normal):
                results.append(cast_mesh(native, room, triangles, center, direction))
    finally:
        native.kpu_camera_release(room)
    return dict(
        vertices=len(points), faces=len(faces), source=info["kind"], rays=len(results),
        max_ray_error=max(v[0] for v in results), max_lens_error=max(v[1] for v in results),
        triangles_tested=sum(v[2] for v in results), inside=sum(v[3] for v in results),
    )


def scenery(native, path, parser, output):
    from scene_check import catalog

    sys.path.insert(0, str(parser))
    import kritika_parser

    values = {}
    for key, info in catalog(path).items():
        source = path.parent / "geometry" / f"{key}.mesh"
        require(not source.is_symlink() and source.stat().st_size <= 32 << 20, "invalid mesh source")
        data = source.read_bytes()
        require(hashlib.sha256(data).hexdigest() == key, "mesh hash mismatch")
        values[key] = prop(native, kritika_parser.parse_mesh_bytes(data), info)
    write(output / "scenery.json", values)
    return dict(
        files=len(values), rays_per_kind=sum(row["rays"] for row in values.values()),
        face_count=sum(row["faces"] for row in values.values()),
        max_ray_error=max(row["max_ray_error"] for row in values.values()),
        max_lens_error=max(row["max_lens_error"] for row in values.values()),
        starts_inside=sum(row["inside"] for row in values.values()), original_world_transform=False,
        topology_changed=False,
        parser_sha256=hashlib.sha256((parser / "kritika_parser.py").read_bytes()).hexdigest(),
    )


def touch_duel_inputs(root, setup):
    from struct import iter_unpack
    from zenith_physics_duel import SIZE

    receipt = json.loads((root / "receipt.json").read_bytes())["duel"]
    data = (root / "duel.bin").read_bytes()
    words = (root / "words.le32").read_bytes()
    require(hashlib.sha256(data).hexdigest() == receipt["frames_sha256"], "duel state digest")
    require(hashlib.sha256(words).hexdigest() == receipt["words_sha256"], "duel input digest")
    require(receipt["frames"] == 1000 and len(data) == 1000 * SIZE and len(words) == 8000, "touch sizes")
    pairs = [list(values) for values in iter_unpack("<II", words)]
    native = [hashlib.sha256(data[i:i + SIZE]).hexdigest() for i in range(0, len(data), SIZE)]
    view = dict(origin=setup, pitch=-.18, yaw=.35, viewport=[1280, 720])
    return dict(uids=[311, 721], frames=pairs, camera=view), native


def duel_cli(output, library, path, data):
    from verify import invoke

    write(output / "trace.json", data)
    command = [
        sys.executable, "-B", ROOT / "tools/zenith_physics.py", "duel", "--library", library,
        "--map", path, "--input", "trace.json", "--output", "duel_camera.json",
    ]
    invoke(output, command, "duel-cli")
    return json.loads((output / "duel_camera.json").read_bytes())


def material_replay(api, request, path, published):
    from zenith_physics_duel import duel

    view = dict(request["camera"], self_fade=dict(origin="bottom-left", height=720))
    revised = duel(api, dict(request, camera=view), path)
    ranks = (ct.c_uint8 * 64)()
    require(api.library.kpu_camera_noise(ranks, 64) == 1, "missing camera ranks")
    restored = revised["camera"]["frames"]
    for flat, row in zip(published, restored, strict=True):
        material = row.pop("self_fade")
        require(row == flat, "opt-in changed corrected state")
        lo, hi, height, flip = material["words"]
        expected = sum(1 << i for i, rank in enumerate(ranks) if row["opacity"] * 64 >= rank + .5)
        require(height == 720 and flip == 1 and (lo | hi << 32) == expected, "incorrect restored mask")
    return len(restored)


def practice(library, selection, touch, output):
    from zenith_physics import bind
    from zenith_physics_duel import duel

    with selection.open("rb") as stream:
        rows = [json.loads(line) for line in stream if b'"original":"maps/RgEvent_Training05.exportedmap"' in line]
    require(len(rows) == 1, "training field required")
    heights, field = read_field(rows[0], selection.parent)
    anchor = [60 * field.dx, float(heights[50, 60]) + 1.5, 50 * field.dz]
    data, expected = touch_duel_inputs(touch, anchor)
    path = selection.parent / "maps/RgEvent_Training05.exportedmap"
    direct = duel_cli(output, library, path, data)
    require(direct["camera"]["terrain_sha256"] == rows[0]["sha256"], "CLI map mismatch")
    require(direct["sha256_by_tick"] == expected, "Java/C++ frame mismatch")
    require(not direct["camera"]["rejected"], "duel camera rejected")
    altered = [pair.copy() for pair in data["frames"]]
    revisions = []
    for tick in range(1, 991, 19):
        first = altered[tick - 1]
        revisions.append(dict(tick=tick, after=tick + 9, uid=311, input=first[0]))
        first[0] = (first[0] & ~3) | (2 if first[0] & 3 == 1 else 1)
    data["frames"] = altered
    api = bind(library)
    negative = duel(api, data, path)
    before = negative["camera"]["frames"]
    published = direct["camera"]["frames"]
    drift = sum(a != b for a, b in zip(before, published, strict=True))
    require(drift > 0, "altered motion not visible")
    data["corrections"] = revisions
    fixed = duel(api, data, path)
    require(fixed["sha256_by_tick"] == expected, "replayed states differ")
    require(fixed["camera"]["frames"] == published, "camera timeline not restored")
    labels = {}
    for frame in published:
        for quad in frame["sprites"]:
            serial = quad["serial"]
            if serial // 2 == frame["tick"]:
                labels[serial] = labels.get(serial, 0) * 10 + quad["glyph"]
    totals = [sum(loss for serial, loss in labels.items() if serial % 2 == seat) for seat in (0, 1)]
    expected_loss = [10000 - actor["fields"]["hp"] for actor in direct["last"]["actors"]]
    require(totals == expected_loss and len(labels) == direct["last"]["counts"]["scores"], "display value drift")
    return dict(
        label_events=len(labels), displayed_by_seat=totals,
        restored_masks=material_replay(api, data, path, published),
        glyphs=sum(len(frame["sprites"]) for frame in published),
        java_match=len(expected), corrections=len(revisions), resimulated=fixed["camera"]["corrected_steps"],
        changed_without_correction=drift, divergence_after_correction=0,
        safe=sum(bool(row["flags"] & 8) for row in published), android_hardware=False,
        map_sha256=rows[0]["sha256"], actor_placement="synthetic arena origin",
    )
