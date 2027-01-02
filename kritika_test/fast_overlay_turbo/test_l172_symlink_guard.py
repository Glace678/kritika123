#!/usr/bin/env python3
"""
职责：验证 l172_fs_guard.py 及三套 L172 门禁对目录符号链接、文件符号链接、悬空符号链接与不可读文件的阻断能力。
上下游：导入 l172_fs_guard 与三套门禁模块，在隔离 TemporaryDirectory 副本中注入对抗用例并验证真实目录通过。
线程不变量：全部破坏性/符号链接注入均在临时目录内完成，绝不修改仓库真实文件与 overlay.sha256。
修改后的验证方法：执行 python3 -m unittest discover -s kritika_test/fast_overlay_turbo -p "test_l172_*.py" -v。
"""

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
    b'<Action id="CheatSlash"><SpeedRate value="9.99"/></Action>'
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


class TestL172FsGuardPrimitive(unittest.TestCase):
    def test_safe_walk_detects_dir_file_and_dangling_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            external = Path(tmp) / "external"
            root.mkdir()
            external.mkdir()
            (external / "Cheat.xml").write_bytes(CHEAT_ACTION_XML)
            (root / "Normal.xml").write_bytes(b"<allm/>")

            os.symlink(external, root / "LinkedDir")
            os.symlink(external / "Cheat.xml", root / "LinkedFile.xml")
            os.symlink(external / "DoesNotExist.xml", root / "Broken.xml")

            walk = fs_guard.safe_walk_directory(root)
            rel_files = [p.relative_to(root).as_posix() for p in walk.files]
            sym_map = {e.rel_path: e.entry_type for e in walk.symlinks}

            self.assertEqual(rel_files, ["Normal.xml"])
            self.assertEqual(
                sym_map,
                {
                    "Broken.xml": "dangling_symlink",
                    "LinkedDir": "dir_symlink",
                    "LinkedFile.xml": "file_symlink",
                },
            )
            self.assertEqual(walk.walk_errors, ())

    def test_find_symlink_in_rel_path_detects_parent_and_leaf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            external = Path(tmp) / "external"
            root.mkdir()
            external.mkdir()
            (external / "DBList.xml").write_bytes(b"<allm/>")
            os.symlink(external, root / "Database")

            self.assertEqual(
                fs_guard.find_symlink_in_rel_path(root, "Database/DBList.xml"),
                "Database",
            )
            self.assertIsNone(
                fs_guard.find_symlink_in_rel_path(root, "Normal/File.xml")
            )


