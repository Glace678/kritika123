"""【模块职责】对 camera_gallery_witness 实施数值变异测试，并提供 shore_witness 硬断言门禁。
【上游入口与下游输出】消费 camera_gallery_witness 模块与 shore_witness 证明字典，输出严格断言结果。
【线程模型与不变量】纯内存串行单测，不修改原版镜头 0.28m/安全框/15us 与胶囊 touch_is_one 语义。
【安全修改指南】运行 python3 -m unittest tools/p18_tests/test_l184_camera_shore_assertions.py 验证全绿。
"""

import copy
import math
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

import numpy as np

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import camera_gallery_witness as cgw


def _is_real_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_strict_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def verify_shore_proof(proof_dict):
    """Hard-assertion gate for shore_witness proof payloads."""
    assert isinstance(proof_dict, dict), f"proof_dict must be dict, got {type(proof_dict).__name__}"
    paired = proof_dict["paired"] if "paired" in proof_dict else proof_dict.get("independent")
    browser = proof_dict.get("browser")
    assert isinstance(paired, dict), "shore proof missing 'paired'/'independent' dict"
    assert isinstance(browser, dict), "shore proof missing 'browser' dict"
    assert "failure" not in paired, f"shore paired step failed: {paired['failure']}"
    assert "failure" not in browser, f"shore browser step failed: {browser['failure']}"

    min_clearance = paired.get("min_normalized_clearance")
    assert _is_real_number(min_clearance) and math.isfinite(min_clearance), (
        f"min_normalized_clearance must be finite number, got {min_clearance!r}"
    )
    assert min_clearance >= 1.0, (
        f"paired.min_normalized_clearance {min_clearance} < 1.0 (touch_is_one violated)"
    )

    same_frames = paired.get("same_complete_frames")
    assert _is_strict_int(same_frames) and same_frames == 58, (
        f"paired.same_complete_frames must be 58, got {same_frames!r}"
    )

    broken = browser.get("broken")
    assert _is_strict_int(broken) and broken == 0, f"browser.broken must be 0, got {broken!r}"

    errors = browser.get("errors")
    assert isinstance(errors, list) and errors == [], f"browser.errors must be [], got {errors!r}"

    reset_to_dry = browser.get("reset_to_dry")
    assert reset_to_dry is True, f"browser.reset_to_dry must be True, got {reset_to_dry!r}"

    changed_pixels = browser.get("changed_pixels")
    assert _is_strict_int(changed_pixels) and changed_pixels > 0, (
        f"browser.changed_pixels must be > 0, got {changed_pixels!r}"
    )
    return True


def _unit_forward(yaw, pitch):
    flat = math.cos(pitch)
    return [math.sin(yaw) * flat, math.sin(pitch), math.cos(yaw) * flat]


def _make_frame(index, yaw=0.0, pitch=-0.14, eye=None):
    forward = _unit_forward(yaw, pitch)
    pivot = [0.0, 1.35, 0.0]
    eye = [pivot[k] - 4.0 * forward[k] for k in range(3)] if eye is None else list(eye)
    world_p = [-0.35, 1.25, 0.0]
    world_s = [0.45, 1.50, 0.05]
    fov = 1.34
    base = {"eye": eye, "forward": forward, "fov": fov}
    proj_p = cgw.project(base, world_p)
    proj_s = cgw.project(base, world_s)
    return {
        "i": index,
        "status": 1,
        "eye": eye,
        "pivot": pivot,
        "forward": forward,
        "p": proj_p,
        "s": proj_s,
        "world_p": world_p,
        "world_s": world_s,
        "fov": fov,
        "arm": 4.0,
        "wanted": 4.0,
        "flags": 8,
        "casts": 16,
        "tests": 64,
        "whiskers": [4.0] * 16,
        "hud": {
            "code": 1,
            "ns": 4200,
            "quads": 6,
            "labels": [
                [120.0, 120.0, 1.0],
                [260.0, 180.0, 1.0],
            ],
        },
    }


