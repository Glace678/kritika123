"""【模块职责】对 P18 三大见证脚本的数值门禁执行正向与确定性变异注入回归验证。
【上游入口与下游输出】直接导入三份见证脚本及只读原版域模块，输出 unittest 通过/拦截结果。
【线程模型与不变量】纯离线临时目录与进程内夹具；不修改任何原版公式或业务实现文件。
【安全修改指南】新增门禁阈值时同步补正反例变异测试，确保 100% 检出率。"""

import importlib.util
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from PIL import Image, ImageChops, ImageStat

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"
P18_TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(REPO_ROOT), str(TOOLS_DIR), str(P18_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _install_optional_shims():
    """Install minimal stdlib shims ONLY when optional third-party libs are absent."""
    if importlib.util.find_spec("zstandard") is None and "zstandard" not in sys.modules:
        sys.modules["zstandard"] = types.ModuleType("zstandard")
    if importlib.util.find_spec("scipy") is None and "p9_workshop" not in sys.modules:
        sys.modules["p9_workshop"] = types.ModuleType("p9_workshop")

    if importlib.util.find_spec("lxml") is None and "lxml" not in sys.modules:
        lxml_mod = types.ModuleType("lxml")
        etree_mod = types.ModuleType("lxml.etree")

        class _Node:
            def __init__(self, elem):
                self._e = elem

            def findall(self, path):
                return [_Node(c) for c in self._e.findall(path)]

            def xpath(self, expr):
                if expr == "/allm/Stage/item":
                    return [_Node(c) for c in self._e.findall("./Stage/item")]
                if expr == "SectorLimitPoints/item/@value":
                    return [
                        c.attrib["value"]
                        for c in self._e.findall("./SectorLimitPoints/item")
                        if "value" in c.attrib
                    ]
                raise NotImplementedError(expr)

        class _XMLParser:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        etree_mod.XMLParser = _XMLParser
        etree_mod.parse = lambda path, parser=None: _Node(ET.parse(path).getroot())
        lxml_mod.etree = etree_mod
        sys.modules["lxml"] = lxml_mod
        sys.modules["lxml.etree"] = etree_mod

    if importlib.util.find_spec("numpy") is None and "numpy" not in sys.modules:
        np_mod = types.ModuleType("numpy")

        class _Array3D:
            def __init__(self, data):
                self._data = data
                self.shape = (len(data), len(data[0]), len(data[0][0]))

            def astype(self, _dtype):
                return self

            def __sub__(self, other):
                return _Array3D([
                    [
                        [a - b for a, b in zip(p1, p2, strict=True)]
                        for p1, p2 in zip(r1, r2, strict=True)
                    ]
                    for r1, r2 in zip(self._data, other._data, strict=True)
                ])

            def __gt__(self, thresh):
                return _Array3D([
                    [[v > thresh for v in px] for px in row] for row in self._data
                ])

        class _Mask2D:
            def __init__(self, count):
                self._count = count

            def sum(self):
                return self._count

        np_mod.ndarray = _Array3D
        np_mod.array = lambda data: _Array3D(data)
        np_mod.abs = lambda arr: _Array3D([
            [[abs(v) for v in px] for px in row] for row in arr._data
        ])
        np_mod.any = lambda arr, axis=2: _Mask2D(
            sum(1 for row in arr._data for px in row if any(px))
        )
        np_mod.__getattr__ = lambda _name: _Array3D
        sys.modules["numpy"] = np_mod


_install_optional_shims()

import atlas_witness  # noqa: E402
import economy_witness  # noqa: E402
import stage_stream_witness  # noqa: E402
from tools.common import p18_stage_index as stage_index  # noqa: E402


def _make_rgb_frame(height, width, rgb, overrides=None):
    rows = [[list(rgb) for _ in range(width)] for _ in range(height)]
    for y, x, color in overrides or ():
        rows[y][x] = list(color)
    return atlas_witness.np.array(rows)


def _sample_stage_meta(gx=92.72, gz=57.41):
    return {
        "gate_table_sha256": "0" * 64,
        "files": {
            "database/stage/action01/action01_st01.xml": {
                "schema": {
                    "type": "Stage",
                    "stages": [
                        {
                            "id": "Action01_St01",
                            "sectors": [
                                ["Sector01", "map/sector01.map"],
                                ["Sector02", "map/sector02.map"],
                            ],
                            "gates": [
                                ["Sector01", "Warp01", gx, gz],
                                ["Sector02", "Warp02", 10.0, 20.0],
                            ],
                            "links": [
                                [
                                    ["Action01_St01", "Sector01", "Warp01"],
                                    ["Action01_St01", "Sector02", "Warp02"],
                                ]
                            ],
                        }
                    ],
                }
            }
        },
    }


def _build_offline_economy_html(extra_body=""):
    pts = " ".join(f"{20 + i},{120 + (i % 10)}" for i in range(365))
    rows = "".join(f"<tr><td>{i + 1}</td></tr>" for i in range(365))
    return (
        "<!doctype html><html><meta charset='utf-8'><body>"
        f"<svg viewBox='0 0 700 240'><polyline points='{pts}'/></svg>"
        f"<details><summary>展开</summary><table><tbody>{rows}</tbody></table></details>"
        f"{extra_body}</body></html>"
    )


class EconomyWitnessGateTests(unittest.TestCase):
    def _run_main_with_stubs(self, extra_args):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            argv = [
                "--directory", str(root), "--server", str(root),
                "--java", "/usr/bin/java", "--lua", "/usr/bin/lua",
                "--formula-root", str(root), "--quests", str(root / "Quest.xml"),
                "--chromium", "/usr/bin/google-chrome", *extra_args,
            ]
            mirror_mock = mock.Mock(return_value={"ran": True, "rows": 10_000})
            with (
                mock.patch.object(economy_witness, "level_proof", return_value={"ok": True}),
                mock.patch.object(economy_witness, "growth", return_value={"ok": True}),
                mock.patch.object(economy_witness, "mirrored", mirror_mock),
                mock.patch.object(economy_witness, "sql_proof", return_value={"ok": True}),
                mock.patch.object(economy_witness, "page", return_value={"ok": True}),
                mock.patch("builtins.print"),
            ):
                result = economy_witness.main(argv)
            proof = json.loads((root / "proof.json").read_text())
            return mirror_mock, result, proof

    def test_default_main_runs_mirrored_without_full_impact_flag(self):
        mirror_mock, result, proof = self._run_main_with_stubs([])
        mirror_mock.assert_called_once()
        self.assertTrue(result["mirror"]["ran"])
        self.assertEqual(proof["mirror"]["rows"], 10_000)

    def test_legacy_full_impact_flag_remains_compatible(self):
        mirror_mock, result, _ = self._run_main_with_stubs(["--full-impact"])
        mirror_mock.assert_called_once()
        self.assertTrue(result["mirror"]["ran"])

    def test_solo_parity_baseline_and_1pct_error_mutations(self):
        economy_witness.assert_solo_parity([300, 0, 0], [999868, 8250, 1482275])
        for idx, base in enumerate((999868, 8250, 1482275)):
            for factor in (1.01, 0.99):
                mutated = [999868, 8250, 1482275]
                mutated[idx] = base * factor
                with self.assertRaises(AssertionError):
                    economy_witness.assert_solo_parity([300, 0, 0], mutated)
        with self.assertRaises(AssertionError):
            economy_witness.assert_solo_parity([299, 0, 0], [999868, 8250, 1482275])
        with self.assertRaises(AssertionError):
            economy_witness.assert_solo_parity([300, 0, 0], [math.nan, 8250, 1482275])

    def test_ledger_cpi_baseline_and_1pct_error_mutations(self):
        ref = {"outside_12pct_days": 338, "cpi_low": 95.00, "cpi_high": 156.62, "last": {"cpi": 130.65}}
        stress = {"outside_12pct_days": 338, "cpi_low": 98.57, "cpi_high": 163.41, "last": {"cpi": 140.27}}
        economy_witness.assert_ledger_contract("reference", ref)
        economy_witness.assert_ledger_contract("drop_stress", stress)

        for key in ("cpi_low", "cpi_high"):
            for factor in (1.01, 0.99):
                with self.assertRaises(AssertionError):
                    economy_witness.assert_ledger_contract("reference", {**ref, key: ref[key] * factor})
        for bad in (
            {**ref, "last": {"cpi": ref["last"]["cpi"] * 1.01}},
            {**ref, "outside_12pct_days": 339},
            {**ref, "cpi_high": math.inf},
        ):
            with self.assertRaises(AssertionError):
                economy_witness.assert_ledger_contract("reference", bad)

    def test_offline_page_blocks_pageerror_and_external_requests(self):
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if not chrome or importlib.util.find_spec("playwright") is None:
            self.skipTest("chromium or playwright unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = types.SimpleNamespace(directory=root, chromium=Path(chrome))
            (root / "economy.html").write_text(_build_offline_economy_html(), encoding="utf-8")
            ok = economy_witness.page(args)
            self.assertEqual(ok["page_errors"], [])
            self.assertEqual(ok["external_requests"], 0)
            self.assertEqual(ok["chart_vertices"], 365)

            (root / "economy.html").write_text(
                _build_offline_economy_html("<script>throw new Error('boom');</script>"),
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError):
                economy_witness.page(args)

            (root / "economy.html").write_text(
                _build_offline_economy_html("<img src='https://example.invalid/x.png'/>"),
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError):
                economy_witness.page(args)


class StageStreamWitnessGateTests(unittest.TestCase):
    def test_texture_heldout_rms_baseline_and_pixel_corruption_mutations(self):
        baseline = [
            [128, 128, 7.79, 7.26, 7.19, 0.0],
            [64, 64, 6.20, 6.10, 5.95, 0.0],
            [1, 1, 0.0, 4.0, 16.0, 0.0],
        ]
        stage_stream_witness.assert_heldout_rms(baseline)

        with self.assertRaises(AssertionError):
            stage_stream_witness.assert_heldout_rms([])
        with self.assertRaises(AssertionError):
            stage_stream_witness.assert_heldout_rms([[128, 128, math.nan, 1.0, 1.0, 0.0]])
        with self.assertRaises(AssertionError):
            stage_stream_witness.assert_heldout_rms([[128, 128, 1.0, 1.0, 1.0, 5.0]])

        ref_img = Image.new("RGBA", (16, 16), (120, 140, 160, 255))
        corrupt_img = Image.new("RGBA", (16, 16), (20, 30, 40, 255))
        rms = ImageStat.Stat(ImageChops.difference(ref_img, corrupt_img)).rms
        with self.assertRaises(AssertionError):
            stage_stream_witness.assert_heldout_rms([[16, 16, *rms]])

    def test_hint_cases_25m_and_35deg_boundaries_and_mutations(self):
        gx, gz = 92.72, 57.41
        meta = _sample_stage_meta(gx, gz)
        gate = ("Action01_St01", "Sector01", "Warp01")
        cases = stage_stream_witness.hint_cases(gx, gz)
        self.assertGreaterEqual(len(cases), 16)
        observed = []
        for (x, z), (dx, dz), want in cases:
            res = stage_index.hint(meta, *gate, x, z, dx, dz)
            self.assertEqual(res["eligible"], want, f"mismatch at pos={(x, z)} vel={(dx, dz)}")
            observed.append(res)
        self.assertLess(abs(observed[4]["heading_dot"] - observed[5]["heading_dot"]), 1e-15)

        near_in = stage_index.hint(meta, *gate, gx - (25.0 - 1e-6), gz, 1.0, 0.0)
        near_out = stage_index.hint(meta, *gate, gx - (25.0 + 1e-6), gz, 1.0, 0.0)
        self.assertTrue(near_in["eligible"])
        self.assertFalse(near_out["eligible"])

        cone_in = stage_index.hint(
            meta, *gate, gx - 10.0, gz,
            math.cos(math.radians(34.99)), math.sin(math.radians(34.99)),
        )
        cone_out = stage_index.hint(
            meta, *gate, gx - 10.0, gz,
            math.cos(math.radians(35.01)), math.sin(math.radians(35.01)),
        )
        self.assertTrue(cone_in["eligible"])
        self.assertFalse(cone_out["eligible"])

    def test_hint_negative_cases_nan_inf_and_zero_velocity(self):
        gx, gz = 92.72, 57.41
        meta = _sample_stage_meta(gx, gz)
        gate = ("Action01_St01", "Sector01", "Warp01")
        negatives = stage_stream_witness.hint_negative_cases(gx, gz)
        labels = {label for label, _, _ in negatives}
        self.assertTrue(
            {"zero_velocity", "nan_position", "inf_position", "nan_velocity", "inf_velocity"}
            <= labels
        )
        for label, (x, z), (dx, dz) in negatives:
            with self.assertRaises(ValueError, msg=f"{label} should raise ValueError"):
                stage_index.hint(meta, *gate, x, z, dx, dz)

        fake_store = types.SimpleNamespace(meta=meta, folder=Path("/tmp"))
        with mock.patch.object(stage_stream_witness, "command", side_effect=ValueError("rejected")):
            res = stage_stream_witness.reject_invalid_hint(
                Path("/tmp"), Path("/usr/bin/java"), fake_store, gate,
                "zero_velocity", (gx - 10, gz), (0.0, 0.0),
            )
            self.assertTrue(res["rejected"])
        with mock.patch.object(stage_stream_witness, "command", return_value="eligible=false\n"):
            with self.assertRaises(AssertionError):
                stage_stream_witness.reject_invalid_hint(
                    Path("/tmp"), Path("/usr/bin/java"), fake_store, gate,
                    "zero_velocity", (gx - 10, gz), (0.0, 0.0),
                )

    def test_oracle_multi_seed_and_header_mutations(self):
        def _valid_output(slots, seed):
            hdr = f"slots {slots} conflicts 0 readable {slots} batch 1024 blocks 1024 seed {seed}"
            nums = " ".join(["1024"] * 1024)
            return f"{hdr}\ncanonical_utf8 987654321 {nums}\nprehashed 987654321 {nums}\n"

        class _FakeStore:
            def __init__(self, folder):
                self.folder = folder
                self.meta = {"files": {"a.xml": {}, "b.xml": {}, "c.xml": {}}}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                mock.patch.object(stage_stream_witness, "Store", return_value=_FakeStore(root)),
                mock.patch.object(
                    stage_stream_witness,
                    "command",
                    side_effect=lambda args: _valid_output(3, int(args[-1])),
                ),
            ):
                out = stage_stream_witness.oracle(root)
            self.assertEqual(out["seeds"], list(stage_stream_witness.ORACLE_SEEDS))
            self.assertEqual(len(out["runs"]), 3)

        for bad_header in (
            "",
            "error: hash mismatch",
            "slots 2 conflicts 0 readable 2 batch 1024 blocks 1024 seed 1808",
            "slots 3 conflicts 1 readable 3 batch 1024 blocks 1024 seed 1808",
            "slots 3 conflicts 0 readable 3 batch 1024 blocks 1024 seed 9999",
        ):
            with self.assertRaises(AssertionError):
                stage_stream_witness.parse_oracle_header(bad_header, 3, 1808)


class AtlasWitnessGateTests(unittest.TestCase):
    def _write_stage_xml(self, root, point_values):
        stage_dir = root / "Database" / "Stage"
        stage_dir.mkdir(parents=True, exist_ok=True)
        items = "".join(f'<item value="{val}"/>' for val in point_values)
        xml = (
            "<allm><Stage><item><Sectors><item>"
            f"<SectorLimitPoints>{items}</SectorLimitPoints>"
            "</item></Sectors></item></Stage></allm>"
        )
        (stage_dir / "TestStage.xml").write_text(xml, encoding="utf-8")

    def test_orig_rows_valid_and_invalid_2d_nan_inf_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_stage_xml(root, ["(1.5, -2.5)", "(10.0, 20.0)"])
            rows = atlas_witness.orig_rows(root)
            self.assertEqual(
                rows["database/stage/teststage.xml", 0, 0],
                [[1.5, -2.5], [10.0, 20.0]],
            )

        for bad in ("(10.0)", "(10.0,)", "(1.0, 2.0, 3.0)", "(nan, 5.0)", "(5.0, inf)", "(-inf, 1.0)"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._write_stage_xml(root, [bad])
                with self.assertRaises(ValueError, msg=f"bad point should fail: {bad}"):
                    atlas_witness.orig_rows(root)

    def test_sky_area_ratio_blocks_single_pixel_and_checks_day_night_weather(self):
        imgs = [
            _make_rgb_frame(20, 50, (10, 15, 30)),
            _make_rgb_frame(20, 50, (40, 60, 110)),
            _make_rgb_frame(20, 50, (120, 170, 235)),
            _make_rgb_frame(20, 50, (80, 95, 110)),
        ]
        weathers = ["SUNNY", "SUNNY", "SUNNY", "RAIN"]
        angles = [-90.0, 0.0, 90.0, 90.0]
        changed, ratios = atlas_witness.assert_sky_transitions(imgs, weathers, angles)
        self.assertEqual(changed, [1000, 1000, 1000])
        self.assertTrue(all(r >= 0.01 for r in ratios))

        # Single-pixel change (1/1000 = 0.1% < 1%) must fail!
        single_px_imgs = [
            _make_rgb_frame(20, 50, (10, 15, 30)),
            _make_rgb_frame(20, 50, (10, 15, 30), overrides=[(0, 0, (255, 255, 255))]),
            _make_rgb_frame(20, 50, (120, 170, 235)),
            _make_rgb_frame(20, 50, (80, 95, 110)),
        ]
        with self.assertRaises(AssertionError):
            atlas_witness.assert_sky_transitions(single_px_imgs, weathers, angles)

        # Missing night sample (all positive angles) must fail!
        with self.assertRaises(AssertionError):
            atlas_witness.assert_sky_transitions(imgs, weathers, [30.0, 45.0, 90.0, 90.0])

        # Identical weather between mid and other must fail!
        with self.assertRaises(AssertionError):
            atlas_witness.assert_sky_transitions(
                imgs, ["SUNNY", "SUNNY", "SUNNY", "SUNNY"], angles
            )


if __name__ == "__main__":
    unittest.main()
