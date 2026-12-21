"""【模块职责】验证 macOS 2015-2026 双架构兼容启动规划器（Intel 旧版与 Apple Silicon Metal/MoltenVK）。
【上游入口与下游输出】直接导入 macos_host.py 执行隔离单元测试，不依赖真实 macOS 宿主机。
【线程模型与不变量】纯内存测试，零磁盘副作用。
【安全修改指南（供人类与轻量 AI 阅读）】修改 macos_host.py 后必须同步验证全部断言通过。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import macos_host


class MacosHostPlanTest(unittest.TestCase):
    def test_apple_silicon_2020_to_2026_plan(self):
        plan = macos_host.build_launch_plan(
            arch="arm64",
            macos_major=15,
            game_root=Path("/Users/demo/Kritika"),
            prefix=Path("/Users/demo/.kritika-prefix"),
            runner_override="/opt/homebrew/bin/wine64",
        )
        self.assertEqual(plan["arch"], "arm64")
        self.assertTrue(plan["rosetta_required"])
        self.assertEqual(plan["graphics_backend"], "DXVK+MoltenVK(Metal)")
        self.assertEqual(plan["command"][:2], ["arch", "-x86_64"])
        self.assertEqual(plan["env"]["MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS"], "1")
        self.assertEqual(plan["env"]["KRITIKA_MACOS_HIDPI"], "1")

    def test_intel_legacy_2015_macos_10_plan(self):
        plan = macos_host.build_launch_plan(
            arch="x86_64",
            macos_major=10,
            game_root=Path("/Users/demo/Kritika"),
            prefix=Path("/Users/demo/.kritika-prefix"),
            runner_override="/usr/local/bin/wine",
        )
        self.assertEqual(plan["arch"], "x86_64")
        self.assertFalse(plan["rosetta_required"])
        self.assertEqual(plan["graphics_backend"], "WineD3D(OpenGL-Legacy-2015)")
        self.assertEqual(plan["command"][0], "/usr/local/bin/wine")
        self.assertEqual(plan["env"]["MVK_CONFIG_USE_METAL_ARGUMENT_BUFFERS"], "0")

    def test_rejects_invalid_macos_version(self):
        with self.assertRaises(ValueError):
            macos_host.build_launch_plan("x86_64", 9, Path("/tmp/g"), Path("/tmp/p"))


if __name__ == "__main__":
    unittest.main()
