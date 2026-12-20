"""【模块职责】把显式原创残片网格与平面四元数动画绑定为现有工坊 Motion。
【上游入口与下游输出】本机明确选择三个成员的作者 ZIP；不自称 FE126 原版动画。
【线程模型与不变量】只读、无新会话层；网格和动画分别固定摘要，动画严格为刚性骨骼。
【安全修改指南】不猜原版绑定、维持解包限制和已验证模态隔离。
"""
from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo
import json

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from p9_native_clip import pose
from zenith.mesh.native import read_surface
from zenith.mesh.rig import Motion, require


MEMBERS = {"author-flat.json": 8192, "body.mesh": 262144, "rotations.f32le": 65536}
LIFE = "author-life.json"
LIFE_BYTES = 32768
LIFE_SCHEMAS = ("zenith-author-life-v1", "zenith-author-life-v2")
SELECTION_SCHEMAS = ("zenith-author-life-selection-v1", "zenith-author-life-selection-v2")


def read(archive, name):
    info = archive.getinfo(name)
    require(0 < info.file_size <= (LIFE_BYTES if name == LIFE else MEMBERS[name]), "Author member size")
    with archive.open(info) as stream:
        return stream.read(info.file_size + 1)


def matrices(doc, raw):
    bones = doc["bones"]
    require(isinstance(bones, list) and 2 <= len(bones) <= 16, "Author bones")
    names, parent, rest = [], [], []
    for i, (tag, node, xyz) in enumerate(bones):
        require(isinstance(tag, str) and 1 <= len(tag) <= 32 and tag not in names, "Author bone name")
        require(type(node) is int and -1 <= node < i and (i == 0) == (node == -1), "Author hierarchy")
        require(isinstance(xyz, list) and len(xyz) == 3, "Author rest translation")
        names.append(tag)
        parent.append(node)
        rest.append(xyz)
    rest = np.asarray(rest, dtype=np.float64)
    require(np.isfinite(rest).all() and np.max(abs(rest)) <= 10, "Author translation bounds")
    n, frames = len(bones), doc["frames"]
    require(type(frames) is int and 3 <= frames <= 120 and len(raw) == frames * n * 16, "Author frame bytes")
    q = np.frombuffer(raw, "<f4").reshape(frames, n, 4).copy()
    require(np.isfinite(q).all() and np.allclose(np.linalg.norm(q, axis=2), 1, rtol=0, atol=1e-5),
            "Author frame rotations must be unit quaternions")
    identity = np.broadcast_to([0., 0., 0., 1.], (1, n, 4)).copy()
    bind = pose(parent, identity, rest[None], np.ones((1, n, 3)))[0]
    motions = pose(parent, q, np.broadcast_to(rest, (frames, n, 3)), np.ones((frames, n, 3)))
    return tuple(names), motions @ np.linalg.inv(bind)


def life_track(archive, manifest, names):
    if LIFE not in archive.namelist():
        return None
    raw = read(archive, LIFE)
    require(sha256(raw).hexdigest() == manifest["lifeSha256"], "Author life digest mismatch")
    value = json.loads(raw)
    require(isinstance(value, dict) and value.get("schema") in LIFE_SCHEMAS
            and value.get("meshSha256") == manifest["meshSha256"]
            and value.get("motionSha256") == manifest["motionSha256"], "Author life binding mismatch")
    bones = manifest["bones"]
    require(names == ("chest", "head") and bones[1][1] == 0, "Explicit author chest/head hierarchy required")
    tracks = value.get("poses")
    require(isinstance(tracks, list) and len(tracks) == manifest["frames"], "Author life frame count")
    pitch = value["schema"] == LIFE_SCHEMAS[1]
    if pitch:
        require(manifest["fps"] == 30, "Author braking requires 30 Hz poses")
    chest = np.asarray(bones[0][2])
    head = chest + np.asarray(bones[1][2])
    return (np.asarray([chest, head]) if pitch else head, tuple(life_pose(x, pitch) for x in tracks))


def life_pose(value, pitch=False):
    require(isinstance(value, list) and len(value) == 3 + int(pitch), "Author life pose shape")
    combat, breath, q = value[:3]
    require(type(combat) is bool and type(breath) in (float, int) and abs(breath) <= .037,
            "Author life breath bound")
    require(isinstance(q, list) and len(q) == 4 and all(type(n) in (int, float) and abs(n) <= 1 for n in q),
            "Author life gaze shape")
    require(np.isfinite(q).all() and abs(np.linalg.norm(q) - 1) <= 1e-8
            and abs(q[0]) >= np.cos(np.deg2rad(7)) - 1e-8, "Author life gaze bound")
    if pitch:
        angle = value[3]
        require(type(angle) in (int, float) and 0 <= angle <= np.pi / 20 and (not combat or angle == 0),
                "Author braking pitch bound or combat weight")
        return combat, breath, q, angle
    return combat, breath, q


