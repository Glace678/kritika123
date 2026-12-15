# 【模块职责】只读校验已提供本地 FE126 网格的真实索引拓扑；未封口输入必须被切割接口拒绝。
# 【上游入口与下游输出】指定原件包、已有解析器目录和自建库，输出摘要和散列，不导出顶点或材质。
# 【线程模型与不变量】逐份读取，精确同位索引仅供对照，不能代替原始拓扑或补造原图。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅用于已核定的本地原件，不把示例形体或修改后的拓扑当原件。
import ctypes as ct
import hashlib
from pathlib import Path
import sys
from zipfile import ZipFile

from slice_oracle import require, topology
from verify import sha, write

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zenith_physics import bind, vector
from zenith_physics_slice import Handle, configure, prepare


def actual(mesh):
    model = dict(positions=mesh["positions"].tolist(), triangles=mesh["indices"].reshape(-1, 3).tolist())
    lookup = {}
    labels = [lookup.setdefault(tuple(point), len(lookup)) for point in model["positions"]]
    mapped = [tuple(labels[i] for i in face) for face in model["triangles"]]
    return model, len(lookup), topology(mapped)


def probe(native, model):
    vertices, faces = prepare(model)
    x = [point[0] for point in model["positions"]]
    plane = vector([1, 0, 0, (min(x) + max(x)) * .5], 4)
    handle = Handle()
    status = native.kpu_mesh_slice(vertices, len(vertices), faces, len(faces), plane, ct.byref(handle))
    if handle:
        native.kpu_mesh_release(handle)
    return status


def inspect(native, name, data, parser):
    mesh = parser.parse_mesh_bytes(data)
    model, unique_count, same_position = actual(mesh)
    raw = topology(model["triangles"])
    status = probe(native, model)
    if raw["wrong_direction"]:
        require(status == -1, "open input was accepted")
    return dict(
        name=Path(name).name, byte_count=len(data), sha256=hashlib.sha256(data).hexdigest(),
        format=mesh["format"], vertices=len(model["positions"]), triangles=len(model["triangles"]),
        raw_edges=raw, same_position_vertices=unique_count, same_position_edges=same_position,
        production_result=status, copied_asset=False,
    )


def main(library, legacy, parser_dir, output):
    sys.path.insert(0, str(parser_dir.resolve()))
    import kritika_parser

    native = bind(library).library
    configure(native)
    with ZipFile(legacy) as pack:
        prefix = "03_real_native_character_rigs/"
        entries = [s for s in pack.namelist() if s.startswith(prefix) and s.endswith(".Mesh")]
        require(len(entries) == 2, "unexpected native input set")
        rows = [inspect(native, name, pack.read(name), kritika_parser) for name in entries]
    hashes = {p.name: sha(p) for p in (legacy, library, Path(__file__), Path(kritika_parser.__file__))}
    write(output, dict(provenance=hashes, direct_maps=rows))
    print([(r["raw_edges"]["open"], r["production_result"]) for r in rows])


if __name__ == "__main__":
    main(*(Path(name) for name in sys.argv[1:]))
