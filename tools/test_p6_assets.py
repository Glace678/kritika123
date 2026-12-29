#!/usr/bin/env python3
# 【模块职责】用自有交换网格与粒子样本验证导出、还原与逐字节读取。
# 【上游入口与下游输出】标准 unittest 调用正式工具；只产出隔离的临时文件。
# 【线程模型与不变量】每项独占测试目录，不写原版素材；浮点时标以 GLB 实际数据为准。
# 【安全修改指南】保留临界值、旧文件不覆盖及普通导出字节验证。
"""Deterministic, synthetic QA for compatibility/safety, not native game evidence."""

import json, os, struct, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from p6_assets import Source, digest, emit, switch
from test_p6_asset_transfer import P6TransferInterruptions
from p6_vfx_compiler import compile_at, select
from p6_skeleton_anim_engine import audit, native_output, write_glb

CFG = json.loads((Path(__file__).resolve().parents[1] / "config/p6-vfx-presets.json").read_bytes())[
    "presets"
]


def xml(s):
    return b"\xff\xfe" + ('<?xml version="1.0" encoding="utf-16"?>\r\n' + s + "\r\n").encode("utf-16le")


def fixture():
    identity = [float(i in (0, 5, 10, 15)) for i in range(16)]
    rotation = {"bone": 1, "path": "rotation", "times": [0, 1],
                "values": [[0, 0, 0, 1], [0, 0, 0, -2]]}
    return {
        "version": 1,
        "bones": [
            {"name": "root", "parent": -1, "inverseBindMatrix": identity},
            {"name": "joint", "parent": 0, "inverseBindMatrix": identity},
        ],
        "primitives": [
            {
                "positions": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                "normals": [[0, 0, 0], [0, 0, 1], [0, 0, 1]],
                "weights": [[2, 2, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]],
                "joints": [[0, 1, 0, 0]] * 3,
                "indices": [0, 1, 2],
                "palette": [0, 1],
            }
        ],
        "attachmentBones": ["missing"],
        "animations": [{"name": "swing", "loop": True, "tracks": [rotation]}],
    }


