# 【模块职责】验证普通视觉包交换中断后的原字节恢复和手动修改保护。
# 【上下游】调用已存在的 emit/switch；模拟写入失败，仅操作独立临时自有资源。
# 【不变量】未改文件完整恢复，后来编辑保持不覆盖，失败异常仍可由调用方查看。
# 【复核】应用/还原各三种真实文件传输路径；普通本机测试不代表原商业客户端。
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import p6_assets as assets


class Interruption:
    def __init__(self, native, targets, edited, mode):
        self.native = native
        self.first, self.second, self.third = targets
        self.edited = edited
        self.mode = mode
        self.armed = True

    def __call__(self, path, data):
        if self.armed and path == self.third and self.mode != "prewrite_edit":
            self.armed = False
            if self.mode == "later_edit":
                self.native(self.first, self.edited)
            raise OSError("ordinary transfer interrupted")
        self.native(path, data)
        if self.armed and path == self.first and self.mode == "prewrite_edit":
            self.armed = False
            self.native(self.second, self.edited)


class P6TransferInterruptions(unittest.TestCase):
    @staticmethod
    def authored():
        return {
            f"AppleMain/Shaders/Owned/{index}.fx": (
                f"// owned visual {index}\n".encode(),
                f"// own new visual {index}\n".encode(),
            )
            for index in range(3)
        }

    @staticmethod
    def install(base, changes, restore):
        root = base / "source"
        root.mkdir()
        for name, (before, _) in changes.items():
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(before)
        bundle, backup = base / "bundle", base / "backup"
        assets.emit(bundle, changes, {"preset": "owned-transfer-test"})
        if restore:
            assets.switch(root, bundle, backup)
        return root, bundle, backup

    def verify_case(self, changes, mode, restore):
        with tempfile.TemporaryDirectory() as folder:
            root, bundle, backup = self.install(Path(folder), changes, restore)
            names = sorted(changes)
            targets = [root / name for name in names]
            before = {target: target.read_bytes() for target in targets}
            edited_target = targets[0] if mode == "later_edit" else targets[1]
            edited = before[edited_target] + b"\n// later local edit\n"
            interrupt = Interruption(assets.atomic_write, targets, edited, mode)
            failure_type = ValueError if mode == "prewrite_edit" else OSError
            with patch.object(assets, "atomic_write", interrupt):
                with self.assertRaises(failure_type) as error:
                    assets.switch(root, bundle, backup, restore)
            if mode != "plain":
                before[edited_target] = edited
            for target, content in before.items():
                self.assertEqual(target.read_bytes(), content, "ordinary transfer lost local file: " + target.name)
            if mode == "later_edit":
                self.assertTrue(any("Rollback preserved later local edit" in note
                                    for note in error.exception.__notes__))
            self.assertFalse((backup.parent / (backup.name + ".lock")).exists())

    def test_failed_apply_restores_unedited_files(self):
        self.verify_case(self.authored(), "plain", False)

    def test_failed_restore_restores_unedited_files(self):
        self.verify_case(self.authored(), "plain", True)

    def test_failed_apply_preserves_later_edit(self):
        self.verify_case(self.authored(), "later_edit", False)

    def test_failed_restore_preserves_later_edit(self):
        self.verify_case(self.authored(), "later_edit", True)

    def test_apply_refuses_later_intent(self):
        self.verify_case(self.authored(), "prewrite_edit", False)

    def test_restore_refuses_later_intent(self):
        self.verify_case(self.authored(), "prewrite_edit", True)
