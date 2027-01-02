#!/usr/bin/env python3
# 【模块职责】验证 l172_fs_guard 与三套 L172 门禁对目录符号链接、文件符号链接、悬空链接及不可读文件的 100% 拦截。
# 【上游入口与下游输出】通过 unittest 在隔离临时目录中复现符号链接绕过向量并验证三套门禁结构化阻断输出。
# 【线程模型与不变量】所有变异均发生在 TemporaryDirectory 内，绝不修改仓库真实资产或 overlay.sha256。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增文件系统边界防护规则时须同步补充三套门禁端到端回归用例。
"""Regression tests for symlink rejection and safe file-read handling across all three L172 gates."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

TURBO_DIR = Path(__file__).resolve().parent
if str(TURBO_DIR) not in sys.path:
    sys.path.insert(0, str(TURBO_DIR))

import l172_action_anticheat_gate as anticheat_gate  # noqa: E402
import l172_fs_guard as fs_guard  # noqa: E402
import l172_manifest_gate as manifest_gate  # noqa: E402
import l172_xml_integrity_gate as xml_gate  # noqa: E402

CHEAT_ACTION_XML = (
    b'<allm version="(0,0)"><ActionList>'
    b'<Action id="Warrior_Slash01"><SpeedRate value="9.99"/></Action>'
    b"</ActionList></allm>"
)


def _copy_turbo_tree(dest: Path) -> Path:
    target = dest / "fast_overlay_turbo"
    shutil.copytree(
        TURBO_DIR,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return target


def _create_external_cheat_dir(base: Path) -> Path:
    ext_dir = base / "external_cheat_actions"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "Warrior.xml").write_bytes(CHEAT_ACTION_XML)
    return ext_dir


class TestL172FsGuardPrimitives(unittest.TestCase):
    def test_safe_walk_detects_dir_file_and_dangling_symlinks_without_following(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            (root / "normal.xml").write_text("<allm/>", encoding="utf-8")

            ext_dir = _create_external_cheat_dir(Path(tmp))
            os.symlink(ext_dir, root / "linked_dir")
            os.symlink(ext_dir / "Warrior.xml", root / "linked_file.xml")
            os.symlink(Path(tmp) / "does_not_exist.xml", root / "broken.xml")

            result = fs_guard.safe_walk_directory(root)
            self.assertEqual([rel for rel, _ in result.files], ["normal.xml"])
            by_path = {sym.rel_path: sym.entry_type for sym in result.symlinks}
            self.assertEqual(
                by_path,
                {
                    "broken.xml": "dangling_symlink",
                    "linked_dir": "dir_symlink",
                    "linked_file.xml": "file_symlink",
                },
            )

    def test_find_symlink_component_detects_parent_and_leaf_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            root.mkdir()
            ext_dir = _create_external_cheat_dir(Path(tmp))
            os.symlink(ext_dir, root / "Database")

            self.assertEqual(
                fs_guard.find_symlink_component(root, "Database/Warrior.xml"),
                "Database",
            )
            self.assertIsNone(fs_guard.find_symlink_component(root, "DefaultLow.xml"))


class TestL172ThreeGatesSymlinkRegression(unittest.TestCase):
    def test_dir_symlink_to_external_cheat_xml_blocked_by_all_three_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            ext_dir = _create_external_cheat_dir(Path(tmp))
            os.symlink(ext_dir, copied / "Database" / "Action")

            manifest_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(manifest_res.ok)
            self.assertTrue(
                any(
                    i.path == "Database/Action" and i.kind == "symlink_rejected"
                    for i in manifest_res.issues
                ),
                msg=manifest_res.format_report(),
            )

            xml_findings = xml_gate.audit_directory(copied)
            xml_passed, _, xml_unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
            self.assertFalse(xml_passed)
            self.assertTrue(
                any(
                    f.file == "Database/Action" and f.category == "symlink_rejected"
                    for f in xml_unexpected
                ),
                msg=str(xml_unexpected),
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.path == "Database/Action" and v.code == anticheat_gate.SYMLINK_TAMPER
                    for v in ac_report.violations
                ),
                msg=str(ac_report.violations),
            )

    def test_regular_file_symlink_blocked_by_all_three_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            ext_dir = _create_external_cheat_dir(Path(tmp))
            os.symlink(ext_dir / "Warrior.xml", copied / "Database" / "InjectedLink.xml")

            manifest_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(manifest_res.ok)
            self.assertTrue(
                any(
                    i.path == "Database/InjectedLink.xml" and i.kind == "symlink_rejected"
                    for i in manifest_res.issues
                )
            )

            xml_findings = xml_gate.audit_directory(copied)
            xml_passed, _, xml_unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
            self.assertFalse(xml_passed)
            self.assertTrue(
                any(
                    f.file == "Database/InjectedLink.xml" and f.category == "symlink_rejected"
                    for f in xml_unexpected
                )
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.path == "Database/InjectedLink.xml" and v.code == anticheat_gate.SYMLINK_TAMPER
                    for v in ac_report.violations
                )
            )

    def test_dangling_xml_symlink_returns_structured_failure_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            os.symlink(Path(tmp) / "missing_target.xml", copied / "Database" / "BrokenLink.xml")

            manifest_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(manifest_res.ok)
            self.assertTrue(
                any(
                    i.path == "Database/BrokenLink.xml" and i.kind == "symlink_rejected"
                    for i in manifest_res.issues
                )
            )

            xml_findings = xml_gate.audit_directory(copied)
            xml_passed, _, xml_unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
            self.assertFalse(xml_passed)
            self.assertTrue(
                any(
                    f.file == "Database/BrokenLink.xml" and f.category == "symlink_rejected"
                    for f in xml_unexpected
                )
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.path == "Database/BrokenLink.xml" and v.code == anticheat_gate.SYMLINK_TAMPER
                    for v in ac_report.violations
                )
            )

    def test_pycache_directory_symlink_not_exempted_by_allow_patterns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            ext_dir = _create_external_cheat_dir(Path(tmp))
            os.symlink(ext_dir, copied / "__pycache__")

            manifest_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(manifest_res.ok)
            self.assertTrue(
                any(
                    i.path == "__pycache__" and i.kind == "symlink_rejected"
                    for i in manifest_res.issues
                ),
                msg=manifest_res.format_report(),
            )

            xml_findings = xml_gate.audit_directory(copied)
            xml_passed, _, xml_unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
            self.assertFalse(xml_passed)
            self.assertTrue(
                any(
                    f.file == "__pycache__" and f.category == "symlink_rejected"
                    for f in xml_unexpected
                )
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.path == "__pycache__" and v.code == anticheat_gate.SYMLINK_TAMPER
                    for v in ac_report.violations
                )
            )

    def test_locked_parent_directory_symlink_rejected_in_manifest_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            relocated_db = Path(tmp) / "relocated_database"
            shutil.move(str(copied / "Database"), str(relocated_db))
            os.symlink(relocated_db, copied / "Database")

            manifest_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(manifest_res.ok)
            rejected_paths = {
                i.path for i in manifest_res.issues if i.kind == "symlink_rejected"
            }
            self.assertIn("Database", rejected_paths)
            self.assertIn("Database/DBList.xml", rejected_paths)

            with self.assertRaises(ValueError):
                manifest_gate.refresh_turbo_lock(copied)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores chmod 000")
    def test_unreadable_regular_xml_returns_structured_read_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            target_xml = copied / "DefaultLow.xml"
            target_xml.chmod(0o000)
            try:
                manifest_res = manifest_gate.verify_turbo_lock(copied)
                self.assertFalse(manifest_res.ok)
                self.assertTrue(
                    any(
                        i.path == "DefaultLow.xml" and i.kind == "file_read_error"
                        for i in manifest_res.issues
                    )
                )

                xml_findings = xml_gate.audit_directory(copied)
                xml_passed, _, xml_unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
                self.assertFalse(xml_passed)
                self.assertTrue(
                    any(
                        f.file == "DefaultLow.xml" and f.category == "file_read_error"
                        for f in xml_unexpected
                    )
                )

                ac_report = anticheat_gate.audit_turbo_directory(copied)
                self.assertFalse(ac_report.passed)
                self.assertTrue(
                    any(
                        v.path == "DefaultLow.xml" and v.code == anticheat_gate.FILE_READ_ERROR
                        for v in ac_report.violations
                    )
                )
            finally:
                target_xml.chmod(0o644)


if __name__ == "__main__":
    unittest.main()