class P6(unittest.TestCase):
    def test_rig(self):
        raw = fixture()
        out, edits, report = audit(raw)
        self.assertEqual(report["numeric_edits"], 3)
        self.assertEqual(report["missing_attachment_names"], ["missing"])
        self.assertEqual(audit(out)[1], {})
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            write_glb(out, root / "self.glb")
            b = (root / "self.glb").read_bytes()
            sig, ver, size, jsize, jtag = struct.unpack_from("<4sIIII", b)
            self.assertEqual((sig, ver, size, jtag), (b"glTF", 2, len(b), 0x4E4F534A))
            doc = json.loads(b[20 : 20 + jsize])
            attrs = doc["meshes"][0]["primitives"][0]["attributes"]
            self.assertEqual(set(attrs), {"POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0"})
            self.assertEqual(doc["skins"][0]["joints"], [0, 1])
            self.assertEqual(len(doc["animations"]), 1)
            ln, typ = struct.unpack_from("<II", b, 20 + jsize)
            self.assertEqual((ln, typ), (len(b) - 28 - jsize, 0x004E4942))
            self.assertTrue(
                all(
                    v["byteOffset"] % 4 == 0 and v["byteOffset"] + v["byteLength"] <= ln
                    for v in doc["bufferViews"]
                )
            )
            src = root / "original"
            src.mkdir()
            raw.update(nativeMap={}, sourceDigests={})
            blobs = {}
            for name, (old, new) in edits.items():
                f = "demo.anim" if name.startswith("anim") else "demo.Mesh"
                buf = blobs.setdefault(f, bytearray(b"owned-fixture"))
                raw["nativeMap"][name] = {"file": f, "offset": len(buf)}
                buf.extend(struct.pack("<" + "f" * len(old), *old))
                buf.extend(b"safe")
            for f, data in blobs.items():
                (src / f).write_bytes(data)
                raw["sourceDigests"][f] = digest(data)
            native_output(src, root / "fixed", raw, edits)
            for f, data in blobs.items():
                self.assertEqual((src / f).read_bytes(), data)
                new = (root / "fixed" / f).read_bytes()
                self.assertEqual(len(data), len(new))
                self.assertTrue(new.startswith(b"owned-fixture") and new.endswith(b"safe"))
            for label, (_, new) in edits.items():
                m = raw["nativeMap"][label]
                b = (root / "fixed" / m["file"]).read_bytes()
                self.assertEqual(struct.unpack_from("<" + "f" * len(new), b, m["offset"]), tuple(new))
            raw["sourceDigests"]["demo.anim"] = "0" * 64
            with self.assertRaises(ValueError):
                native_output(src, root / "refused", raw, edits)
            self.assertFalse((root / "refused").exists())

    def test_glb_bounds_match_stored_floats(self):
        source = fixture()
        for point in source["primitives"][0]["positions"]:
            point[:] = [coordinate + shift for coordinate, shift in zip(point, (0.1, -0.3, 0.2))]
        source["animations"][0]["tracks"][0]["times"] = [0.0, 0.1]
        mesh, _, _ = audit(source)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "decimal.glb"
            write_glb(mesh, target)
            contents = target.read_bytes()
            with self.assertRaises((ValueError, FileExistsError)):
                write_glb(mesh, target)
            self.assertEqual(target.read_bytes(), contents)
        metadata_length = struct.unpack_from("<I", contents, 12)[0]
        metadata = json.loads(contents[20 : 20 + metadata_length])
        binary = contents[28 + metadata_length :]
        limits = [accessor for accessor in metadata["accessors"] if "min" in accessor]
        self.assertEqual([accessor["type"] for accessor in limits], ["VEC3", "SCALAR"])
        for accessor in limits:
            view = metadata["bufferViews"][accessor["bufferView"]]
            start = view["byteOffset"]
            packed = binary[start : start + view["byteLength"]]
            width = {"VEC3": 3, "SCALAR": 1}[accessor["type"]]
            columns = list(zip(*struct.iter_unpack("<" + "f" * width, packed)))
            self.assertEqual(accessor["min"], [min(column) for column in columns])
            self.assertEqual(accessor["max"], [max(column) for column in columns])

    def test_glb_key_times_must_stay_distinct_as_float32(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "keys.glb"
            for times in ([0, 1e-49], [1., 1. + 2**-25], [16777216, 16777217], [0., 1e100]):
                source = fixture()
                source["animations"][0]["tracks"][0]["times"] = times
                mesh, _, _ = audit(source)  # The higher-precision interchange is valid.
                with self.assertRaisesRegex(ValueError, "animation key time"):
                    write_glb(mesh, target)
                self.assertFalse(target.exists())
            source["animations"][0]["tracks"][0]["times"] = [1., 1. + 2**-23]
            write_glb(audit(source)[0], target)
            output = target.read_bytes()
            count = struct.unpack_from("<I", output, 12)[0]
            gltf = json.loads(output[20 : 20 + count])
            sampler = gltf["animations"][0]["samplers"][0]
            accessor = gltf["accessors"][sampler["input"]]
            view = gltf["bufferViews"][accessor["bufferView"]]
            self.assertEqual(struct.unpack_from("<2f", output, 28 + count + view["byteOffset"]),
                             (1., 1. + 2**-23))

    def test_bad_rig(self):
        for mut in (
            lambda j: j["bones"][0].update(parent=1),
            lambda j: j["primitives"][0].update(palette=list(range(71))),
            lambda j: j["primitives"][0]["weights"][0].__setitem__(1, -1),
            lambda j: j["animations"][0]["tracks"][0].update(times=[1, 1]),
        ):
            rig = fixture()
            mut(rig)
            with self.assertRaises(ValueError):
                audit(rig)

    @staticmethod
    def vfx_fixture(base):
        src = base / "loose"
        src.mkdir()
        names = ["AppleMain/Effect/Particle2/" + x + ".particleinfo2" for x in ("dust", "ring")]
        raw = xml(
            '<p><!-- immutable -->\r\n<Spawn><Amount value="20"/><Interval value="0.1"/></Spawn>'
            '<LifeTime value="0.8"/><RenderOrder value="0"/><Alpha value="0.8"/></p>'
        )
        files = {n: raw for n in names}
        for n in ("AoeVisualInfo", "DamageFontInfo", "OutlineInfo"):
            files["Common/Database/" + n + ".xml"] = xml(
                '<root><Ref value="/Effect/Particle2/ring.particleinfo2"/></root>'
            )
        for name, data in files.items():
            p = src / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        with zipfile.ZipFile(base / "assets.zip", "w") as z:
            for k, v in files.items():
                z.writestr("Resource/" + k, v)
        auth = {n: digest(raw) for n in names}
        return src, names, raw, auth

    def check_vfx_preset(self, base, src, names, raw, auth, preset, cfg):
        bundles = []
        for i, location in enumerate((src, base / "assets.zip")):
            s = Source(location, select)
            try:
                changes, audit = compile_at(s, auth, preset, cfg)
            finally:
                s.close()
            self.assertEqual(set(changes), {names[0]})
            self.assertLessEqual(
                audit["occupancy_proxy"]["after"], audit["occupancy_proxy"]["before"]
            )
            self.assertTrue(changes[names[0]][1].startswith(b"\xff\xfe"))
            self.assertIn("<!-- immutable -->\r\n".encode("utf-16le"), changes[names[0]][1])
            b = base / (preset + str(i))
            emit(b, changes, audit)
            emit(b, changes, audit)
            bundles.append(b)
        self.assertEqual(
            (bundles[0] / "manifest.json").read_bytes(),
            (bundles[1] / "manifest.json").read_bytes(),
        )
        backup = base / ("backup-" + preset)
        self.assertEqual(switch(src, bundles[0], backup), 1)
        self.assertEqual(switch(src, bundles[0], backup), 0)
        self.assertEqual((src / names[1]).read_bytes(), raw)
        self.assertEqual(switch(src, bundles[0], backup, True), 1)
        self.assertEqual(switch(src, bundles[0], backup, True), 0)
        self.assertEqual((src / names[0]).read_bytes(), raw)

    def test_vfx(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            src, names, raw, auth = self.vfx_fixture(base)
            for preset, cfg in CFG.items():
                self.check_vfx_preset(base, src, names, raw, auth, preset, cfg)
            (src / "Common/Database/AoeVisualInfo.xml").unlink()
            s = Source(src, select)
            try:
                self.assertFalse(compile_at(s, auth, "esports-144hz", CFG["esports-144hz"])[0])
            finally:
                s.close()

    def test_bad_zip(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "bad.zip"
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("../outside.fx", "x")
            with self.assertRaises(ValueError):
                Source(f, select)


class P6ExactSourceFixtures(unittest.TestCase):
    PARTICLE = """<allm version="(0,0)"><ParticleData type="ParticleData" version="(0,1)">
    <EmitterLifeTime type="float" value="1.400000" />
    <options type="Options"><RenderOrder type="int32" value="2" /></options>
    <Spawn type="Spawn"><Interval type="float" value="0.010000" />
    <Amount type="float" value="1.000000" />
    <Interpolation type="bool" value="false" />
    <LifeTime type="float2" value="(0.020000,  0.040000)" /></Spawn>
    <Material type="Material"><MaterialName type="resource" value="/Shaders/Effect/Particle_Lighten.xml" />
    <DiffuseFactor type="float" value="12.000000" />
    <Alpha type="array"><item type="pair"><key type="float" value="0.000000" /><value type="float" value="1.000000" /></item></Alpha>
    </Material></ParticleData></allm>"""
    BLUR = """<allm version="(0,0)"><ZoomBlurData type="ZoomBlurData">
    <Amount type="float2" value="(0.010000, 0.010000)" />
    <Distance type="float" value="1500.000000" /><TextureName type="resource" value="" />
    </ZoomBlurData></allm>"""
    SHADER = (
        b"// MipFilter = Point;\r\nsampler SamplerDiffuse : register( s[0] ) = sampler_state {\r\n"
        b"  MagFilter = Linear; MinFilter = Linear; MipFilter = Point; SRGBTexture = 1;\r\n};\r\n"
        b"sampler Detail : register(s1) = sampler_state { MipFilter = Point; };\r\n"
    )

    def cli(self, *args, ok=True):
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("p6_vfx_compiler.py")), *map(str, args)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if ok:
            self.assertEqual(completed.returncode, 0, completed.stderr.decode(errors="replace"))
        else:
            self.assertNotEqual(completed.returncode, 0)
        return completed

    def write_vfx_bulk_fixture(self, root):
        particles = {
            f"AppleMain/Effect/Particle2/cosmetic-{i:02d}.particleinfo2": xml(
                self.PARTICLE.replace("\n", "\r\n")
            )
            for i in range(50)
        }
        blurs = {
            f"AppleMain/Effect/Blur/move-{i:02d}.zoomblurinfo": xml(self.BLUR.replace("\n", "\r\n"))
            for i in range(13)
        }
        shader = "AppleMain/Shaders/Code/ParticlePixelVariable.ascp"
        ring = "AppleMain/Effect/Particle2/protected-indirect.particleinfo2"
        mark = "AppleMain/Effect/Script/tell.effectInfo"
        decoy = "AppleMain/Effect/Particle2/aoe-owned.particleinfo2"
        controls = {
            f"Common/Database/{name}.xml": xml(
                '<allm><Ref value="/Textures/Effect/Warning.dds"/>'
                '<Cursor value="/data/icons/Mouse/missing.cur"/></allm>'
            )
            for name in ("AoeVisualInfo", "DamageFontInfo", "OutlineInfo")
        }
        controls["Common/Database/AoeVisualInfo.xml"] = xml(
            '<allm><Ref value="/Effect/Script/tell.effectInfo"/>'
            '<Tex value="/Textures/Effect/range.dds"/><Cursor value="/data/icons/Mouse/missing.cur"/></allm>'
        )
        unrelated = "AppleMain/Effect/Script/unrelated.effectInfo"
        protected = {
            ring: xml(self.PARTICLE.replace("\n", "\r\n")),
            decoy: xml(self.PARTICLE.replace("\n", "\r\n")),
            mark: xml('<allm><Part value="/Effect/Particle2/protected-indirect.particleinfo2"/></allm>'),
            unrelated: xml('<allm><Ref value="/Effect/unavailable.particleinfo2"/></allm>'),
            **controls,
        }
        host = "AppleMain/Shaders/Example.fx"
        host_raw = (
            b'// distinct documented-header fixture\r\n#include "Code/ParticlePixelVariable.ascp"\r\n'
        )
        authored = {**particles, **blurs, shader: self.SHADER, host: host_raw, **protected}
        for n, raw in authored.items():
            p = root / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        return particles, blurs, shader, mark, protected, host, host_raw, authored

    def verify_fxc_staging(self, w, root, bundle, host, host_raw, shader):
        fxc_prep = w / "fxc-prep"
        fxc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("p6_fxc_overlay_check.py")),
                "--resource-root",
                str(root),
                "--bundle",
                str(bundle),
                "--host",
                host,
                "--entry",
                "Main",
                "--profile",
                "ps_3_0",
                "--out",
                str(fxc_prep),
                "--prepare-only",
            ],
            check=True,
            stdout=subprocess.PIPE,
        )
        fdoc = json.loads(fxc.stdout)
        self.assertEqual(fdoc["graph_source_files"], 2)
        self.assertFalse(fdoc["fxc_native_executed"])
        self.assertEqual((fxc_prep / "original" / shader).read_bytes(), self.SHADER)
        self.assertEqual((fxc_prep / "tuned" / host).read_bytes(), host_raw)
        self.assertEqual(
            (fxc_prep / "tuned" / shader).read_bytes(), (bundle / "Resource" / shader).read_bytes()
        )

    def verify_reversible_vfx_install(
        self, root, bundle, backup, particles, blurs, shader, protected, authored
    ):
        self.assertEqual(self.cli("apply", root, bundle, backup).stdout.strip(), b"64")
        self.assertEqual(self.cli("apply", root, bundle, backup).stdout.strip(), b"0")
        for n in particles:
            content = (root / n).read_bytes()
            self.assertEqual(content[:2], b"\xff\xfe")
            src = content.decode("utf-16")
            self.assertIn('value="(0.017000,  0.034000)"', src)
            self.assertIn('Amount type="float" value="0.800000"', src)
            self.assertIn('Interval type="float" value="0.010800"', src)
            self.assertIn('DiffuseFactor type="float" value="6.898551"', src)
            self.assertIn('EmitterLifeTime type="float" value="1.400000"', src)
            self.assertIn('<value type="float" value="1.000000" />', src)
            self.assertNotIn("\n", src.replace("\r\n", ""))
        for n in blurs:
            src = (root / n).read_bytes().decode("utf-16")
            self.assertIn('value="(0.007500, 0.007500)"', src)
            self.assertIn('value="1500.000000"', src)
            self.assertIn('TextureName type="resource" value=""', src)
        self.assertEqual(
            (root / shader).read_bytes(),
            self.SHADER.replace(
                b"MinFilter = Linear; MipFilter = Point;",
                b"MinFilter = Linear; MipFilter = Linear;",
                1,
            ),
        )
        self.assertTrue(all((root / p).read_bytes() == v for p, v in protected.items()))
        self.assertEqual(self.cli("rollback", root, bundle, backup).stdout.strip(), b"64")
        self.assertEqual(self.cli("rollback", root, bundle, backup).stdout.strip(), b"0")
        self.assertTrue(all((root / p).read_bytes() == v for p, v in authored.items()))

    def write_vfx_test_receipt(self, report, protected):
        if os.environ.get("P6_VFX_TEST_RECEIPT"):
            Path(os.environ["P6_VFX_TEST_RECEIPT"]).write_text(
                json.dumps(
                    {
                        "format_exact_fixtures": True,
                        "actual_owner_assets_measured": False,
                        "particle_files": 50,
                        "blur_files": 13,
                        "shader_files": 1,
                        "changed": 64,
                        "apply_counts": [64, 0],
                        "rollback_counts": [64, 0],
                        "protected_unchanged": len(protected),
                        "occupancy_proxy": report["occupancy_proxy"],
                        "fxc_original_vs_tuned_include_staged": True,
                        "fxc_executed": False,
                        "unrelated_reference_did_not_block": True,
                        "unknown_protected_effect_blocked": True,
                    }
                )
                + "\n"
            )

    def test_real_format_scan_build_and_restore(self):
        with tempfile.TemporaryDirectory() as td:
            w = Path(td)
            root = w / "Resource"
            root.mkdir()
            fixture_assets = self.write_vfx_bulk_fixture(root)
            particles, blurs, shader, mark, protected, host, host_raw, authored = fixture_assets
            auth = w / "review.json"
            self.cli("--scan-candidates", root, "--out", auth)
            candidates = json.loads(auth.read_bytes())
            self.assertEqual(set(candidates), set(particles) | set(blurs) | {shader})
            self.assertEqual(set(json.loads(self.cli("scan-candidates", root).stdout)), set(candidates))
            bundle, backup = w / "out", w / "backup"
            for _ in range(2):
                self.cli("build", root, bundle, "--preset", "ultra-clarity", "--approved-visuals", auth)
            report = json.loads((bundle / "audit.json").read_bytes())
            self.assertEqual(report["edited"], 64)
            self.assertEqual(report["unresolved_refs"], 0)
            self.assertEqual(report["unresolved_nonprotected_effect_refs"], 1)
            self.assertTrue(report["occupancy_proxy"]["not_gpu_measurement"])
            self.assertAlmostEqual(report["occupancy_proxy"]["before"], 150.0)
            self.assertLess(report["occupancy_proxy"]["after"], 100)
            self.assertEqual(report["shader_changes"][shader]["before"]["mip_point"], 2)
            self.assertEqual(report["shader_changes"][shader]["after"]["mip_point"], 1)
            self.verify_fxc_staging(w, root, bundle, host, host_raw, shader)
            self.verify_reversible_vfx_install(
                root, bundle, backup, particles, blurs, shader, protected, authored
            )
            # A real missing effect reference reachable from a warning still fails closed.
            (root / mark).write_bytes(xml('<allm><Ref value="/Effect/MISSING.particleinfo2"/></allm>'))
            self.cli("--scan-candidates", root, ok=False)
            audit2 = json.loads(
                self.cli(
                    "build", root, w / "locked", "--preset", "ultra-clarity", "--approved-visuals", auth
                ).stdout
            )
            self.assertEqual((audit2["edited"], audit2["unresolved_refs"]), (0, 1))
            self.write_vfx_test_receipt(report, protected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
