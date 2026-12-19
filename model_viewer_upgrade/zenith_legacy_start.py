"""【模块职责】用原 KritikaModelViewer 真正的本机入口提供获准的穹极摄影棚。
【上游入口与下游输出】读取显式选定的旧目录、松散网格与许可；沿原 ModelRepository 服务本机 UI。
【线程模型与不变量】HTTP 串行、只绑定回环；不扫描归档，不改写旧程序、资源、缓存或存档。
【安全修改指南】核对旧目录版本与松散快照；不得放宽范围或改用客户端回传的模型摘要。
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys
from types import ModuleType

import numpy as np

from kritika_skin_addon import install
import p9_workshop
from zenith_expressions import configure
from zenith_face_material import configure_material
from zenith_legacy_adapter import SOURCE_LIMIT, bridge, configure_consent, loose_path, need

ROOT = Path(__file__).resolve().parent
LEGACY = {
    "kritika_parser.py": "a6a70efdc3661299bf17d5a22dfc2fb46dcfdf09b2aea6291239add491f692a1",
    "server.py": "51d26bf87f5afa1467baa0fa3554ff8d1b962d42c36fdf10722691074cf7c716",
    "static/index.html": "246003f8166eb4cd3c444bf4de483c2da07e56ab267f107927f5de3ed3a71594",
}
STUDIO_SOURCE = "resource"
MODEL_LIMIT = 16 * 1024 * 1024
MODEL_COUNT_LIMIT = 512
MESH_ARRAYS = ("positions", "normals", "uvs", "indices")


def bounded_read(path, limit):
    need(path.is_file() and not path.is_symlink(), "Select a regular local file")
    with path.open("rb") as source:
        data = source.read(limit + 1)
    need(0 < len(data) <= limit, "Selected file is empty or excessive")
    return data


def pinned(root, name):
    apparent = root / name
    path = apparent.resolve(strict=True)
    need(path == apparent and path.is_relative_to(root), "Do not follow relocated viewer files")
    data = bounded_read(path, 1 << 20)
    need(sha256(data).hexdigest() == LEGACY[name], "This local viewer revision was not reviewed")
    return path, data


def owner_module(name, path, data):
    need(name not in sys.modules, "Use a separate viewer process")
    child = ModuleType(name)
    child.__file__ = str(path)
    sys.modules[name] = child
    try:
        exec(compile(data, path.as_posix(), "exec"), child.__dict__)
    except Exception:
        del sys.modules[name]
        raise
    return child


def array_compatibility(parser):
    install(parser)
    parse = parser.parse_mesh_bytes
    export = parser.export_glb

    def original_preview(data):
        result = parse(data)
        if result.get("_p6_native_layout"):
            for field in MESH_ARRAYS:
                result[field] = np.asarray(result[field])
        return result

    def original_glb(mesh, texture=None):
        if not mesh.get("_p6_native_layout"):
            return export(mesh, texture)
        adapted = dict(mesh)
        for field in MESH_ARRAYS:
            adapted[field] = np.asarray(adapted[field]).tolist()
        return export(adapted, texture)

    parser.parse_mesh_bytes = original_preview
    parser.export_glb = original_glb


def legacy_modules(root):
    filepath, raw = pinned(root, "kritika_parser.py")
    hostpath, host_raw = pinned(root, "server.py")
    _, html = pinned(root, "static/index.html")
    parser = owner_module("kritika_parser", filepath, raw)
    array_compatibility(parser)
    host = owner_module("zenith_existing_viewer", hostpath, host_raw)
    return host, parser, html


def resource_model(root, model):
    relative = loose_path(model)
    name = Path(relative)
    need(name.parts[0] == "Resource" and name.suffix.lower() == ".mesh", "Choose a loose Resource Mesh")
    apparent = root / name
    regular = apparent.resolve(strict=True)
    need(regular == apparent and regular.is_relative_to(root / "Resource"), "Mesh is outside selected Resource")
    need(regular.is_file() and 0 < regular.stat().st_size <= MODEL_LIMIT, "This loose model size is unsupported")
    return relative, regular


def indexed_model(host, root, name):
    relative, actual = resource_model(root, name)
    category, group = host.classify_path(relative)
    return {"source": STUDIO_SOURCE, "source_rel_root": "Resource", "kind": "file",
            "filename": actual.name, "name": actual.stem, "path": relative, "display_path": relative,
            "category": category, "group": group, "size": actual.stat().st_size,
            "search_key": f"{actual.name} {group} {relative}".lower()}


def selected_repository(host, root, files):
    need(0 < len(files) == len(set(files)) <= MODEL_COUNT_LIMIT, "Choose a bounded list of distinct loose meshes")

    class ExplicitViewerRepo(host.ModelRepository):
        def start_scan_async(self):
            # This scoped process cannot rescan the wider disk or write the stock cache.
            return False

    repo = ExplicitViewerRepo(str(root))
    models = [indexed_model(host, root, file) for file in files]
    repo._set_models(models, 0.0)
    repo.scan_progress = "只列本次明示的松散网格；没有扫描归档。"
    return repo


def approved_reader(root, consent, parser):
    def load(expected_entry):
        relative, path = resource_model(root, expected_entry["path"])
        need(relative == consent.repository_file and expected_entry["source"] == STUDIO_SOURCE,
             "Only the previously selected loose snapshot may be loaded")
        data = bounded_read(path, SOURCE_LIMIT)
        need(sha256(data).hexdigest() == consent.mesh_sha256, "Selected loose model is another revision")
        return parser.parse_mesh_bytes(data)

    return load


def arguments():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--viewer-dir", type=Path, required=True)
    parser.add_argument("--resource-workspace", type=Path, required=True)
    parser.add_argument(
        "--approved-mesh", required=True, help="Exact Resource/<path>.mesh, relative to the workspace"
    )
    parser.add_argument(
        "--view-mesh", action="append", default=[], help="Additional loose mesh for ordinary viewing"
    )
    parser.add_argument("--motion", type=Path, required=True)
    parser.add_argument("--expressions", type=Path, required=True)
    parser.add_argument("--bindings", type=Path, required=True)
    parser.add_argument("--face-material", type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    return parser, parser.parse_args()


def setup(args):
    viewer = args.viewer_dir.resolve(strict=True)
    root = args.resource_workspace.resolve(strict=True)
    host, old_parser, old_html = legacy_modules(viewer)
    expressions = configure(args.expressions, args.bindings)
    material = configure_material(args.face_material, expressions)
    payload = bounded_read(args.motion, SOURCE_LIMIT)
    consent = configure_consent(payload, material, STUDIO_SOURCE, args.approved_mesh, expressions)
    chosen = list(dict.fromkeys([*args.view_mesh, args.approved_mesh]))
    repo = selected_repository(host, root, chosen)
    scripts = {"select.js": bounded_read(ROOT / "zenith_legacy_select.js", 16384),
               "import.js": bounded_read(ROOT / "zenith_legacy_import.js", 16384)}
    verified_reader = approved_reader(root, consent, old_parser)
    handler = bridge(host.make_handler(repo), p9_workshop.Handler, repo, consent,
                     old_home=old_html, studio_home=bounded_read(ROOT / "zenith.html", 65536), scripts=scripts,
                     verified_loose_loader=verified_reader)
    return expressions, material, handler


def main():
    parser, args = arguments()
    try:
        expressions, material, handler = setup(args)
        need(0 <= args.port <= 65535, "Invalid local HTTP port")
    except (KeyError, TypeError, ArithmeticError, OSError, ValueError) as error:
        parser.error(str(error))
    with p9_workshop.server(args.port, expressions=expressions, face_material=material) as server:
        server.RequestHandlerClass = handler
        print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
