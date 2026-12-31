"""【模块职责】回归验证 new_output_path 的路径规范化、单级文件名与可选根目录越界拦截。
【上游入口与下游输出】直接调用 tools/common/new_output.py 的 new_output_path，零外部依赖。
【线程模型与不变量】全部用例仅在临时目录运行，验证越界请求 100% 被拦截且不污染外部文件。
【安全修改指南】新增路径校验规则时同步补充正反例，使用 python3 -m unittest 运行。
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.new_output import new_output_path


class _CustomPathLike:
    def __init__(self, path):
        self._path = str(path)

    def __fspath__(self):
        return self._path


class TestNewOutputPathSecurity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.work_dir = self.root / "work"
        self.work_dir.mkdir()
        self.outside_dir = self.root / "outside"
        self.outside_dir.mkdir()
        self.protected = self.outside_dir / "protected.txt"
        self.protected.write_text("SAFE", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _assert_rejected(self, target, prefix, staged_name, base_dir=None):
        with self.assertRaises(ValueError):
            with new_output_path(target, prefix, staged_name, base_dir=base_dir) as staged:
                staged.write_text("PWNED", encoding="utf-8")

    def test_rejects_staged_name_traversal_and_absolute_paths(self):
        target = self.work_dir / "out.json"
        bad_names = [
            "../escape.txt",
            "..\\escape.txt",
            "sub/escape.txt",
            "sub\\escape.txt",
            str(self.protected),
            "/etc/passwd",
            "C:\\evil.txt",
            "C:evil.txt",
            ".",
            "..",
            "",
            "asset\x00.glb",
            None,
        ]
        for bad_name in bad_names:
            with self.subTest(staged_name=bad_name):
                self._assert_rejected(target, ".out-", bad_name)
        self.assertEqual(self.protected.read_text(encoding="utf-8"), "SAFE")
        self.assertFalse(target.exists())

    def test_rejects_prefix_traversal_separators_and_nul(self):
        target = self.work_dir / "out.json"
        before_outside = set(self.outside_dir.iterdir())
        before_root = set(self.root.iterdir())
        bad_prefixes = [
            "../escape-",
            "..\\escape-",
            "sub/pre-",
            "sub\\pre-",
            "pre..fix-",
            "..",
            "C:pre-",
            "C:\\pre-",
            ".pad\x00-",
            None,
        ]
        for bad_prefix in bad_prefixes:
            with self.subTest(prefix=bad_prefix):
                self._assert_rejected(target, bad_prefix, "practice.json")
        self.assertEqual(set(self.outside_dir.iterdir()), before_outside)
        self.assertEqual(set(self.root.iterdir()), before_root)
        self.assertFalse(target.exists())

    def test_rejects_invalid_targets_and_symlinks(self):
        symlink_file = self.work_dir / "link_to_protected.txt"
        os.symlink(self.protected, symlink_file)
        dangling_link = self.work_dir / "dangling.txt"
        os.symlink(self.outside_dir / "missing.txt", dangling_link)
        bad_targets = [
            "",
            ".",
            "..",
            str(self.work_dir),
            f"{self.work_dir}/",
            f"{self.work_dir}/.",
            f"{self.work_dir}/..",
            f"{self.work_dir}/bad\x00.json",
            symlink_file,
            dangling_link,
            self.work_dir / "nonexistent_dir" / "out.json",
            None,
            b"bytes-path.json",
        ]
        for bad_target in bad_targets:
            with self.subTest(target=bad_target):
                self._assert_rejected(bad_target, ".pad-output-", "practice.json")
        self.assertEqual(self.protected.read_text(encoding="utf-8"), "SAFE")

    def test_base_dir_blocks_escape_and_symlink_parent(self):
        escaped_abs = self.outside_dir / "escaped.json"
        escaped_rel = self.work_dir / ".." / "outside" / "escaped_rel.json"
        symlink_parent = self.work_dir / "linked_sub"
        os.symlink(self.outside_dir, symlink_parent)
        escaped_via_symlink = symlink_parent / "via_symlink.json"

        for bad_target in (escaped_abs, escaped_rel, escaped_via_symlink):
            with self.subTest(target=bad_target):
                self._assert_rejected(
                    bad_target, ".pad-output-", "practice.json", base_dir=self.work_dir
                )
        self.assertFalse(escaped_abs.exists())
        self.assertFalse((self.outside_dir / "escaped_rel.json").exists())
        self.assertFalse((self.outside_dir / "via_symlink.json").exists())

    def test_rejects_invalid_base_dir(self):
        target = self.work_dir / "ok.json"
        for bad_base in ("", self.root / "missing", self.protected, f"{self.work_dir}\x00"):
            with self.subTest(base_dir=bad_base):
                self._assert_rejected(target, ".pad-output-", "practice.json", base_dir=bad_base)

    def test_supports_path_str_pathlike_and_base_dir_publish(self):
        nested = self.work_dir / "nested"
        nested.mkdir()
        cases = [
            (self.work_dir / "asset.glb", ".glb-output-", "asset.glb", None, b"GLB"),
            (str(self.work_dir / "practice.json"), ".pad-output-", "practice.json", None, b"{}"),
            (
                _CustomPathLike(nested / "bounded.json"),
                ".pad-output-",
                "practice.json",
                str(self.work_dir),
                b"OK",
            ),
        ]
        for target, prefix, staged_name, base_dir, payload in cases:
            with self.subTest(target=target):
                with new_output_path(target, prefix, staged_name, base_dir=base_dir) as staged:
                    self.assertEqual(staged.name, staged_name)
                    staged.write_bytes(payload)
                self.assertEqual(Path(os.fspath(target)).read_bytes(), payload)

    def test_exception_cleans_scratch_and_preserves_existing_file(self):
        target = self.work_dir / "aborted.json"
        with self.assertRaises(RuntimeError):
            with new_output_path(target, ".pad-output-", "practice.json") as staged:
                staged.write_text("partial", encoding="utf-8")
                raise RuntimeError("abort write")
        self.assertFalse(target.exists())
        self.assertEqual(list(self.work_dir.iterdir()), [])

        existing = self.work_dir / "existing.json"
        existing.write_text("ORIGINAL", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            with new_output_path(existing, ".pad-output-", "practice.json") as staged:
                staged.write_text("NEW", encoding="utf-8")
        self.assertEqual(existing.read_text(encoding="utf-8"), "ORIGINAL")


if __name__ == "__main__":
    unittest.main()
