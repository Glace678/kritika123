"""【模块职责】验证 L183 共享路径守卫、六向光图符号链接/穿越拦截与滨水 GET NaN 容错。
【上下游】直接测试 p18_room_link、p18_shore_view 与 p18_sixway_view，无需外部依赖或游戏进程。
【不变量】所有测试在临时目录隔离运行，不修改仓库资产，不依赖真实 GPU 或网络。
【修改指南】调整静态资源白名单、光图路径校验或帧 JSON 出口后运行 python3 -m unittest model_viewer_upgrade/test_l183_shared_loader_guards.py。
"""

import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

VIEWER_DIR = Path(__file__).resolve().parent
if str(VIEWER_DIR) not in sys.path:
    sys.path.insert(0, str(VIEWER_DIR))

import p18_room_link
import p18_shore_view
import p18_sixway_view


class _DummyHandler:
    def __init__(self, path, server=None):
        self.path = path
        self.server = server if server is not None else SimpleNamespace()
        self.replies = []
        self.errors = []

    def reply(self, data, mime, status=200):
        self.replies.append((status, mime, data))

    def send_error(self, code, message=None):
        self.errors.append((code, message))


def _make_valid_atlas(width=2, height=2):
    payload = bytes(range(width * height * 9))
    data = b"P18SWAY1" + struct.pack("<HH", width, height) + payload
    return data, hashlib.sha256(data).hexdigest()


class TestSharedHttpAssetWhitelistGuards(unittest.TestCase):
    TRAVERSAL_SUFFIXES = (
        "../p9_workshop.py",
        "..%2fp9_workshop.py",
        "../../etc/passwd",
        "/etc/passwd",
        "index.html/../../p9_workshop.py",
        "..\\..\\p9_workshop.py",
    )

    def test_18_http_static_asset_whitelist_rejections(self):
        modules = (
            ("p18_room_link", p18_room_link),
            ("p18_shore_view", p18_shore_view),
            ("p18_sixway_view", p18_sixway_view),
        )
        checked = 0
        for name, mod in modules:
            for suffix in self.TRAVERSAL_SUFFIXES:
                with self.subTest(module=name, suffix=suffix):
                    handler = _DummyHandler(mod.BASE + suffix)
                    handled = mod.get(handler)
                    self.assertTrue(handled)
                    self.assertEqual(handler.replies, [])
                    self.assertEqual(len(handler.errors), 1)
                    self.assertEqual(handler.errors[0][0], 404)
                    checked += 1
        self.assertEqual(checked, 18)

    def test_http_static_asset_whitelist_allows_declared_assets(self):
        for mod in (p18_room_link, p18_shore_view, p18_sixway_view):
            for key, (_, expected_mime) in mod.ASSETS.items():
                with self.subTest(module=mod.__name__, key=key):
                    handler = _DummyHandler(mod.BASE + key)
                    self.assertTrue(mod.get(handler))
                    self.assertEqual(handler.errors, [])
                    self.assertEqual(len(handler.replies), 1)
                    status, mime, body = handler.replies[0]
                    self.assertEqual(status, 200)
                    self.assertEqual(mime, expected_mime)
                    self.assertGreater(len(body), 0)