def _make_valid_room(frame_count=3):
    boxes = [
        [-8.0, 8.0, -0.4, -0.1, -8.0, 8.0],
        [-8.0, 8.0, -0.1, 4.2, 7.3, 7.5],
    ]
    frames = [_make_frame(i, yaw=0.08 * i) for i in range(frame_count)]
    return {"id": 0, "boxes": boxes, "frames": frames}


def _make_valid_shore_proof(paired_key="paired"):
    return {
        paired_key: {
            "same_complete_frames": 58,
            "min_normalized_clearance": 1.12,
            "touch_is_one": True,
        },
        "browser": {
            "broken": 0,
            "errors": [],
            "reset_to_dry": True,
            "changed_pixels": 4096,
        },
    }


class _FakeLocator:
    def select_option(self, value):
        return None

    def fill(self, value):
        return None

    def check(self):
        return None


class _FakePage:
    def __init__(self, page_errors, request_urls):
        self._page_errors = page_errors
        self._request_urls = request_urls
        self._handlers = {}

    def on(self, event, callback):
        self._handlers[event] = callback

    def goto(self, url):
        for err in self._page_errors:
            self._handlers["pageerror"](err)
        for req_url in self._request_urls:
            self._handlers["request"](types.SimpleNamespace(url=req_url))

    def locator(self, selector):
        return _FakeLocator()

    def screenshot(self, path):
        return None


class _FakeBrowser:
    version = "fake-chromium-1.0"

    def __init__(self, page):
        self._page = page

    def new_page(self, viewport):
        return self._page

    def close(self):
        return None


def _run_mocked_browser(frames, page_errors=(), request_urls=()):
    page = _FakePage(page_errors, request_urls)
    fake_pw = types.SimpleNamespace(
        chromium=types.SimpleNamespace(launch=lambda **kwargs: _FakeBrowser(page))
    )

    class _FakeContext:
        def __enter__(self):
            return fake_pw

        def __exit__(self, exc_type, exc, tb):
            return False

    fake_expect = lambda locator: types.SimpleNamespace(to_have_attribute=lambda k, v: None)
    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: _FakeContext()
    fake_sync_api.expect = fake_expect
    fake_playwright = types.ModuleType("playwright")
    fake_playwright.sync_api = fake_sync_api

    args = types.SimpleNamespace(chromium=Path("/usr/bin/chromium"), out=Path("/tmp"))
    with patch.dict(sys.modules, {"playwright": fake_playwright, "playwright.sync_api": fake_sync_api}):
        with patch.object(cgw, "view", side_effect=list(frames)):
            return cgw.browser(args)


