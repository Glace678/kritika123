"""【模块职责】本机骨骼动画、曲率几何和方向 SDF 预览的独立 HTTP 工坊。
【上游入口与下游输出】p9.html 和 zenith.html 仅连接 127.0.0.1，旧骨骼交换和新网格路由并存。
【线程模型与不变量】请求先核本机 Host/Origin；不接收任意文件路径，不发布资产。
【安全修改指南（供人类与轻量 AI 阅读）】新增端点须经过同一回环守卫，运行旧工坊及新浏览器验收。
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import argparse
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT.parent / "tools"))
from p9_skeleton_anim_studio import sample, reconcile, write_glb
import zenith_geometry
from contextlib import ExitStack
import p18_shore_view
import p18_stage_atlas_view
import p18_timebox_view
import p18_prop_view
import p18_accessible_view
import p18_room_link
import p18_motion_view
import p18_acoustic_view
import p18_replay_view
import p18_viseme_view
import p18_sixway_view
import p18_sparring_host
import p18_sparring_routes
import p18_touch_practice
import p18_workshop_tuning
import zenith_dojo
import zenith_life_replay_routes as life_replay_page
import zenith_recipes
import zenith_equipment_preview
import zenith_jewel_preview
import zenith_stream_map
import zenith_author_walk
from zenith_face_material import configure_material
from zenith_motion_view import MotionCache, authority, face_authority
import zenith_shutter
import zenith_cut


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind, status=200, download=None, extra_headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.path.startswith("/zenith/sparring/"):
            # The practice page measures sub-millisecond work. Require same-origin isolation;
            # do not weaken CSP, sandboxing, or the guard that limits access to this local server.
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; connect-src 'self'",
        )
        self.send_header("Cache-Control", "no-store")
        if download is not None:
            self.send_header("Content-Disposition", 'attachment; filename="' + download + '"')
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        addr = "127.0.0.1:" + str(self.server.server_port)
        return (
            self.headers.get("Host") == addr
            and self.headers.get("Origin", "http://" + addr) == "http://" + addr
        )

    def do_GET(self):
        if not self.local():
            return self.send_error(403)
        if p18_shore_view.get(self) or p18_stage_atlas_view.get(self):
            return
        if p18_timebox_view.get(self) or p18_prop_view.get(self) or p18_accessible_view.get(self):
            return
        if p18_room_link.get(self) or p18_motion_view.get(self):
            return
        if p18_acoustic_view.get(self) or p18_replay_view.get(self):
            return
        if p18_viseme_view.get(self) or p18_sixway_view.get(self) or p18_sparring_routes.get(self):
            return
        if p18_workshop_tuning.get(self) or p18_touch_practice.get(self):
            return
        if zenith_author_walk.get(self):
            return
        if zenith_stream_map.get(self) or zenith_cut.get(self):
            return
        if life_replay_page.get(self):
            return
        if zenith_dojo.get(self):
            return
        if zenith_equipment_preview.get(self) or zenith_recipes.get(self):
            return
        if zenith_shutter.get(self) or zenith_geometry.get(self):
            return
        if self.path == "/":
            return self.reply((ROOT / "p9.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/view.js":
            return self.reply((ROOT / "p9_view.js").read_bytes(), "application/javascript")
        if self.path == "/sample":
            return self.reply(json.dumps(reconcile(sample())[0]).encode(), "application/json")
        self.send_error(404)

    def do_POST(self):
        if not self.local():
            return self.send_error(403)
        if p18_shore_view.post(self):
            return
        if p18_timebox_view.post(self) or p18_sparring_routes.post(self):
            return
        if zenith_cut.post(self) or zenith_shutter.post(self) or zenith_geometry.post(self):
            return
        if self.path not in ("/audit", "/export"):
            return self.send_error(404)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        try:
            n = int(self.headers["Content-Length"])
            if n < 2 or n > 4_194_304:
                return self.send_error(413)
            doc = json.loads(self.rfile.read(n))
            if len(doc["bones"]) > 128 or sum(len(p["positions"]) for p in doc["primitives"]) > 40000:
                return self.send_error(413)
            fixed, score = reconcile(doc)
            if self.path == "/audit":
                result = json.dumps({"document": fixed, "report": score}, allow_nan=False).encode()
                return self.reply(result, "application/json")
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "view.glb"
                write_glb(fixed, path)
                return self.reply(path.read_bytes(), "model/gltf-binary")
        except (
            ValueError,
            TypeError,
            ArithmeticError,
            KeyError,
            IndexError,
            RecursionError,
            AttributeError,
        ):
            self.reply(b'{"error":"unsupported or invalid rig"}', "application/json", 422)


class WorkshopServer(HTTPServer):
    def server_close(self):
        try:
            self.close_captures()
        finally:
            motion = getattr(self, "p18_motion", None)
            if motion is not None:
                motion.close()
            timebox = getattr(self, "p18_timebox", None)
            if timebox is not None:
                timebox.close()
            host = getattr(self, "p18_sparring", None)
            if host is not None:
                host.close()

    def close_captures(self):
        try:
            shutter = getattr(self, "shutter", None)
            if shutter is not None:
                shutter.close()
        finally:
            try:
                cutter = getattr(self, "zenith_cut", None)
                if cutter is not None:
                    cutter.close()
            finally:
                super().server_close()


def server(port=0, recovery=None, expressions=None, face_material=None, recipes=None, cut=None, settlement=None,
           stream_map=None, author_walk=None, jewel=None, motion_kib=None, boss_source=None,
           equipment_preview=None):
    if motion_kib is not None and not 1 <= motion_kib <= 65536:
        raise ValueError("Motion budget must be 1–65536 KiB")
    try:
        app = WorkshopServer(("127.0.0.1", port), Handler)
    except BaseException:
        if cut is not None:
            cut.close()
        raise
    if motion_kib is not None:
        app.zenith_motion_cache = MotionCache(motion_kib * 1024)
    app.zenith_cut = cut
    try:
        app.shutter = zenith_shutter.Shutter()
    except BaseException:
        app.server_close()
        raise
    app.zenith_recovery = recovery
    app.zenith_expressions = expressions
    app.zenith_face_material = face_material
    app.zenith_recipes = recipes
    app.zenith_equipment_preview = equipment_preview
    app.zenith_jewel = jewel
    app.zenith_settlement = settlement
    app.zenith_boss_source = boss_source
    app.zenith_stream_map = stream_map
    app.zenith_author_walk = author_walk
    return app


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--rig-reference", type=Path)
    parser.add_argument("--motion-cache-kib", type=int, metavar="1..65536",
                        help="Opt-in retained motion array limit, in KiB; not total process memory")
    parser.add_argument("--motion-mesh")
    parser.add_argument("--motion-bone")
    parser.add_argument("--motion-clip")
    parser.add_argument("--face-capture", type=Path)
    parser.add_argument("--temporal-photo", action="store_true")
    parser.add_argument("--expressions", type=Path)
    parser.add_argument("--expression-bindings", type=Path)
    parser.add_argument("--face-material", type=Path, help="Local opt-in for one authorized offline face chart")
    parser.add_argument("--photo8k", type=Path, help="Offline diagnostic PNG, no HTTP server")
    parser.add_argument("--photo-frame", type=int, default=0)
    parser.add_argument("--photo-tile", type=int, default=512)
    parser.add_argument("--photo-band", type=int, default=96)
    parser.add_argument("--photo-calibration", action="store_true")
    parser.add_argument("--jewel-source", type=Path)
    parser.add_argument("--jewel-static", type=Path)
    parser.add_argument("--recipe-catalog", type=Path)
    parser.add_argument("--recipe-catalog-sha256")
    parser.add_argument("--recipe-role-static", type=Path, help="exact approved read-only recipe static catalogue")
    parser.add_argument("--settlement-source", type=Path)
    parser.add_argument("--settlement-source-sha256")
    parser.add_argument("--boss-source", nargs=3, metavar=("REPORT", "SHA256", "ITEM"))
    zenith_equipment_preview.arguments(parser)
    zenith_stream_map.arguments(parser)
    zenith_author_walk.arguments(parser)
    parser.add_argument("--cut-library", type=Path, help="Local opt-in Linux production cut library")
    parser.add_argument("--cut-library-sha256")
    parser.add_argument("--cut-mesh-sha256", action="append", default=[],
                        help="Approved local static FE126 digest")
    parser.add_argument("--stop-on-stdin-eof", action="store_true",
                        help="For a local test owner: cleanly close this instance when its private input pipe closes")
    p18_accessible_view.options(parser)
    p18_motion_view.options(parser)
    p18_prop_view.options(parser)
    p18_shore_view.options(parser)
    p18_stage_atlas_view.options(parser)
    p18_timebox_view.options(parser)
    p18_acoustic_view.options(parser)
    p18_replay_view.options(parser)
    p18_viseme_view.options(parser)
    p18_sixway_view.options(parser)
    p18_sparring_host.options(parser)
    p18_workshop_tuning.options(parser)
    return parser


def configure_workshop_maps(args):
    stream = zenith_stream_map.configure(*zenith_stream_map.options(args))
    author = zenith_author_walk.configure(args)
    mode = zenith_stream_map.bind_author_walk(
        stream, author, args.stream_map_author_walk, args.stream_map_warp_warm, args.stream_map_surface_step)
    return mode, author


def configured_readonly_views(args):
    return zenith_recipes.configure_workshop(args), zenith_equipment_preview.configure(args)


def uses_workshop_sources(args):
    return (args.settlement_source or args.settlement_source_sha256 or args.boss_source
            or args.equipment_preview or args.equipment_preview_compare or args.equipment_preview_panel)


def main():
    parser = argument_parser()
    args = parser.parse_args()
    try:
        p18_budget = p18_workshop_tuning.configure(args)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    if args.temporal_photo and args.face_capture is None:
        parser.error("--temporal-photo requires --face-capture")
    scope = (args.selection, args.rig_reference, args.motion_mesh, args.motion_bone, args.motion_clip)
    recovery = None
    if args.face_capture is not None:
        if not args.selection or not args.rig_reference or any(scope[2:]):
            parser.error("Use --face-capture with --selection and --rig-reference, without --motion-*")
        recovery = face_authority(args.selection, args.rig_reference, args.face_capture)
    elif any(scope):
        if not all(scope):
            parser.error("Provide a verified selection, rig reference and all three explicit raw source names")
        recovery = authority(*scope)
    if args.photo8k is not None:
        cut_args = args.cut_library or args.cut_library_sha256 or args.cut_mesh_sha256
        source_args = uses_workshop_sources(args)
        workshop_args = args.port or zenith_recipes.arguments_used(args) or cut_args or source_args
        author_walk_args = args.author_walk_layout or args.enable_author_walk_openings
        if (args.temporal_photo or workshop_args or author_walk_args or args.stream_map_author_walk
                or any(zenith_stream_map.options(args))):
            parser.error("Offline stills do not use the HTTP or temporal mode")
        from zenith.optics.tiled_photo import export, subject

        try:
            geometry = subject(recovery, args.photo_frame, args.photo_calibration)
            report = export(args.photo8k, geometry, args.photo_tile, args.photo_band)
        except (ValueError, OSError, ArithmeticError) as error:
            parser.error(str(error))
        print(json.dumps(report, sort_keys=True))
        return
    if args.photo_calibration:
        parser.error("--photo-calibration requires --photo8k")
    from zenith_expressions import configure
    try:
        expressions = configure(args.expressions, args.expression_bindings)
        material = configure_material(args.face_material, expressions)
        jewel = zenith_jewel_preview.configure(args.jewel_source, args.jewel_static)
        recipes, equipment_preview = configured_readonly_views(args)
        settlement = zenith_recipes.configure_settlement(args.settlement_source, args.settlement_source_sha256)
        boss_source = zenith_recipes.configure_boss_source(args.boss_source)
        stream_map, author_walk = configure_workshop_maps(args)
        cut = zenith_cut.configure(args.cut_library, args.cut_library_sha256, args.cut_mesh_sha256)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError) as error:
        parser.error(str(error))
    if args.motion_cache_kib is not None and not 1 <= args.motion_cache_kib <= 65536:
        parser.error("--motion-cache-kib must be 1–65536 KiB")
    app = server(args.port, recovery, expressions, material, recipes, cut, settlement,
                 stream_map=stream_map, author_walk=author_walk, jewel=jewel,
                 motion_kib=args.motion_cache_kib, boss_source=boss_source, equipment_preview=equipment_preview)
    with app, ExitStack() as replay_resources:
        try:
            app.p18_display = p18_accessible_view.Lab(args.p18_display) if args.p18_display else None
            p18_shore_view.attach(app,args.p18_shore)
            p18_stage_atlas_view.attach(app,args.p18_stage_atlas)
            if args.p18_shore:
                replay_resources.callback(app.p18_shore.close)
            p18_motion_view.attach(app, args.p18_motion)
            p18_prop_view.attach(app, args.p18_prop)
            p18_timebox_view.attach(app,args.p18_timebox,args.p18_foot)
            app.p18_acoustics = p18_acoustic_view.Lab(args.p18_acoustics) if args.p18_acoustics else None
            app.p18_replay=p18_replay_view.configure(args.p18_replay)
            if app.p18_replay is not None:
                replay_resources.callback(app.p18_replay[0].close)
            app.p18_voice = p18_viseme_view.configure(args.p18_viseme_preview)
            app.p18_sixway = p18_sixway_view.configure(args.p18_sixway_atlas)
            app.p18_sparring = p18_sparring_host.start(args.p18_dojo)
        except (OSError, ValueError, RuntimeError, KeyError) as error:
            parser.error(str(error))
        app.p18_budget = p18_budget
        app.zenith_temporal_photo = args.temporal_photo
        origin = "http://127.0.0.1:" + str(app.server_port)
        print("Open " + origin + "/", flush=True)
        if stream_map is not None:
            print("Cached map: " + origin + zenith_stream_map.PAGE, flush=True)
        if author_walk is not None:
            print("Author walk: " + origin + zenith_author_walk.PAGE, flush=True)
        if args.stop_on_stdin_eof:
            from threading import Thread

            def stop_when_parent_exits():
                while sys.stdin.buffer.read(1):
                    continue
                app.shutdown()

            Thread(target=stop_when_parent_exits, daemon=True, name="test-owner-lifetime").start()
        app.serve_forever()


if __name__ == "__main__":
    main()
