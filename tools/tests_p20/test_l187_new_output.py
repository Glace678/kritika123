"""【模块职责】验证 new_output_path 与 atomic_write_text 的前置校验、fsync 落盘与确定性 UTF-8/LF 原子写契约。
【上游入口与下游输出】直接调用 tools/common/new_output.py 公开接口，在隔离临时目录核对字节、符号链接与异常清理。
【线程模型与不变量】所有用例仅操作独立临时目录，不触碰仓库真实资产；异常后不残留目标半截文件或临时目录。
【安全修改指南】用 pytest 或 unittest 运行本文件；不得削弱符号链接拦截、fsync 调用顺序或无 BOM/LF 断言。
"""
import errno
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import new_output
from common.new_output import atomic_write_text, new_output_path


class NewOutputPathTest(unittest.TestCase):
    def test_dangling_symlink_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "dangling.json"
            os.symlink(root / "nonexistent.json", target)
            entered = False
            with self.assertRaises((ValueError, FileExistsError)):
                with new_output_path(target, ".tmp-test-", "out.json") as staged:
                    entered = True
                    staged.write_text("should-not-run", encoding="utf-8")
            self.assertFalse(entered)
            self.assertEqual([p.name for p in root.iterdir()], ["dangling.json"])

    def test_existing_file_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "existing.json"
            target.write_text("original", encoding="utf-8")
            entered = False
            with self.assertRaises(FileExistsError):
                with new_output_path(target, ".tmp-test-", "out.json") as staged:
                    entered = True
                    staged.write_text("new", encoding="utf-8")
            self.assertFalse(entered)
            self.assertEqual(target.read_text(encoding="utf-8"), "original")
            self.assertEqual([p.name for p in root.iterdir()], ["existing.json"])

    def test_fsync_called_before_publish_and_cleans_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "report.bin"
            events = []
            real_fsync = os.fsync
            real_link = os.link

            def tracked_fsync(fd):
                events.append("fsync")
                return real_fsync(fd)

            def tracked_link(src, dst):
                events.append("link")
                return real_link(src, dst)

            with patch.object(new_output.os, "fsync", side_effect=tracked_fsync), \
                 patch.object(new_output.os, "link", side_effect=tracked_link):
                with new_output_path(target, ".tmp-test-", "asset.bin") as staged:
                    staged.write_bytes(b"payload-bytes")

            self.assertEqual(target.read_bytes(), b"payload-bytes")
            self.assertIn("fsync", events)
            self.assertIn("link", events)
            self.assertLess(events.index("fsync"), events.index("link"))
            self.assertEqual([p.name for p in root.iterdir()], ["report.bin"])

    def test_missing_staged_file_raises_file_not_found_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "missing.json"
            with self.assertRaises(FileNotFoundError):
                with new_output_path(target, ".tmp-test-", "out.json"):
                    pass
            self.assertFalse(target.exists())
            self.assertEqual(list(root.iterdir()), [])

    def test_staged_symlink_rejected_before_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "real.txt"
            source.write_text("ok", encoding="utf-8")
            target = root / "linked.txt"
            with self.assertRaises(ValueError):
                with new_output_path(target, ".tmp-test-", "out.txt") as staged:
                    os.symlink(source, staged)
            self.assertFalse(target.exists())
            self.assertEqual([p.name for p in root.iterdir()], ["real.txt"])

    def test_exception_in_body_leaves_no_target_or_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "aborted.json"
            with self.assertRaisesRegex(RuntimeError, "boom"):
                with new_output_path(target, ".tmp-test-", "out.json") as staged:
                    staged.write_text("partial", encoding="utf-8")
                    raise RuntimeError("boom")
            self.assertFalse(target.exists())
            self.assertEqual(list(root.iterdir()), [])

    def test_directory_fsync_skips_when_o_directory_missing_or_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_no_flag = root / "no-flag.txt"
            with patch.object(new_output.os, "O_DIRECTORY", None, create=True):
                with new_output_path(target_no_flag, ".tmp-test-", "a.txt") as staged:
                    staged.write_text("ok", encoding="utf-8")
            self.assertEqual(target_no_flag.read_text(encoding="utf-8"), "ok")

            target_einval = root / "einval.txt"
            real_fsync = os.fsync
            calls = {"count": 0}

            def fsync_dir_einval(fd):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise OSError(errno.EINVAL, "directory fsync unsupported")
                return real_fsync(fd)

            with patch.object(new_output.os, "fsync", side_effect=fsync_dir_einval):
                with new_output_path(target_einval, ".tmp-test-", "b.txt") as staged:
                    staged.write_text("ok2", encoding="utf-8")
            self.assertEqual(target_einval.read_text(encoding="utf-8"), "ok2")