class CameraGalleryWitnessAssertionTests(unittest.TestCase):
    def test_valid_room_passes_all_hard_assertions(self):
        result = cgw.room(_make_valid_room())
        self.assertEqual(result["accepted"], 3)
        self.assertEqual(result["refused"], 0)
        self.assertLessEqual(result["projection_max_error"], 1e-5)
        self.assertEqual(result["lens_line_below_tolerance"], 0)
        self.assertEqual(result["lens_travel_below_tolerance"], 0)
        self.assertEqual(result["hud_nontrivial_overlaps"], 0)
        self.assertEqual(result["hud_out_of_bounds"], 0)
        self.assertEqual(result["hud_over_15us"], 0)
        self.assertEqual(result["safe_pair_frames"], 3)

    def test_5_degree_yaw_offset_fails_projection_assertion(self):
        room_data = _make_valid_room()
        drifted = _unit_forward(math.radians(5.0), -0.14)
        room_data["frames"][0]["forward"] = drifted
        with self.assertRaisesRegex(AssertionError, "projection_max_error"):
            cgw.room(room_data)

    def test_wall_clearance_below_0_28m_on_line_fails(self):
        room_data = _make_valid_room()
        eye = room_data["frames"][1]["eye"]
        room_data["boxes"].append([
            eye[0] - 0.1, eye[0] + 0.1,
            eye[1] - 0.1, eye[1] + 0.1,
            eye[2] + 0.15, eye[2] + 0.35,
        ])
        with self.assertRaisesRegex(AssertionError, "lens_line_below_tolerance"):
            cgw.room(room_data)

    def test_wall_clearance_below_0_28m_on_travel_segment_fails(self):
        room_data = {
            "id": 0,
            "boxes": [
                [-8.0, 8.0, -0.4, -0.1, -8.0, 8.0],
                [-8.0, 8.0, -0.1, 4.2, 7.3, 7.5],
            ],
            "frames": [_make_frame(0, yaw=-0.4), _make_frame(1, yaw=0.4)],
        }
        e0 = room_data["frames"][0]["eye"]
        e1 = room_data["frames"][1]["eye"]
        mid = [(e0[k] + e1[k]) * 0.5 for k in range(3)]
        room_data["boxes"].append([
            mid[0] - 0.05, mid[0] + 0.05,
            mid[1] - 0.05, mid[1] + 0.05,
            mid[2] - 0.05, mid[2] + 0.05,
        ])
        with self.assertRaisesRegex(AssertionError, "lens_travel_below_tolerance"):
            cgw.room(room_data)

    def test_hud_overlap_fails(self):
        room_data = _make_valid_room()
        room_data["frames"][0]["hud"]["labels"] = [
            [200.0, 200.0, 1.0],
            [205.0, 202.0, 1.0],
        ]
        with self.assertRaisesRegex(AssertionError, "hud_nontrivial_overlaps"):
            cgw.room(room_data)

    def test_hud_out_of_bounds_fails(self):
        room_data = _make_valid_room()
        room_data["frames"][0]["hud"]["labels"][0] = [5.0, 120.0, 1.0]
        with self.assertRaisesRegex(AssertionError, "hud_out_of_bounds"):
            cgw.room(room_data)

    def test_hud_over_15us_fails(self):
        room_data = _make_valid_room()
        room_data["frames"][0]["hud"]["ns"] = 15000
        with self.assertRaisesRegex(AssertionError, "hud_over_15us"):
            cgw.room(room_data)

    def test_safe_box_violation_fails(self):
        room_data = _make_valid_room()
        frame = room_data["frames"][0]
        frame["world_p"] = [-3.0, 1.25, 0.0]
        frame["p"] = cgw.project(frame, frame["world_p"])
        with self.assertRaisesRegex(AssertionError, "safe_pair_frames"):
            cgw.room(room_data)

    def test_refused_frame_in_room_fails(self):
        room_data = _make_valid_room()
        room_data["frames"].append({"i": 3, "status": -1})
        with self.assertRaisesRegex(AssertionError, "refused frames"):
            cgw.room(room_data)

    def test_zero_accepted_frames_fails_explicitly(self):
        room_data = _make_valid_room()
        room_data["frames"] = [{"i": 0, "status": -1}, {"i": 1, "status": -1}]
        with self.assertRaisesRegex(AssertionError, "accepted=0"):
            cgw.room(room_data)

    def test_single_accepted_frame_fails_explicitly(self):
        room_data = _make_valid_room(frame_count=1)
        with self.assertRaisesRegex(AssertionError, "at least 2 accepted frames"):
            cgw.room(room_data)

    def test_empty_hud_frames_fail_explicitly(self):
        room_data = _make_valid_room()
        for frame in room_data["frames"]:
            frame["hud"] = {"code": -2, "ns": 0, "quads": 0, "labels": []}
        with self.assertRaisesRegex(AssertionError, "no succeeded HUD frames"):
            cgw.room(room_data)

    def test_empty_hud_labels_on_code_1_fail_explicitly(self):
        room_data = _make_valid_room()
        room_data["frames"][0]["hud"]["labels"] = []
        with self.assertRaisesRegex(AssertionError, "empty labels"):
            cgw.room(room_data)

    def test_vertical_look_and_non_unit_or_non_finite_forward_rejected(self):
        frame = _make_frame(0)
        for bad_forward in ([0.0, 1.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 2.0], [float("nan"), 0.0, 1.0]):
            mutated = copy.deepcopy(frame)
            mutated["forward"] = bad_forward
            with self.assertRaises(AssertionError):
                cgw.project(mutated, mutated["world_p"])

        room_data = _make_valid_room()
        room_data["frames"][0]["forward"] = [0.0, 1.0, 0.0]
        with self.assertRaisesRegex(AssertionError, "degenerate vertical forward"):
            cgw.room(room_data)

    def test_browser_assertions_pass_and_reject_regressions(self):
        img_a = np.zeros((8, 8, 3), dtype=np.uint8)
        img_b = np.full((8, 8, 3), 40, dtype=np.uint8)
        img_c = np.full((8, 8, 3), 80, dtype=np.uint8)

        ok = _run_mocked_browser([img_a, img_b, img_c])
        self.assertEqual(ok["page_errors"], [])
        self.assertEqual(ok["external_requests"], 0)
        self.assertGreater(ok["scene_and_pose_changed_pixels"], 0)
        self.assertGreater(ok["caption_switch_changed_pixels"], 0)

        with self.assertRaisesRegex(AssertionError, "page errors"):
            _run_mocked_browser([img_a, img_b, img_c], page_errors=["ReferenceError: x"])
        with self.assertRaisesRegex(AssertionError, "external requests"):
            _run_mocked_browser([img_a, img_b, img_c], request_urls=["https://example.com/a.js"])
        with self.assertRaisesRegex(AssertionError, "scene_and_pose_changed_pixels"):
            _run_mocked_browser([img_a, img_a, img_c])
        with self.assertRaisesRegex(AssertionError, "caption_switch_changed_pixels"):
            _run_mocked_browser([img_a, img_b, img_b])