class TestSixwayConfigurePathGuards(unittest.TestCase):
    def setUp(self):
        self.atlas_bytes, self.atlas_digest = _make_valid_atlas()

    def test_rejects_parent_directory_symlink(self):
        with tempfile.TemporaryDirectory() as outer, tempfile.TemporaryDirectory() as work:
            real_dir = Path(outer) / "real_atlas_dir"
            real_dir.mkdir()
            real_file = real_dir / "smoke.sway"
            real_file.write_bytes(self.atlas_bytes)

            link_dir = Path(work) / "linked_parent"
            link_dir.symlink_to(real_dir, target_is_directory=True)
            linked_file = link_dir / "smoke.sway"

            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(linked_file), self.atlas_digest))
            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(linked_file), self.atlas_digest), allowed_root=work)

    def test_rejects_grandparent_directory_symlink(self):
        with tempfile.TemporaryDirectory() as outer, tempfile.TemporaryDirectory() as work:
            real_nested = Path(outer) / "real_base" / "nested"
            real_nested.mkdir(parents=True)
            (real_nested / "smoke.sway").write_bytes(self.atlas_bytes)

            link_base = Path(work) / "linked_grandparent"
            link_base.symlink_to(Path(outer) / "real_base", target_is_directory=True)
            target = link_base / "nested" / "smoke.sway"

            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(target), self.atlas_digest))
            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(target), self.atlas_digest), allowed_root=work)

    def test_rejects_terminal_symlink(self):
        with tempfile.TemporaryDirectory() as work:
            real_file = Path(work) / "smoke.sway"
            real_file.write_bytes(self.atlas_bytes)
            link_file = Path(work) / "smoke_link.sway"
            link_file.symlink_to(real_file)

            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(link_file), self.atlas_digest))

    def test_rejects_dotdot_traversal_segments(self):
        with tempfile.TemporaryDirectory() as work:
            sub = Path(work) / "subdir"
            sub.mkdir()
            atlas = Path(work) / "smoke.sway"
            atlas.write_bytes(self.atlas_bytes)
            traversal = str(sub / ".." / "smoke.sway")

            with self.assertRaises(ValueError):
                p18_sixway_view.configure((traversal, self.atlas_digest))
            with self.assertRaises(ValueError):
                p18_sixway_view.configure((traversal, self.atlas_digest), allowed_root=work)
            with self.assertRaises(ValueError):
                p18_sixway_view.configure(("../smoke.sway", self.atlas_digest), allowed_root=sub)

    def test_rejects_path_outside_allowed_root(self):
        with tempfile.TemporaryDirectory() as allowed, tempfile.TemporaryDirectory() as outside:
            outside_file = Path(outside) / "smoke.sway"
            outside_file.write_bytes(self.atlas_bytes)

            with self.assertRaises(ValueError):
                p18_sixway_view.configure((str(outside_file), self.atlas_digest), allowed_root=allowed)

    def test_rejects_missing_path_without_leaking_system_path(self):
        with tempfile.TemporaryDirectory() as work:
            missing = Path(work) / "secret_dir_name" / "missing.sway"
            with self.assertRaises(ValueError) as ctx:
                p18_sixway_view.configure((str(missing), self.atlas_digest), allowed_root=work)
            self.assertNotIn("secret_dir_name", str(ctx.exception))
            self.assertNotIn(work, str(ctx.exception))

    def test_accepts_valid_subdirectory_atlas(self):
        with tempfile.TemporaryDirectory() as work:
            sub = Path(work) / "baked" / "volumetric"
            sub.mkdir(parents=True)
            atlas = sub / "smoke.sway"
            atlas.write_bytes(self.atlas_bytes)

            loaded_default = p18_sixway_view.configure((str(atlas), self.atlas_digest))
            self.assertEqual(loaded_default, self.atlas_bytes)

            loaded_abs_root = p18_sixway_view.configure((str(atlas), self.atlas_digest), allowed_root=work)
            self.assertEqual(loaded_abs_root, self.atlas_bytes)

            loaded_rel_root = p18_sixway_view.configure(
                ("baked/volumetric/smoke.sway", self.atlas_digest), allowed_root=work
            )
            self.assertEqual(loaded_rel_root, self.atlas_bytes)

    def test_allows_legitimate_file_under_symlinked_allowed_root(self):
        with tempfile.TemporaryDirectory() as outer:
            real_root = Path(outer) / "private_var_root"
            sub = real_root / "baked"
            sub.mkdir(parents=True)
            (sub / "smoke.sway").write_bytes(self.atlas_bytes)

            symlinked_root = Path(outer) / "var_root_link"
            symlinked_root.symlink_to(real_root, target_is_directory=True)
            via_symlinked_root = symlinked_root / "baked" / "smoke.sway"

            loaded = p18_sixway_view.configure(
                (str(via_symlinked_root), self.atlas_digest), allowed_root=symlinked_root
            )
            self.assertEqual(loaded, self.atlas_bytes)


class TestShoreGetFrameNanGuards(unittest.TestCase):
    def test_get_frame_returns_422_on_nan_and_infinity(self):
        bad_payloads = (
            ("nan", {"height": float("nan")}),
            ("pos_inf", {"height": float("inf")}),
            ("neg_inf", {"height": float("-inf")}),
        )
        for label, payload in bad_payloads:
            with self.subTest(case=label):
                shore = SimpleNamespace(view=lambda _flag, data=payload: data)
                handler = _DummyHandler(p18_shore_view.BASE + "frame", server=SimpleNamespace(p18_shore=shore))
                handled = p18_shore_view.get(handler)
                self.assertTrue(handled)
                self.assertEqual(handler.errors, [])
                self.assertEqual(len(handler.replies), 1)
                status, mime, body = handler.replies[0]
                self.assertEqual(status, 422)
                self.assertEqual(mime, "application/json")
                parsed = json.loads(body.decode("utf-8"))
                self.assertIn("error", parsed)
                self.assertIsInstance(parsed["error"], str)
                self.assertTrue(parsed["error"])

    def test_get_frame_returns_422_on_oserror(self):
        def broken_view(_flag):
            raise OSError("shore frame buffer unavailable")

        shore = SimpleNamespace(view=broken_view)
        handler = _DummyHandler(p18_shore_view.BASE + "frame", server=SimpleNamespace(p18_shore=shore))
        self.assertTrue(p18_shore_view.get(handler))
        self.assertEqual(len(handler.replies), 1)
        status, mime, body = handler.replies[0]
        self.assertEqual(status, 422)
        self.assertEqual(mime, "application/json")
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "shore frame buffer unavailable"})

    def test_get_frame_returns_200_on_valid_finite_frame(self):
        shore = SimpleNamespace(view=lambda _flag: {"height": 1.25, "frame": 7})
        handler = _DummyHandler(p18_shore_view.BASE + "frame", server=SimpleNamespace(p18_shore=shore))
        self.assertTrue(p18_shore_view.get(handler))
        self.assertEqual(len(handler.replies), 1)
        status, mime, body = handler.replies[0]
        self.assertEqual(status, 200)
        self.assertEqual(mime, "application/json")
        self.assertEqual(json.loads(body.decode("utf-8")), {"height": 1.25, "frame": 7})


if __name__ == "__main__":
    unittest.main()