class AtomicWriteTextTest(unittest.TestCase):
    def test_strips_bom_normalizes_crlf_and_cr_to_lf_and_fsyncs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "report.txt"
            events = []
            real_fsync = os.fsync

            def tracked_fsync(fd):
                events.append(fd)
                return real_fsync(fd)

            with patch.object(new_output.os, "fsync", side_effect=tracked_fsync):
                result = atomic_write_text(target, "\ufeff第一行\r\n第二行\r第三行\n")

            self.assertEqual(result, target)
            raw = target.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r", raw)
            self.assertEqual(raw, "第一行\n第二行\n第三行\n".encode("utf-8"))
            self.assertGreaterEqual(len(events), 1)
            self.assertEqual([p.name for p in root.iterdir()], ["report.txt"])

    def test_rejects_non_str_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bad.txt"
            with self.assertRaises(TypeError):
                atomic_write_text(target, b"bytes-not-allowed")
            self.assertFalse(target.exists())

    def test_overwrite_false_refuses_existing_and_overwrite_true_replaces_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "state.json"
            atomic_write_text(target, "v1\r\n")
            with self.assertRaises(FileExistsError):
                atomic_write_text(target, "v2\r\n", overwrite=False)
            self.assertEqual(target.read_bytes(), b"v1\n")

            atomic_write_text(target, "\ufeffv2\r\nline2\r", overwrite=True)
            self.assertEqual(target.read_bytes(), b"v2\nline2\n")
            self.assertEqual([p.name for p in root.iterdir()], ["state.json"])

    def test_overwrite_true_preserves_original_on_mid_write_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "report.json"
            atomic_write_text(target, "intact-v1\n")

            with patch.object(new_output.os, "fsync", side_effect=OSError(errno.EIO, "disk fault")):
                with self.assertRaises(OSError):
                    atomic_write_text(target, "corrupted-v2\n", overwrite=True)

            self.assertEqual(target.read_bytes(), b"intact-v1\n")
            self.assertEqual([p.name for p in root.iterdir()], ["report.json"])

    def test_rejects_dangling_symlink_even_with_overwrite_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "link.txt"
            os.symlink(root / "missing.txt", target)
            with self.assertRaises(ValueError):
                atomic_write_text(target, "hello", overwrite=True)
            self.assertEqual([p.name for p in root.iterdir()], ["link.txt"])

    def test_base_dir_blocks_traversal_and_symlink_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp)
            base = outer / "sandbox"
            base.mkdir()
            outside = outer / "outside"
            outside.mkdir()
            escape_link = base / "escape"
            os.symlink(outside, escape_link)

            with self.assertRaises(ValueError):
                atomic_write_text(base / ".." / "escape.txt", "nope", base_dir=base)
            with self.assertRaises(ValueError):
                atomic_write_text(escape_link / "escape.txt", "nope", base_dir=base)

            nested = atomic_write_text("nested/ok.txt", "safe\r\n", base_dir=base)
            self.assertEqual(nested.read_bytes(), b"safe\n")
            self.assertEqual(nested.resolve(), (base / "nested" / "ok.txt").resolve())


if __name__ == "__main__":
    unittest.main()
