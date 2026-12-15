# 【模块职责】将三份用户授权的普通跑步标记按平移放入实图水层，追踪足底反冲量与水面采样。
# 【上游入口与下游输出】核地图字节与片段原键，再走 water-zones 工具分派，输出摘要而非骨骼坐标。
# 【线程模型与不变量】同层六条足迹流；成对比较有无下一步水平回馈，不用原地振动代替脚部轨迹。
# 【安全修改指南（供人类与轻量 AI 阅读）】摆放、质量、足底厚度均为自有演练参数，不能称为原始站位或原版实测。
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import tempfile

import numpy as np

import fabric_oracle as rigs
from verify import sha
from zenith_physics import dispatch, register
from zenith_physics_capture import require
from zenith_physics_catalog import lattice, manifest
from zenith_physics_rebuild import rebuild
import zenith_physics_cloth as cloth


SECONDS = 1. / 240.


def load_tracks(path):
    bones, clips, hashes = rigs.load(path)
    chosen = {}
    for owner, row in clips:
        if PurePosixPath(row["source"]).name != owner + "_FastRun.anim":
            continue
        require(owner not in chosen, "duplicate primary run")
        poses, detail = cloth.original(path, owner, row, bones[owner])
        error = rigs.source_error(path, row, bones[owner], poses)
        require(error < 1.e-12, "source key changed")
        buffer = np.frombuffer(poses, dtype=np.float64).reshape((-1, 64))
        feet = buffer[:, :60].reshape((-1, 20, 3))[:, (16, 19), :].copy()
        speed = np.linalg.norm(np.diff(feet, axis=0), axis=2).max() / SECONDS
        info = dict(
            skeleton=hashes[owner], clip=row["sha256"], key_error=error, keys=detail["frames"],
            microsteps=len(feet) - 1, max_marker_speed=float(speed),
        )
        chosen[owner] = feet, info
    require(set(chosen) == set(rigs.OWNERS), "primary runs not found")
    tracks = [chosen[owner][0] for owner in rigs.OWNERS]
    return tracks, [chosen[owner][1] for owner in rigs.OWNERS]


def place(tiles, surface, dx):
    wet = [point for point, depth in tiles.items() if depth > 1.e-4]
    require(wet, "no usable wet center")
    x, z = min(wet, key=lambda p: (abs(tiles[p] - .12), p))
    depth = tiles[x, z]
    return np.asarray(((x + .5) * dx, surface - depth, (z + .5) * dx))


def paths(key, tiles, tracks):
    name, surface, spacing = key
    point = place(tiles, surface, spacing)
    events = []
    for owner, feet in enumerate(tracks):
        world = feet.reshape((-1, 3))
        lowest = np.argmin(world[:, 1])
        transformed = feet + (point - world[lowest])
        for side in range(2):
            values = transformed[:, side, :].tolist()
            for tick, (start, finish) in enumerate(zip(values, values[1:])):
                motion = {"start": start, "finish": finish, "radius": .08, "mass": 4.}
                motion["stream"] = 1 + 2 * owner + side
                events.append(dict(map=name, surfaceY=surface, spacing=spacing, tick=tick, sole=motion))
    return events


def catalog(file, maps):
    source = json.loads(file.read_bytes())
    _, entries = manifest(source)
    layers, _, _ = lattice(source)
    require(len(entries) == 23 and len(layers) == 31, "expected all map layers")
    require(len(source["zones"]) == 18606, "water-zone count")
    for name, item in entries.items():
        path = maps / (name + ".exportedmap")
        require(path.is_file() and not path.is_symlink(), "missing original map")
        require(sha(path) == item["sha256"], "original bytes differ")
    return source, layers


def play(api, root, source, inventory, events, steps):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(required=True))
    with tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8", dir=root, suffix=".json") as handle:
        json.dump(events, handle, allow_nan=False, separators=(",", ":"))
        handle.flush()
        args = parser.parse_args((
            "physics", "water-zones", "--library", api.library._name,
            "--inventory", str(inventory), "--steps", str(steps), "--seconds", str(SECONDS),
            "--sources", handle.name,
        ))
        return dispatch(api, source, args)


