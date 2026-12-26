# 【模块职责】从统一客户端工具或独立命令行驱动接触、转动、浅水和只读 FE126 地形水面。
# 【上游入口与下游输出】register(subparsers) 接入命令树；读取 JSON 和显式指定的自建 C 桥，输出计算后状态。
# 【线程模型与不变量】每次调用独占输入数组，不执行输入中的命令；不改动原图和已有输出。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增桥字段时先变更 ABI 版本，再运行 zenith_physics_tests/verify.py。
import argparse
import ctypes as ct
import hashlib
import json
import math
import os
from pathlib import Path
import sys


# Release basename selected by the same platform rule as engine_physics_next/Makefile.
PHYSICS_RELEASE_NAME = "kritika_physics_next.dll" if os.name == "nt" else "libkritika_physics_next.so"


class WaterCell(ct.Structure):
    _fields_ = [(name, ct.c_double) for name in ("h", "hu", "hv", "bed")]

    def values(self):
        return [self.h, self.hu, self.hv, self.bed]


Vector = ct.POINTER(ct.c_double)
WaterPointer = ct.POINTER(WaterCell)
Contact = ct.CFUNCTYPE(ct.c_int, Vector, ct.c_double, ct.c_double, Vector)
Rotate = ct.CFUNCTYPE(ct.c_int, Vector, Vector, ct.c_double)
Water = ct.CFUNCTYPE(
    ct.c_int, WaterPointer, ct.c_uint32, ct.c_uint32, ct.c_double, ct.c_double, WaterPointer, ct.c_uint32
)


class PhysicsTable(ct.Structure):
    _fields_ = [
        ("abi", ct.c_uint32), ("bytes", ct.c_uint32),
        ("contact", Contact), ("rotate", Rotate), ("water", Water),
    ]


def bind(library):
    native = ct.CDLL(str(library.resolve(strict=True)))
    get_table = native.kpu_register_v1
    get_table.argtypes = (ct.c_uint32, ct.c_uint32)
    get_table.restype = ct.POINTER(PhysicsTable)
    address = get_table(1, ct.sizeof(PhysicsTable))
    if not address:
        raise RuntimeError("physics ABI version or layout rejected")
    table = address.contents
    if table.abi != 1 or table.bytes != ct.sizeof(PhysicsTable):
        raise RuntimeError("incompatible physics table")
    if not table.contact or not table.rotate or not table.water:
        raise RuntimeError("incomplete physics table")
    table.library = native
    return table


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("a finite number is required")
    return float(value)


def vector(values, count):
    if not isinstance(values, list) or len(values) != count:
        raise ValueError(f"expected an array of {count} numbers")
    return (ct.c_double * count)(*(number(v) for v in values))


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"expected integer in [{low}, {high}]")
    return value


def contact(api, data):
    velocity = vector(data["velocity"], 3)
    impulse = vector(data["impulse"], 3)
    if not api.contact(velocity, number(data["step_mass"]), number(data["friction"]), impulse):
        raise ValueError("contact step rejected")
    return {"impulse": impulse[:], "delta": [v - old for v, old in zip(impulse, data["impulse"])]}


def rotate(api, data):
    state = vector(data["state"], 7)
    principal = vector(data["principal"], 3)
    steps = integer(data.get("steps", 1), 1, 1000000)
    seconds = number(data["seconds"])
    for index in range(steps):
        if not api.rotate(state, principal, seconds):
            raise ValueError(f"rotation rejected at step {index + 1}")
    return {"steps": steps, "state": state[:]}