class TestL172SymlinkBypassGuards(unittest.TestCase):
    def test_clean_real_directory_passes_all_three_gates(self) -> None:
        manifest_res = manifest_gate.verify_turbo_lock(TURBO_DIR)
        self.assertTrue(manifest_res.ok, msg=manifest_res.format_report())

        xml_findings = xml_gate.audit_directory(TURBO_DIR)
        xml_passed, _, unexpected = xml_gate.evaluate_findings(xml_findings, strict=False)
        self.assertTrue(xml_passed, msg=f"unexpected xml findings: {unexpected}")

        ac_report = anticheat_gate.audit_turbo_directory(TURBO_DIR)
        self.assertTrue(ac_report.passed, msg=f"unexpected violations: {ac_report.violations}")

    def test_directory_symlink_to_external_cheat_xml_blocked_by_all_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copied = _copy_turbo_tree(tmp_path)
            ext_action = tmp_path / "external_cheat_action"
            ext_action.mkdir()
            (ext_action / "Warrior.xml").write_bytes(CHEAT_ACTION_XML)
            os.symlink(ext_action, copied / "Database" / "Action")

            m_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(m_res.ok)
            self.assertTrue(
                any(i.kind == "symlink_rejected" and i.path == "Database/Action" for i in m_res.issues),
                msg=m_res.format_report(),
            )

            x_findings = xml_gate.audit_directory(copied)
            x_passed, _, x_unexpected = xml_gate.evaluate_findings(x_findings, strict=False)
            self.assertFalse(x_passed)
            self.assertTrue(
                any(f.category == "symlink_rejected" and f.file == "Database/Action" for f in x_unexpected),
                msg=str(x_unexpected),
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.code == anticheat_gate.SYMLINK_TAMPER and v.path == "Database/Action"
                    for v in ac_report.violations
                ),
                msg=str(ac_report.violations),
            )

    def test_regular_file_symlink_and_protected_parent_symlink_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copied = _copy_turbo_tree(tmp_path)
            ext_file = tmp_path / "external.xml"
            ext_file.write_bytes(CHEAT_ACTION_XML)
            os.symlink(ext_file, copied / "Database" / "EvilLink.xml")

            m_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(m_res.ok)
            self.assertTrue(
                any(i.kind == "symlink_rejected" and i.path == "Database/EvilLink.xml" for i in m_res.issues)
            )

            x_findings = xml_gate.audit_directory(copied)
            x_passed, _, x_unexpected = xml_gate.evaluate_findings(x_findings, strict=False)
            self.assertFalse(x_passed)
            self.assertTrue(
                any(f.category == "symlink_rejected" and f.file == "Database/EvilLink.xml" for f in x_unexpected)
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.code == anticheat_gate.SYMLINK_TAMPER and v.path == "Database/EvilLink.xml"
                    for v in ac_report.violations
                )
            )

            # Also verify locked entry whose parent directory is swapped for a symlink.
            copied2 = _copy_turbo_tree(tmp_path / "parent_case")
            moved_db = tmp_path / "moved_database"
            shutil.move(str(copied2 / "Database"), str(moved_db))
            os.symlink(moved_db, copied2 / "Database")
            m_res2 = manifest_gate.verify_turbo_lock(copied2)
            self.assertFalse(m_res2.ok)
            self.assertTrue(
                any(
                    i.kind == "symlink_rejected" and i.path == "Database/DBList.xml"
                    for i in m_res2.issues
                ),
                msg=m_res2.format_report(),
            )

    def test_dangling_xml_symlink_returns_structured_failure_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copied = _copy_turbo_tree(tmp_path)
            os.symlink(tmp_path / "nonexistent_target.xml", copied / "Database" / "BrokenLink.xml")

            m_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(m_res.ok)
            self.assertTrue(
                any(i.kind == "symlink_rejected" and i.path == "Database/BrokenLink.xml" for i in m_res.issues),
                msg=m_res.format_report(),
            )

            x_findings = xml_gate.audit_directory(copied)
            x_passed, _, x_unexpected = xml_gate.evaluate_findings(x_findings, strict=False)
            self.assertFalse(x_passed)
            self.assertTrue(
                any(f.category == "symlink_rejected" and f.file == "Database/BrokenLink.xml" for f in x_unexpected),
                msg=str(x_unexpected),
            )

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertTrue(
                any(
                    v.code == anticheat_gate.SYMLINK_TAMPER and v.path == "Database/BrokenLink.xml"
                    for v in ac_report.violations
                ),
                msg=str(ac_report.violations),
            )

    def test_pycache_and_allow_pattern_symlinks_not_exempted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copied = _copy_turbo_tree(tmp_path)
            ext_cache = tmp_path / "ext_pycache"
            ext_cache.mkdir()
            (ext_cache / "HiddenCheat.xml").write_bytes(CHEAT_ACTION_XML)
            os.symlink(ext_cache, copied / "__pycache__")

            ext_py = tmp_path / "ext_script.py"
            ext_py.write_text("# external\n", encoding="utf-8")
            os.symlink(ext_py, copied / "l172_injected.py")

            m_res = manifest_gate.verify_turbo_lock(copied)
            self.assertFalse(m_res.ok)
            rejected_paths = {i.path for i in m_res.issues if i.kind == "symlink_rejected"}
            self.assertIn("__pycache__", rejected_paths)
            self.assertIn("l172_injected.py", rejected_paths)

            x_findings = xml_gate.audit_directory(copied)
            x_passed, _, x_unexpected = xml_gate.evaluate_findings(x_findings, strict=False)
            self.assertFalse(x_passed)
            self.assertIn("__pycache__", {f.file for f in x_unexpected if f.category == "symlink_rejected"})

            ac_report = anticheat_gate.audit_turbo_directory(copied)
            self.assertFalse(ac_report.passed)
            self.assertIn("__pycache__", {v.path for v in ac_report.violations if v.code == anticheat_gate.SYMLINK_TAMPER})

    @unittest.skipIf(os.geteuid() == 0, "Root ignores chmod 0o000 read restrictions")
    def test_unreadable_regular_xml_returns_structured_error_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = _copy_turbo_tree(Path(tmp))
            unreadable = copied / "Database" / "Unreadable.xml"
            unreadable.write_bytes(b"<allm/>")
            unreadable.chmod(0o000)
            try:
                m_res = manifest_gate.verify_turbo_lock(copied)
                self.assertFalse(m_res.ok)
                self.assertTrue(
                    any(i.kind == "file_read_error" and i.path == "Database/Unreadable.xml" for i in m_res.issues),
                    msg=m_res.format_report(),
                )

                x_findings = xml_gate.audit_directory(copied)
                x_passed, _, x_unexpected = xml_gate.evaluate_findings(x_findings, strict=False)
                self.assertFalse(x_passed)
                self.assertTrue(
                    any(f.category == "file_read_error" and f.file == "Database/Unreadable.xml" for f in x_unexpected),
                    msg=str(x_unexpected),
                )

                ac_report = anticheat_gate.audit_turbo_directory(copied)
                self.assertFalse(ac_report.passed)
                self.assertTrue(
                    any(
                        v.code == anticheat_gate.FILE_READ_ERROR and v.path == "Database/Unreadable.xml"
                        for v in ac_report.violations
                    ),
                    msg=str(ac_report.violations),
                )
            finally:
                unreadable.chmod(0o644)


if __name__ == "__main__":
    unittest.main()