def load(archive):
    files = archive.namelist()
    allowed = set(MEMBERS) | ({LIFE} if LIFE in files else set())
    require(len(files) == len(allowed) and set(files) == allowed, "Author ZIP members")
    manifest = read(archive, "author-flat.json")
    doc = json.loads(manifest)
    required = {"format", "meshSha256", "motionSha256", "bones", "frames", "fps"}
    if LIFE in files:
        required.add("lifeSha256")
    require(isinstance(doc, dict) and doc.keys() == required and doc["format"] == "zenith-author-flat-v1",
            "Author flat format")
    mesh, motion = read(archive, "body.mesh"), read(archive, "rotations.f32le")
    require(sha256(mesh).hexdigest() == doc["meshSha256"] and sha256(motion).hexdigest() == doc["motionSha256"],
            "Author mesh or motion digest mismatch")
    fps = doc["fps"]
    require(type(fps) in (int, float) and 1 <= fps <= 30, "Author frame rate")
    names, skin = matrices(doc, motion)
    surface = read_surface(mesh)
    require(surface.has_skin and len(surface.positions) <= 2048 and surface.bones.max() < len(names),
            "Author mesh weights do not match declared bones")
    report = dict(authorFlat=True, sourceSha256={"mesh": doc["meshSha256"], "anim": doc["motionSha256"]},
                  descriptorSha256=sha256(manifest).hexdigest(), frames=len(skin), fps=fps)
    life = life_track(archive, doc, names)
    if life is not None:
        require(set(surface.bones) == {0, 1}, "Both author life bones must carry skin")
        report["authorLife"] = life
    return Motion(surface, skin, names, float(fps), report)


def file_bytes(path, limit):
    require(path.is_file() and not path.is_symlink(), "Choose a regular local author input")
    with path.open("rb") as stream:
        blob = stream.read(limit + 1)
    require(0 < len(blob) <= limit, "Author source size")
    return blob


def bind_life(doc, raw):
    selection = json.loads(raw)
    require(isinstance(selection, dict) and selection.keys() == {"schema", "fps", "poses"}
            and selection["schema"] in SELECTION_SCHEMAS, "Author life selection format")
    require(selection["fps"] == doc["fps"] == 30 and isinstance(selection["poses"], list)
            and len(selection["poses"]) == doc["frames"], "Author life selection requires matching 30 Hz frames")
    index = SELECTION_SCHEMAS.index(selection["schema"])
    life = dict(schema=LIFE_SCHEMAS[index], meshSha256=doc["meshSha256"],
                motionSha256=doc["motionSha256"], poses=selection["poses"])
    raw = json.dumps(life, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    doc["lifeSha256"] = sha256(raw).hexdigest()
    return raw


def bundle(mesh, rotations, skeleton, fps, life_selection=None):
    bones = json.loads(skeleton)
    require(len(rotations) % (16 * max(1, len(bones))) == 0, "Rotation stream does not fit the skeleton")
    frames = len(rotations) // (16 * max(1, len(bones)))
    doc = dict(format="zenith-author-flat-v1", meshSha256=sha256(mesh).hexdigest(),
               motionSha256=sha256(rotations).hexdigest(), bones=bones, frames=frames, fps=fps)
    members = {"body.mesh": mesh, "rotations.f32le": rotations}
    if life_selection is not None:
        members[LIFE] = bind_life(doc, life_selection)
    manifest = json.dumps(doc, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    destination = BytesIO()
    with ZipFile(destination, "w") as archive:
        for name, data in {"author-flat.json": manifest, **members}.items():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, data)
    destination.seek(0)
    with ZipFile(destination) as archive:
        load(archive)
    return destination.getvalue(), doc


def main():
    parser = ArgumentParser(description="Package an owned body mesh and explicit author-flat rotations")
    parser.add_argument("--mesh", required=True, type=Path, help="owned skinned mesh with verified weights")
    parser.add_argument("--rotations", required=True, type=Path,
                        help="LE float32 XYZW quaternions, frame-major then bone order")
    parser.add_argument("--bones", required=True, type=Path,
                        help="JSON rows [name, parent index (-1 root), local rest XYZ]")
    parser.add_argument("--fps", required=True, type=float)
    parser.add_argument("--output", required=True, type=Path, help="new ZIP, never overwrite")
    parser.add_argument("--life-selection", type=Path,
                        help="optional local visual selection at 30 Hz; author bones must be chest then head")
    args = parser.parse_args()
    try:
        mesh = file_bytes(args.mesh, MEMBERS["body.mesh"])
        rotations = file_bytes(args.rotations, MEMBERS["rotations.f32le"])
        bones = file_bytes(args.bones, MEMBERS["author-flat.json"])
        selection = None
        if args.life_selection is not None:
            selection = file_bytes(args.life_selection, LIFE_BYTES)
        result, doc = bundle(mesh, rotations, bones, args.fps, selection)
        require(args.output.suffix.lower() == ".zip", "Choose a new .zip output")
        with args.output.open("xb") as stream:
            stream.write(result)
    except (ValueError, OSError, TypeError, KeyError, ArithmeticError, RuntimeError) as exc:
        parser.exit(2, f"Author bundle refused: {exc}\n")
    receipt = dict(format=doc["format"], frames=doc["frames"], meshSha256=doc["meshSha256"],
                   motionSha256=doc["motionSha256"], zipSha256=sha256(result).hexdigest())
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