def water(api, data):
    width = integer(data["width"], 2, 256)
    height = integer(data["height"], 2, 256)
    count = width * height
    steps = integer(data.get("steps", 1), 1, min(10000, 81920000 // count))
    if not isinstance(data["cells"], list) or len(data["cells"]) != count:
        raise ValueError("water cell count mismatch")
    spacing = number(data["spacing"])
    seconds = number(data["seconds"])
    cells = (WaterCell * count)(*(WaterCell(*vector(cell, 4)) for cell in data["cells"]))
    scratch = (WaterCell * count)()
    before = math.fsum(cell.h for cell in cells)
    for index in range(steps):
        if not api.water(cells, width, height, spacing, seconds, scratch, count):
            raise ValueError(f"water step rejected at step {index + 1}")
    drift = math.fsum(cell.h for cell in cells) - before
    return {
        "width": width, "height": height, "spacing": spacing, "steps": steps,
        "volume_drift_m3": drift * spacing * spacing,
        "cells": [cell.values() for cell in cells],
    }


def read_tile(source, config):
    # 只使用原有 Map 的只读结构化解码和双线性地形查询；不调用任何地图编辑器。
    from p9_map_water_unlocker import Map

    model = Map(source.read_bytes())
    width, height, dx, dz, _ = model.terrain()
    if dx != dz or not math.isfinite(dx):
        raise ValueError("water bridge requires square native cells")
    selected = integer(config["pool"], 0, 65535)
    start_x = integer(config["x"], 0, width - 2)
    start_z = integer(config["z"], 0, height - 2)
    size = integer(config["size"], 2, min(256, width - 1 - start_x, height - 1 - start_z))
    surfaces = {}
    for patch in model.pools():
        if patch.get("pool") != selected:
            continue
        x, z = patch["polygon"][0]
        key = round(x / dx), round(z / dz)
        if key in surfaces and surfaces[key] != patch["y"]:
            raise ValueError("inconsistent native water levels")
        surfaces[key] = patch["y"]
    cells = []
    for z in range(start_z, start_z + size):
        for x in range(start_x, start_x + size):
            if (x, z) not in surfaces:
                raise ValueError(f"no verified horizontal pool tile at ({x}, {z})")
            surface = surfaces[x, z]
            depth = model.depth((x + .5) * dx, (z + .5) * dz, surface)
            cells.append([max(0., number(depth)), 0., 0., surface - depth])
    return dict(width=size, height=size, spacing=dx, cells=cells, sha256=model.sha)


def map_water(api, data, source):
    if source is None:
        raise ValueError("supply a local exportedmap via --map")
    tile = read_tile(source, data)
    tile["steps"] = data.get("steps", 1)
    tile["seconds"] = data["seconds"]
    size = tile["width"]
    for impulse in data.get("sources", []):
        x = integer(impulse["x"], 0, size - 1)
        z = integer(impulse["z"], 0, size - 1)
        cell = tile["cells"][z * size + x]
        if cell[0] <= 0:
            raise ValueError("cannot apply wet source to dry terrain")
        cell[1] += number(impulse["hu"])
        cell[2] += number(impulse["hv"])
    return {**water(api, tile), "source_sha256": tile["sha256"], "boundary": "closed_local_tile"}


def camera_source(args):
    folder = getattr(args, "ground_cache", None)
    identity = getattr(args, "ground_key", None)
    index = getattr(args, "stage_index", None)
    digest = getattr(args, "stage_index_sha256", None)
    name = getattr(args, "stage", None)
    sector = getattr(args, "sector", None)
    if any(value is not None for value in (index, digest, name, sector)):
        if identity is not None or not all((index, digest, name, folder)) or args.map:
            raise ValueError("stage requires only a ground cache, stage index and pinned digest")
        if args.operator not in ("camera", "shot", "duel", "awakening-preview"):
            raise ValueError("stage camera does not apply to this operator")
        from zenith_stage_ground import stage_key

        identity = stage_key(index, digest, name, sector)
    if folder is None and identity is None:
        return args.map
    if args.operator not in ("camera", "shot", "duel", "awakening-preview") or args.map:
        raise ValueError("ground cache replaces --map only for camera, shot or duel")
    if folder is None or not identity:
        raise ValueError("provide --ground-cache and --ground-key together")
    from zenith_preload_ground import GroundKey

    return GroundKey(folder, identity)


def preview_with_caption(api, data, source, args):
    from zenith_awakening_preview import preview

    report = preview(api, data, source, args.awakening_skill_xml, args.awakening_skill_sha256)
    caption_options = (
        getattr(args, "caption_frame_dir", None),
        getattr(args, "caption_dxc", None),
        getattr(args, "caption_spirv_cross", None),
    )
    if any(caption_options):
        if not all(caption_options):
            raise ValueError("caption export requires the directory and both explicit compiler paths")
        from zenith_awakening_captions import render_caption

        report["caption_render"] = render_caption(api.library, report["native_hud"], *caption_options)
    return report


def reject_nonpreview_options(args):
    if any(getattr(args, key, None) for key in ("caption_frame_dir", "caption_dxc", "caption_spirv_cross")):
        raise ValueError("caption export is available only in awakening-preview")
    if getattr(args, "awakening_skill_xml", None) is not None or getattr(args, "awakening_skill_sha256", None):
        raise ValueError("awakening skill source options require awakening-preview")


def practice_requested(args):
    seasons = ("judge_jar", "prior_tape", "save_tape", "watch_tape")
    active = any(getattr(args, name, None) for name in seasons)
    if active and args.operator != "duel":
        raise ValueError("practice tapes require duel")
    if getattr(args, "style_director", False) and (args.operator != "duel" or not active):
        raise ValueError("--style-director requires a judged local duel")
    return active


def dispatch_duel(api, data, source, args, season):
    if season:
        from zenith_practice_ladder import ranked

        return ranked(api, data, source, args)
    from zenith_physics_duel import duel

    return duel(api, data, source)


def dispatch(api, data, args):
    source = camera_source(args)
    season = practice_requested(args)
    if args.operator == "water-refresh":
        from zenith_physics_rebuild import refresh

        if args.map or args.emit_cells or args.sources:
            raise ValueError("water-refresh requires whole maps, without synthetic sources")
        return refresh(api, data, args)
    if args.maps:
        raise ValueError("--maps only applies to water-refresh")
    if args.operator != "water-zones" and (args.sources or args.emit_cells or args.inventory):
        raise ValueError("catalog options require water-zones")
    if args.operator == "awakening-preview":
        return preview_with_caption(api, data, source, args)
    reject_nonpreview_options(args)
    if args.operator == "shot":
        from zenith_physics_camera import camera_take

        return camera_take(api, data, source)
    if args.operator == "camera":
        from zenith_physics_camera import camera

        return camera(api, data, source)
    if args.map and args.operator not in ("map-water", "duel"):
        raise ValueError("--map requires shot, camera, duel or map-water")
    return dispatch_simulation(api, data, args, source, season)


def dispatch_simulation(api, data, args, source, season):
    if args.operator == "replay":
        from zenith_physics_replay import replay

        return replay(api, data)
    if args.operator == "cloth":
        from zenith_physics_cloth import cloth

        return cloth(api, data)
    if args.operator == "labels":
        from zenith_physics_hud import labels

        return labels(api, data)
    if args.operator == "water-zones":
        from zenith_physics_catalog import run_catalog

        return run_catalog(api, data, args)
    if args.operator in ("blend", "spring", "trail"):
        from zenith_physics_motion import motion

        return motion(api, args.operator, data)
    if args.operator in ("slice", "slice-room"):
        from zenith_physics_slice import slice_mesh

        return slice_mesh(api, data, args.operator == "slice-room")
    if args.operator == "scene-strike":
        from zenith_scene_strike import strike_scene

        return strike_scene(api, data)
    if args.operator == "sweep":
        from zenith_physics_sweep import sweep

        return sweep(api, data)
    if args.operator in ("duel-branch", "duel-branch-view"):
        from zenith_duel_branch import branch

        return branch(api, data, view=args.operator == "duel-branch-view")
    if args.operator == "duel":
        return dispatch_duel(api, data, source, args, season)
    if args.operator == "map-water":
        return map_water(api, data, args.map)
    handlers = {"contact": contact, "rotate": rotate, "water": water}
    return handlers[args.operator](api, data)


def run(args):
    try:
        api = bind(args.library)
        if getattr(args, "watch_tape", None) and not args.input:
            payload = "{}"
        else:
            payload = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("JSON root must be an object")
        result = dispatch(api, data, args)
        result["input_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        result["operator"] = args.operator
        result["abi"] = api.abi
        text = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="\n") as target:
                target.write(text + "\n")
        else:
            print(text)
        return 0
    except (ArithmeticError, AttributeError, OSError, TypeError, ValueError, KeyError, RuntimeError) as error:
        print(f"physics: {error}", file=sys.stderr)
        return 2


def options(parser):
    modes = ("contact", "rotate", "water", "map-water", "water-zones", "duel", "slice", "slice-room")
    additional = ("blend", "spring", "trail", "sweep", "water-refresh", "camera", "shot", "labels", "cloth")
    playable = ("replay", "scene-strike", "awakening-preview", "duel-branch", "duel-branch-view")
    parser.add_argument("operator", choices=modes + additional + playable)
    parser.add_argument("--library", type=Path, required=True, help="path to your locally built physics library")
    parser.add_argument("--input", type=Path, help="UTF-8 JSON; default: standard input")
    parser.add_argument("--output", type=Path, help="new UTF-8 JSON; default: standard output")
    parser.add_argument("--map", type=Path, help="read-only original FE126 exportedmap")
    parser.add_argument("--ground-cache", type=Path, help="private camera height cache")
    parser.add_argument("--ground-key", help="map SHA-256:packet SHA-256 from your trusted local compile")
    parser.add_argument("--stage-index", type=Path, help="index compiled by zenith_stage_ground.py")
    parser.add_argument("--stage-index-sha256", help="pin from the trusted local build")
    parser.add_argument("--stage", help="exact StageList name")
    parser.add_argument("--sector", help="exact sector; omit to use the authoritative start")
    parser.add_argument("--caption-frame-dir", type=Path, help="new explicit directory for two HD RGBA frames")
    parser.add_argument("--caption-dxc", type=Path, help="trusted local DXC executable")
    parser.add_argument("--caption-spirv-cross", type=Path, help="trusted local SPIRV-Cross executable")
    parser.add_argument("--awakening-skill-xml", type=Path, help="explicit original skill XML")
    parser.add_argument("--awakening-skill-sha256", help="SHA-256 pin of the local skill XML")
    parser.add_argument("--maps", type=Path, help="directory with original, flat FE126 map files")
    parser.add_argument("--inventory", type=Path, help="require exact map hashes and successful roundtrip")
    parser.add_argument("--sources", type=Path, help="initial water momentum or timed sole paths in JSON")
    parser.add_argument("--steps", type=int, default=1, help="water-zones steps")
    parser.add_argument("--seconds", type=float, default=1 / 120, help="water-zones step in seconds")
    parser.add_argument("--emit-cells", action="store_true", help="include each active water-zones state")
    parser.add_argument("--judge-jar", type=Path, help="your trusted local Java 21 practice server JAR")
    parser.add_argument("--style-director", action="store_true",
                        help="display optional style cues from the local dual-run practice judge")
    parser.add_argument("--prior-tape", type=Path, action="append", default=[], help="prior .zdl, in order")
    parser.add_argument("--save-tape", type=Path, help="new .zdl for a complete 90-second practice match")
    parser.add_argument("--watch-tape", type=Path, help="replay a .zdl; optional camera and backend in --input")
    parser.set_defaults(handler=run, run=run)


def register(subparsers):
    options(subparsers.add_parser("physics", help="advance native contacts, rotations and shallow water"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    options(cli)
    raise SystemExit(run(cli.parse_args()))
