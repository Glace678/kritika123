"""【模块职责】调用正式切割桥采集完整两侧网格和原生拒绝回执。
【上游入口与下游输出】冷验收提供新编物理库、挑战值与一个进程序号；输出原始逐切面记录。
【线程模型与不变量】单独进程、顺序运行；全部用自写几何和本机原生房间夹具，不读商用模型。
【安全修改指南（供人类与轻量 AI 阅读）】新增夹具须在服务端独立复算拓扑和体积，不能输出预置结论。
"""
import ctypes as ct
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import sys

LOCAL = Path(__file__).resolve().parent
sys.path.insert(0, str(LOCAL))

from zenith_physics import PHYSICS_RELEASE_NAME, bind, vector
from zenith_physics_slice import Handle, active_pieces, configure, geometry, prepare, slice_mesh


CASES = ("concave", "annulus", "islands", "near_vertex", "room")
NEGATIVE = {"open": -1, "winding": -1, "disjoint": -2, "zero_normal": 0}
REPETITIONS = 8
MESH_KEYS = ("positions", "triangles")
SIDE_KEYS = MESH_KEYS + ("cap_begin", "cap_normal", "euler", "loops", "holes", "perturbed", "volume")
ROOM_KEYS = ("seed", "tick", "piece", "piece_count")


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def select(mesh, keys):
    return {key: mesh[key] for key in keys}


def emit(row):
    print(json.dumps(row, allow_nan=False))


def serial(nonce, lane, index):
    key = bytes.fromhex(nonce) + bytes((lane, index))
    return int.from_bytes(sha256(key).digest()[:4], "little")


def authored(kind, seed):
    from mesh_fixtures import islands, plane, prism

    side_count = 12 + 4 * (seed % 4)
    cut = plane(seed)
    shape = prism(side_count, star=.28 + (seed % 11) / 80)
    if kind == "annulus":
        shape = prism(side_count, True)
        cut = [cut[0] * .09, cut[1] * .09, 1., cut[3]]
    if kind == "islands":
        shape = islands()
        cut = [cut[0] * .03, cut[1] * .03, 1., cut[3]]
    if kind == "near_vertex":
        cut = [1., 0., 0., (seed % 17) * 1.e-16]
    return shape, cut


def room_slice(api, seed, cut):
    tick, pieces = active_pieces(api.library, seed)
    chosen = seed % len(pieces)
    cut[3] = 0.
    result = slice_mesh(api, dict(seed=seed, piece=chosen, plane=cut), True)
    require(result["tick"] == tick and result["piece_count"] == len(pieces), "different native room fragment")
    return geometry(pieces[chosen]), result, select(result, ROOM_KEYS)


def produce(api, nonce, lane):
    for index in range(REPETITIONS * len(CASES)):
        kind = CASES[index % len(CASES)]
        seed = serial(nonce, lane, index)
        shape, cut = authored(kind, seed)
        room = None
        if kind == "room":
            shape, result, room = room_slice(api, seed, cut)
        else:
            result = slice_mesh(api, dict(shape, plane=cut), False)
        emit(dict(kind=kind, serial=seed, plane=cut, original=select(shape, MESH_KEYS), room=room,
                  lower=select(result["lower"], SIDE_KEYS), upper=select(result["upper"], SIDE_KEYS)))


def reject_case(native, case):
    from mesh_fixtures import prism

    vertices, faces = prepare(prism())
    count = len(faces)
    cut = [0., 0., 1., 0.]
    if case == "open":
        count -= 1
    if case == "winding":
        faces[0][0], faces[0][1] = faces[0][1], faces[0][0]
    if case == "disjoint":
        cut[3] = 7.
    if case == "zero_normal":
        cut[2] = 0.
    handle = Handle()
    code = native.kpu_mesh_slice(vertices, len(vertices), faces, count, vector(cut, 4), ct.byref(handle))
    require(not handle and code == NEGATIVE[case], "incorrect native rejection " + case)
    return code


def main():
    sys.path.insert(0, str(LOCAL / "zenith_physics_tests"))
    name, slot, nonce, lib_sha, source_sha = sys.argv[1:]
    compiled = Path(name).resolve(strict=True)
    require(compiled.name == PHYSICS_RELEASE_NAME and compiled.is_file(), "wrong native file")
    with compiled.open("rb") as f:
        actual = file_digest(f, "sha256").hexdigest()
    require(actual == lib_sha, "native identity changed")
    lane = int(slot)
    require(0 <= lane < 3 and len(bytes.fromhex(nonce)) == 32 and len(bytes.fromhex(source_sha)) == 32,
            "invalid capture parameters")
    api = bind(compiled)
    emit(dict(challenge=nonce, lane=lane, pid=os.getpid(), lib_sha256=actual, model=source_sha))
    produce(api, nonce, lane)
    configure(api.library)
    emit({case: reject_case(api.library, case) for case in NEGATIVE})


if __name__ == "__main__":
    main()
