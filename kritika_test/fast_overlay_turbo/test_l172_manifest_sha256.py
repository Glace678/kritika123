#!/usr/bin/env python3
"""
职责：验证 L172 fast_overlay_turbo SHA-256 锁定清单与门禁的正向全量通过及篡改/注入/删除阻断能力。
上下游：上游导入同目录 l172_manifest_gate.py 并读取 turbo_sha256_lock.json；下游供本地与 CI unittest 执行。
线程不变量：所有破坏性负向用例均在独立 TemporaryDirectory 副本中执行，绝不修改仓库真实资产文件。
修改后的验证方法：执行 python3 -m unittest kritika_test/fast_overlay_turbo/test_l172_manifest_sha256.py -v。
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

_TURBO_DIR = Path(__file__).resolve().parent
if str(_TURBO_DIR) not in sys.path:
    sys.path.insert(0, str(_TURBO_DIR))

import l172_manifest_gate as gate


def _copy_turbo_tree(dest: Path) -> Path:
    target = dest / "fast_overlay_turbo"
    shutil.copytree(
        _TURBO_DIR,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return target


class TestL172ManifestSha256Gate(unittest.TestCase):
    def test_real_directory_passes_full_verification(self) -> None:
        result = gate.verify_turbo_lock(_TURBO_DIR)
        self.assertTrue(result.ok, msg=result.format_report())
        self.assertEqual(result.checked_files, 8)
        self.assertEqual(result.xml_files_checked, 7)
        self.assertEqual(result.issues, ())
        self.assertEqual(gate.main(["--verify", "--turbo-dir", str(_TURBO_DIR)]), 0)

    def test_known_manifest_drift_matches_upstream_v3_drifts(self) -> None:
        lock_data = json.loads(
            (_TURBO_DIR / gate.DEFAULT_LOCK_FILENAME).read_text(encoding="utf-8")
        )
        manifest_data = json.loads(
            (_TURBO_DIR / "turbo_manifest.json").read_text(encoding="utf-8")
        )
        drift = lock_data["known_manifest_drift"]
        self.assertEqual(drift["upstream_schema"], manifest_data["schema"])
        self.assertEqual(drift["drift_count"], 5)
        self.assertEqual(len(drift["items"]), 5)

        extras = set(manifest_data["extras"])
        for missing_extra in (
            "Database/DropRuleInfos.xml",
            "UI2/Movie/Intro.bik",
            "Movie/Intro.bik",
        ):
            self.assertIn(missing_extra, extras)
            self.assertFalse((_TURBO_DIR / missing_extra).exists())

        self.assertNotIn("Database/DBList.xml", extras)
        self.assertTrue((_TURBO_DIR / "Database/DBList.xml").is_file())
        self.assertEqual(manifest_data["gpu_table_bytes"]["after"], 99317)
        self.assertEqual(
            (_TURBO_DIR / "PerformanceStateReferenceTable.xml").stat().st_size,
            130358,
        )

    def test_single_byte_tamper_in_action_command_xml_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            xml_path = copied / "Database" / "ActionCommandList_Turbo.xml"
            raw = bytearray(xml_path.read_bytes())
            raw[0] = raw[0] ^ 0x01
            xml_path.write_bytes(bytes(raw))

            result = gate.verify_turbo_lock(copied)
            self.assertFalse(result.ok)
            self.assertEqual(len(result.issues), 1)
            issue = result.issues[0]
            self.assertEqual(issue.path, "Database/ActionCommandList_Turbo.xml")
            self.assertEqual(issue.kind, "sha256_mismatch")
            self.assertIsNotNone(issue.expected_sha256)
            self.assertIsNotNone(issue.actual_sha256)
            self.assertNotEqual(issue.expected_sha256, issue.actual_sha256)
            self.assertEqual(gate.main(["--verify", "--turbo-dir", str(copied)]), 1)

    def test_unregistered_xml_injection_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            injected = copied / "Database" / "DropRuleInfos.xml"
            injected.write_text("<DropRuleInfos />\n", encoding="utf-8")

            result = gate.verify_turbo_lock(copied)
            self.assertFalse(result.ok)
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].path, "Database/DropRuleInfos.xml")
            self.assertEqual(result.issues[0].kind, "unregistered_file")

    def test_unregistered_nested_action_xml_and_bik_are_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            nested_xml = copied / "Database" / "Action" / "CustomCheat.xml"
            nested_xml.parent.mkdir(parents=True, exist_ok=True)
            nested_xml.write_text("<Action />\n", encoding="utf-8")
            injected_bik = copied / "Movie" / "Intro.bik"
            injected_bik.parent.mkdir(parents=True, exist_ok=True)
            injected_bik.write_bytes(b"BIKi")

            result = gate.verify_turbo_lock(copied)
            self.assertFalse(result.ok)
            flagged = {issue.path: issue.kind for issue in result.issues}
            self.assertEqual(
                flagged,
                {
                    "Database/Action/CustomCheat.xml": "unregistered_file",
                    "Movie/Intro.bik": "unregistered_file",
                },
            )

    def test_protected_file_deletion_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            (copied / "PerformanceStateReferenceTable.xml").unlink()

            result = gate.verify_turbo_lock(copied)
            self.assertFalse(result.ok)
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].path, "PerformanceStateReferenceTable.xml")
            self.assertEqual(result.issues[0].kind, "missing")

    def test_refresh_updates_lock_and_preserves_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            xml_path = copied / "DefaultLow.xml"
            xml_path.write_bytes(xml_path.read_bytes() + b"\n")

            self.assertFalse(gate.verify_turbo_lock(copied).ok)
            self.assertEqual(gate.main(["--refresh", "--turbo-dir", str(copied)]), 0)

            refreshed_result = gate.verify_turbo_lock(copied)
            self.assertTrue(refreshed_result.ok, msg=refreshed_result.format_report())
            refreshed_lock = json.loads(
                (copied / gate.DEFAULT_LOCK_FILENAME).read_text(encoding="utf-8")
            )
            self.assertEqual(refreshed_lock["known_manifest_drift"]["drift_count"], 5)
            self.assertEqual(
                refreshed_lock["files"]["DefaultLow.xml"]["bytes"],
                xml_path.stat().st_size,
            )


if __name__ == "__main__":
    unittest.main()
