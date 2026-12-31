"""【模块职责】合成同一真实本机道场回放的双焦点镜位与权威击中跳字。
【上游入口与下游输出】显式固定 DLR1、原生库、作者碰撞几何与工具，输出高清 PNG 和来源账。
【线程模型与不变量】只读本机复演；无网络或账号数据，首帧无前态不凭空补伤害。
【安全修改指南】只运行经过人为审核的工具路径，不碰原版视图/角色包，不据镜头障碍反推战斗权威。
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from os import fstat
from pathlib import Path
import sys

from zenith_physics import bind, integer, number
from zenith_physics_camera import DuelCamera
from zenith_physics_hud import CAPTION_VIEWPORT as SIZE, DUEL_CAPTION_LIFETIME, duel_caption_age
from zenith_physics_duel import SIZE as SNAPSHOT_BYTES, configure, decode
from zenith_physics_replay import LIMIT, play, setup


SCORE_BIT = 8


def demand(check, note):
    if not check:
        raise ValueError(note)


def pinned(path, limit, expected):
    demand(path.is_file() and not path.is_symlink(), "expected an explicit regular local input")
    with path.open("rb") as source:
        size = fstat(source.fileno()).st_size
        demand(0 < size <= limit, "local input digest")
        payload = source.read(size + 1)
    demand(len(payload) == size and sha256(payload).hexdigest() == expected, "local input digest")
    return payload


def load_scene(path, digest):
    raw = json.loads(pinned(path, 1024 * 1024, digest))
    demand(raw.keys() == {"schema", "origin", "positions", "triangles", "view"}, "collision scene fields")
    demand(raw["schema"] == "zenith-owned-duel-camera-scene-v1", "owned camera collision scene required")
    view = raw["view"]
    demand(view.keys() == {"yaw", "pitch", "length", "minimum", "maximum", "fov_x", "focus"}, "camera knobs")
    demand(.22 <= number(view["focus"]) <= .38, "requires two distinct camera targets")
    vertices, triangles = raw["positions"], raw["triangles"]
    demand(3 <= len(vertices) <= 4096 and 1 <= len(triangles) <= 4096, "closed camera scene limits")
    return dict(**view, positions=vertices, triangles=triangles, origin=raw["origin"], viewport=list(SIZE),
                aspect=SIZE[0] / SIZE[1])


def snapshots(native, clip):
    configure(native)
    setup(native)
    demand(native.kpu_duel_backends() & 1, "no supported local replay backend")
    info, frames = play(native, clip, 0)
    decoded = []
    for index in range(0, len(frames), SNAPSHOT_BYTES):
        payload = frames[index:index + SNAPSHOT_BYTES]
        frame = decode(payload)
        demand(frame["tick"] == info["first"] + len(decoded), "native replay tick mismatch")
        decoded.append((frame, sha256(payload).hexdigest()))
    return info, decoded, sha256(frames).hexdigest()


def health(frame):
    return tuple(actor["fields"]["hp"] for actor in frame["actors"])


def score_changes(before, current):
    difference = [a - b for a, b in zip(health(before), health(current), strict=True)]
    events = []
    for i, value in enumerate(difference):
        demand(0 <= value <= 600, "unsupported native duel HP transition")
        striker = current["actors"][1 - i]["fields"]["event"]
        demand(bool(striker & SCORE_BIT) == bool(value), "score and target HP must agree")
        if value:
            events.append((i, value))
    new = current["counts"]["scores"] - before["counts"]["scores"]
    demand(new == len(events), "native global score count disagrees")
    return events


def verified_digits(sprites, live):
    observed = {}
    for sprite in sprites:
        serial = sprite["serial"]
        demand(serial in live, "unattributed hud glyph")
        digits = observed.setdefault(serial, [])
        digits.append(str(integer(sprite["glyph"], 0, 9)))
    for serial, digits in observed.items():
        demand(int("".join(digits)) == live[serial]["amount"], "layout changed real score")
    return [dict(serial=serial, **live[serial]) for serial in observed]


def expire_hits(live, tick):
    # Sequential replay inserts serials in tick/seat order. The oldest live
    # entry is therefore enough; keep the complete authoritative receipt separately.
    while live:
        oldest = next(iter(live))
        if duel_caption_age(tick, oldest // 2) < DUEL_CAPTION_LIFETIME:
            return
        del live[oldest]


def append_hits(before, snapshot, digest, local, live, all_hits):
    for seat, amount in score_changes(before, snapshot):
        hit = dict(tick=snapshot["tick"], targetSeat=seat, amount=amount, rawSha256=digest)
        live[2 * local + seat] = hit
        all_hits.append(hit)


def run_camera(native, view, decoded):
    camera = DuelCamera(native, view, None, len(decoded))
    before, live, results, all_hits = None, {}, [], []
    try:
        for local, (snapshot, digest) in enumerate(decoded, 1):
            expire_hits(live, local)
            if before is None:
                camera.hud.history[0] = (0, health(snapshot), ())
            else:
                append_hits(before, snapshot, digest, local, live, all_hits)
            camera.submit(local, dict(snapshot, tick=local))
            frame = camera.frames[local - 1]
            frame["tick"] = snapshot["tick"]
            players = [camera.locate(actor) for actor in snapshot["actors"]]
            digits = verified_digits(frame["sprites"], live)
            observed = dict(camera=frame, authoritativeDigits=digits, positions=players, snapshotSha256=digest)
            results.append(observed)
            before = snapshot
        return results, all_hits
    finally:
        camera.close()


def selected(rows, requested):
    candidates = []
    for row in rows:
        frame = row["camera"]
        if frame["status"] != 1 or not row["authoritativeDigits"]:
            continue
        visible = frame["primary"] + frame["secondary"]
        if all(.01 <= axis <= .99 for axis in visible):
            candidates.append(row)
    if requested is not None:
        candidates = [row for row in candidates if row["camera"]["tick"] == requested]
    demand(candidates, "no requested native frame with two visible actors and verified damage")
    return max(candidates, key=lambda row: len(row["authoritativeDigits"]))


def compose(row, root):
    from PIL import Image, ImageDraw

    camera = row["camera"]
    with Image.open(root / "caption" / f"caption-{camera['tick']}.png") as layer:
        captions = layer.convert("RGBA")
    base = Image.new("RGBA", SIZE, (12, 18, 26, 255))
    overlay = ImageDraw.Draw(base)
    for key, color in (("primary", "#4ee8bc"), ("secondary", "#72a7ff")):
        x, y = [value * size for value, size in zip(camera[key], SIZE, strict=True)]
        overlay.ellipse((x - 16, y - 16, x + 16, y + 16), outline=color, width=4)
    final = Image.alpha_composite(base, captions)
    demand(final.tobytes() != base.tobytes(), "confirmed glyphs produced no visible pixels")
    with (root / "duel.png").open("xb") as stream:
        final.save(stream, format="PNG")
    return sha256(final.tobytes()).hexdigest()


def view_record(args):
    from zenith_awakening_captions import render_caption

    clip = pinned(args.clip, LIMIT, args.clip_sha256)
    view = load_scene(args.scene, args.scene_sha256)
    pinned(args.library, 8 * 1024 ** 2, args.library_sha256)
    pinned(args.dxc, 16 * 1024 ** 2, args.dxc_sha256)
    pinned(args.cross, 16 * 1024 ** 2, args.cross_sha256)
    native = bind(args.library).library
    info, decoded, replay_sha = snapshots(native, clip)
    rows, hits = run_camera(native, view, decoded)
    pinned(args.library, 8 * 1024 ** 2, args.library_sha256)
    result = selected(rows, args.tick)
    output = args.output.resolve()
    output.mkdir()
    hud = dict(viewport=SIZE, frames=[result["camera"]])
    draw = render_caption(native, hud, output / "caption", args.dxc, args.cross)
    merged = compose(result, output)
    return dict(schema="zenith-duel-caption-view-v1", stock=False, scope="owned replay plus camera",
                source=dict(clipSha256=info["sha256"], sceneSha256=args.scene_sha256,
                            replaySha256=replay_sha, librarySha256=args.library_sha256,
                            replayFrames=info["ticks"]),
                observedScores=hits,
                rejectedCameras=sum(row["camera"]["status"] != 1 for row in rows),
                selected=result, render=draw, composedSha256=merged)


def run(args):
    try:
        report = view_record(args)
        with (args.output / "receipt.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.write("\n")
        print(json.dumps(dict(tick=report["selected"]["camera"]["tick"], sha256=report["composedSha256"])))
        return 0
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as error:
        print(f"duel-caption: {error}", file=sys.stderr)
        return 2


def options(parser):
    for role in ("clip", "scene", "library", "dxc", "cross"):
        parser.add_argument("--" + role, required=True, type=Path)
        parser.add_argument("--" + role + "-sha256", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--tick", type=int)
    parser.set_defaults(handler=run)


def register(commands):
    options(commands.add_parser("duel-caption", help="replay two native seats and compose true hit captions"))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    options(cli)
    raise SystemExit(run(cli.parse_args()))
