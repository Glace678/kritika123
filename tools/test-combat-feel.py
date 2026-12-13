#!/usr/bin/env python3
"""Owner-resource tests. Requires the supplied Resource tree and an actual Lua 5.1 compiler."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import combat_feel_install as install
import combat_feel_overlay as overlay

OPTIONS = None


class CombatFeelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = install.root(OPTIONS.resource)
        cls.rules = overlay.parse_rules(OPTIONS.rules)
        cls.changes, cls.audit = overlay.build(cls.source, cls.rules)

    def test_full_resource_audit_and_encoding(self):
        self.assertEqual(len(self.audit["actions"]), 32)
        self.assertEqual(sum(self.audit["cameraTiers"]), 34)
        self.assertEqual(self.audit["cameraTiers"], [7, 9, 11, 7])
        for rel, (before, after) in self.changes.items():
            self.assertEqual(before, (self.source / rel).read_bytes())
            if rel.endswith((".xml", ".camerashakeinfo")):
                self.assertTrue(before.startswith(b"\xff\xfe"))
                self.assertTrue(after.startswith(b"\xff\xfe"))
                old, new = overlay.XmlSource(before), overlay.XmlSource(after)
                self.assertEqual(overlay.ranges(old.root), overlay.ranges(new.root))
            self.assertNotIn("/Formula/", rel)
        self.assertEqual(len(self.changes), 37)

    def test_camera_four_tiers_are_bounded_not_fake_curves(self):
        for rel, (old, new) in self.changes.items():
            if not rel.startswith(overlay.SHAKE + "/"):
                continue
            a = overlay.XmlSource(old).root.find("CameraShakeData")
            b = overlay.XmlSource(new).root.find("CameraShakeData")
            for x, y in zip(a, b):
                self.assertEqual(x.tag, y.tag)
                if x.tag == "Distance":
                    self.assertEqual(x.attrib, y.attrib)
                elif x.tag == "Frequency":
                    self.assertLessEqual(float(y.get("value")), float(x.get("value")))
            self.assertEqual({x.tag for x in b}, {"Amplitude", "Frequency", "Distance"})
        # These files have NO duration/envelope property. This test does not invent one.
        self.assertIn("unverified", self.audit["evidence"]["camera"])

    def test_build_is_repeatable_and_source_is_not_written(self):
        with tempfile.TemporaryDirectory(prefix="combat-feel-test-") as work:
            root = Path(work)
            for tag in ("a", "b"):
                install.emit(self.source, root / tag, self.changes, self.audit)
                install.emit(self.source, root / tag, self.changes, self.audit)
            files = sorted(p.relative_to(root / "a") for p in (root / "a").rglob("*") if p.is_file())
            for rel in files:
                self.assertEqual((root / "a" / rel).read_bytes(), (root / "b" / rel).read_bytes())
            for rel, (before, unused) in self.changes.items():
                self.assertEqual((self.source / rel).read_bytes(), before)

    def test_install_rollback_idempotent_and_tamper_rejected(self):
        with tempfile.TemporaryDirectory(prefix="combat-feel-install-") as work:
            root = Path(work)
            game = root / "game"
            game.mkdir()
            out = root / "overlay"
            install.emit(self.source, out, self.changes, self.audit)
            for rel, (old, unused) in self.changes.items():
                dst = game / "Resource" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(old)
            backup = install.apply(game, out)
            self.assertEqual(install.apply(game, out), backup)
            install.rollback(game, backup)
            install.rollback(game, backup)
            for rel, (old, unused) in self.changes.items():
                self.assertEqual((game / "Resource" / rel).read_bytes(), old)
            target = game / "Resource" / next(iter(self.changes))
            target.write_bytes(b"not an owner-approved version")
            with self.assertRaises(ValueError):
                install.apply(game, out)
            with self.assertRaises(ValueError):
                install.rollback(game, backup)

    def test_original_ai_decision_function_five_difficulties(self):
        with tempfile.TemporaryDirectory(prefix="combat-ai-") as tmp:
            constants = Path(tmp) / "Constants.lua"
            constants.write_bytes(self.changes[overlay.CONSTANTS][1])
            subprocess.run(
                [
                    str(OPTIONS.lua),
                    str(Path(__file__).with_name("test-combat-feel-ai.lua")),
                    str(constants),
                    str(self.source / "Common/Script/AIScripts/AI_TypeBlocks.lua"),
                ],
                check=True,
            )

    def test_manifest_and_rules_fail_closed(self):
        for path in (
            "../Formula/x.lua",
            "/x.xml",
            "Common/Script/Formula/GetDamage.lua",
            "Common/Database/Action/Player/../../save.xml",
        ):
            with self.assertRaises(ValueError):
                overlay.path_for(path)
        with self.assertRaises(ValueError):
            overlay.XmlSource(b'<!DOCTYPE a [<!ENTITY x "hi">]><a>&x;</a>')
        self.assertEqual(
            overlay.ranges(overlay.XmlSource(b'<a><StartTime value="1"/><EndTime value=""/></a>').root)[
                2
            ].total(),
            1,
        )

    def test_lua51_all_scripts_and_modified_state_lifecycle(self):
        compiler, runtime = str(OPTIONS.luac), str(OPTIONS.lua)
        scripts = sorted((self.source / "Common/Script").rglob("*.lua"))
        self.assertEqual(len(scripts), 1716)
        bad = []
        for script in scripts:
            p = subprocess.run([compiler, "-p", str(script)], capture_output=True)
            if p.returncode:
                bad.append((str(script.relative_to(self.source)), p.stderr.decode(errors="replace")))
        self.assertEqual(bad, [])
        modified = self.changes[overlay.FREEZE][1]
        with tempfile.TemporaryDirectory(prefix="combat-lua-") as work:
            state = Path(work) / "state.lua"
            state.write_bytes(modified)
            subprocess.run([compiler, "-p", str(state)], check=True)
            harness = Path(__file__).with_name("test-combat-feel-state.lua")
            p = subprocess.run([runtime, str(harness), str(state)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("state_lifecycle_ok", p.stdout)


def main():
    global OPTIONS
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource", type=Path, default=os.environ.get("KRITIKA_COMBAT_RESOURCE"))
    ap.add_argument("--rules", type=Path, default=overlay.REPO / "config/combat-feel-rules.json")
    ap.add_argument("--lua", type=Path, default=shutil.which("lua5.1") or shutil.which("lua"))
    ap.add_argument("--luac", type=Path, default=shutil.which("luac5.1") or shutil.which("luac"))
    OPTIONS = ap.parse_args()
    if not OPTIONS.resource or not OPTIONS.lua or not OPTIONS.luac:
        ap.error("provide --resource, --lua and --luac (Lua 5.1, no guessed substitute)")
    version = subprocess.run([str(OPTIONS.lua), "-v"], capture_output=True, text=True)
    if "Lua 5.1" not in version.stdout + version.stderr:
        ap.error("Lua 5.1 is required")
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CombatFeelTests)
    )
    print(
        json.dumps(
            {
                "tests": result.testsRun,
                "passed": result.wasSuccessful(),
                "native_camera_endpoint_verified": False,
                "windows_visual_verified": False,
            }
        )
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