def verify_streams(traces, expected):
    state = {}
    error = 0.
    feedback = 0
    for item in traces:
        identifier = item["stream"]
        previous = state.get(identifier)
        if previous is None:
            require(item["tick"] == 0, "missing first tick")
        else:
            require(item["tick"] == previous["tick"] + 1, "discontinuous source")
        for axis in range(2):
            old = previous["velocity"][axis] if previous else 0.
            start = previous["offset"][axis] if previous else 0.
            expected_speed = old - item["water_impulse"][axis] / 4.
            error = max(error, abs(expected_speed - item["velocity"][axis]))
            error = max(error, abs(start + SECONDS * old - item["offset"][axis]))
        feedback += int(math.hypot(*item["offset"]) > 0.)
        state[identifier] = item
    counts = Counter(item["stream"] for item in traces)
    require([counts[i] for i in range(1, 7)] == expected, "missing foot samples")
    return error, feedback


def summarize(row, baseline, expected):
    first = row["footsteps"]
    trace = first["traces"]
    error, changed = verify_streams(trace, expected)
    require(row["map"] == baseline["map"] and row["surfaceY"] == baseline["surfaceY"], "layer order")
    require(not baseline["footsteps"]["streams"], "invalid open-loop control")
    normal = max(abs(math.hypot(*p["normal"]) - 1.) for p in trace)
    tilt = max(math.hypot(p["normal"][0], p["normal"][2]) for p in trace)
    balance = max(math.hypot(*(x + y for x, y in zip(p["water_impulse"], p["body_impulse"]))) for p in trace)
    source = hashlib.sha256(json.dumps(trace, allow_nan=False, sort_keys=True).encode()).hexdigest()
    require(min(p["drag_loss"] for p in trace) >= 0., "negative dissipation")
    budget = max(p["radial_work"] - p["vertical_budget"] for p in trace)
    require(budget <= 1.e-12, "radial work exceeds vertical budget")
    return dict(
        map_sha256=row["declared_map_sha256"], paths=len(trace), active=first["wet"], spray=first["spray"],
        streams=first["streams"], feedback=changed, velocity_residual=error, reciprocal=balance,
        peak_tilt=tilt, normal=normal, volume=row["relative_drift"], min_depth=row["min_h"],
        drag=first["drag_loss"], radial=first["radial_work"], vertical=first["vertical_budget"],
        different=row["state_sha256"] != baseline["state_sha256"], sha256=row["state_sha256"],
        open_loop_sha256=baseline["state_sha256"], audit_sha256=source,
    )


def motion(api, output, catalog_file, maps, inventory, selection):
    tracks, clips = load_tracks(selection)
    source, layers = catalog(catalog_file, maps)
    rebuilt = rebuild(source, maps, inventory)
    require(rebuilt["zones"] == source["zones"], "redecoded source differs")
    require(rebuilt["maps"] == source["maps"] and rebuilt["index"] == source["index"], "map mismatch")
    samples = [len(track) - 1 for track in tracks]
    expected = tuple(n for n in samples for _ in range(2))
    events = []
    for key, tiles in sorted(layers.items()):
        events.extend(paths(key, tiles, tracks))
    closed = play(api, output, source, inventory, events, max(samples))
    for event in events:
        event["sole"]["stream"] = 0
    opened = play(api, output, source, inventory, events, max(samples))
    rows = []
    for a, b in zip(closed["layers"], opened["layers"], strict=True):
        rows.append(summarize(a, b, list(expected)))
    require(len(rows) == 31, "missing water layer")
    totals = {k: sum(row[k] for row in rows) for k in ("paths", "active", "spray", "streams", "feedback")}
    peaks = {k: max(row[k] for row in rows) for k in ("velocity_residual", "reciprocal", "normal", "volume")}
    return dict(
        clips=clips, totals=totals, maxima=peaks, layers=rows,
        maps=closed["maps"], zones=closed["zones"], different=sum(row["different"] for row in rows),
        changed_normals=sum(row["peak_tilt"] > 0 for row in rows),
        user_defined_test_mass=True, game_placement=False, game_footwear=False,
        inventory_sha256=closed["verified_inventory_sha256"], verified_zones=len(rebuilt["zones"]),
        roundtrips=sum(row["roundtrip"] for row in rebuilt["comparison"]),
    )