class ShoreProofVerificationTests(unittest.TestCase):
    def test_valid_shore_proof_passes_for_paired_and_independent_keys(self):
        self.assertTrue(verify_shore_proof(_make_valid_shore_proof("paired")))
        self.assertTrue(verify_shore_proof(_make_valid_shore_proof("independent")))

    def test_clearance_below_one_fails(self):
        proof = _make_valid_shore_proof()
        proof["paired"]["min_normalized_clearance"] = 0.9999
        with self.assertRaisesRegex(AssertionError, "min_normalized_clearance"):
            verify_shore_proof(proof)

    def test_wrong_same_complete_frames_fails(self):
        proof = _make_valid_shore_proof()
        proof["paired"]["same_complete_frames"] = 57
        with self.assertRaisesRegex(AssertionError, "same_complete_frames"):
            verify_shore_proof(proof)

    def test_browser_broken_nonzero_fails(self):
        proof = _make_valid_shore_proof()
        proof["browser"]["broken"] = 1
        with self.assertRaisesRegex(AssertionError, "browser.broken"):
            verify_shore_proof(proof)

    def test_browser_errors_nonempty_fails(self):
        proof = _make_valid_shore_proof()
        proof["browser"]["errors"] = ["TypeError: canvas context lost"]
        with self.assertRaisesRegex(AssertionError, "browser.errors"):
            verify_shore_proof(proof)

    def test_browser_reset_to_dry_not_true_fails(self):
        for bad_val in (False, 1, "true", None):
            proof = _make_valid_shore_proof()
            proof["browser"]["reset_to_dry"] = bad_val
            with self.assertRaisesRegex(AssertionError, "reset_to_dry"):
                verify_shore_proof(proof)

    def test_browser_changed_pixels_nonpositive_fails(self):
        for bad_val in (0, -5, True):
            proof = _make_valid_shore_proof()
            proof["browser"]["changed_pixels"] = bad_val
            with self.assertRaisesRegex(AssertionError, "changed_pixels"):
                verify_shore_proof(proof)


if __name__ == "__main__":
    unittest.main()
