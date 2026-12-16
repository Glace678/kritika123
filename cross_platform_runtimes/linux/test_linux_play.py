# 【模块职责】验证 Linux 兼容性选择的边界，不启动游戏、加载器、音频服务或读取用户资料。
# 【上游入口与下游输出】独立 unittest 进程，使用测试中构造的工具输出片段和私有临时目录。
# 【线程模型与不变量】顺序执行；不以合成驱动输出冒充硬件支持或游戏启动。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留多卡、版本、回退和目录拒绝场景；实机验收另做。

from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
import json
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_host as host
import linux_play as launch


def probe(name, inputs):
    run = subprocess.run([sys.executable, "-IB", str(Path(__file__).resolve()), name],
                         env={**inputs, "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                         text=True, capture_output=True, check=True, timeout=10)
    return json.loads(run.stdout)


def child_snapshot():
    native = launch.environment("wine", options(), "dxvk", "local")
    proton = launch.environment("proton", options(), "dxvk", "local")
    gl = launch.environment("proton", options(), "wined3d", "local")
    selected = {"WINEPREFIX", "WINEDLLOVERRIDES", "PROTON_USE_WINED3D", "PYTHONPATH"}
    parts = [{k: v for k, v in values.items() if k in selected} for values in (native, proton, gl)]
    return parts + [os.environ.get("WINEPREFIX") == "old"]


def options(mode="auto", pin=None):
    return SimpleNamespace(renderer=mode, dxvk_sha256=pin, new_state=Path("/example/fresh"),
                           steam=Path("/example/steam"))


def surface(vk, gl):
    return host.Host("X11", True, vk, gl, "pipewire-pulse", 48000)


DESKTOP = (
    "direct rendering: Yes\nOpenGL renderer string: hardware test board\n"
    "OpenGL version string: 3.3 (Compatibility Profile) Mesa\n"
)
DEVICE = "GPU0:\n  apiVersion = 1.3.201\n  deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n"


class LinuxRules(unittest.TestCase):
    def test_opengl(self):
        self.assertTrue(host.opengl(DESKTOP))
        for before, after in [("Yes", "No"), ("3.3", "3.2"), ("hardware", "llvmpipe")]:
            self.assertFalse(host.opengl(DESKTOP.replace(before, after)))
        self.assertFalse(host.opengl(DESKTOP.replace("OpenGL version", "OpenGL core profile version")))
        self.assertTrue(host.opengl(DESKTOP.replace("3.3", "4.6")))

    def test_two_adapters_cannot_be_spliced(self):
        old_gpu = DEVICE.replace("1.3.", "1.2.")
        software = DEVICE.replace("GPU0", "GPU1").replace("DISCRETE_GPU", "CPU")
        self.assertFalse(host.vulkan("Vulkan Instance Version: 1.4.0\n" + old_gpu + software))
        self.assertTrue(host.vulkan(software + DEVICE))
        self.assertTrue(host.vulkan(DEVICE.replace("DISCRETE", "INTEGRATED")))
        self.assertFalse(host.vulkan(""))

    def test_audio(self):
        fields = "Server Name: PulseAudio (on PipeWire 1.4.2)\nDefault Sample Specification: s16le 2ch 48000Hz\n"
        self.assertEqual(host.pulse(fields), ("pipewire-pulse", 48000))
        legacy = fields.replace(" (on PipeWire 1.4.2)", "").replace("48000", "44100")
        self.assertEqual(host.pulse(legacy), ("pulseaudio", 44100))
        self.assertEqual(host.pulse("Server Name: pulseaudio"), ("unconfirmed", 0))

    def test_display(self):
        cases = [({}, "none"), ({"DISPLAY": "remote:6"}, "none"), ({"DISPLAY": ":0.0"}, "X11"),
                 ({"WAYLAND_DISPLAY": "wayland-0"}, "Wayland"),
                 ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":1"}, "Wayland and X11")]
        for sample, kind in cases:
            self.assertEqual(probe("--child-display", sample), kind)

    def test_no_unrequested_fallback(self):
        with self.assertRaisesRegex(ValueError, "DXVK"):
            launch.rendering("proton", options("dxvk"), surface(False, True))
        with self.assertRaisesRegex(ValueError, "neither"):
            launch.rendering("proton", options("wined3d"), surface(True, False))
        with self.assertRaises(ValueError):
            launch.rendering("wine", options(), surface(True, False))

    def test_selection(self):
        both = surface(True, True)
        self.assertEqual(launch.rendering("wine", options(), both), "wined3d")
        self.assertEqual(launch.rendering("wine", options(pin="a" * 64), both), "dxvk")
        self.assertEqual(launch.rendering("proton", options(), both), "dxvk")
        self.assertEqual(launch.rendering("proton", options(), surface(False, True)), "wined3d")

    def test_command_environment_is_separate(self):
        elevated = {"WINEPREFIX": "old", "PROTON_USE_WINED3D": "yes", "PYTHONPATH": "unrelated"}
        native, proton, gl, preserved = probe("--child-plan", elevated)
        self.assertEqual(native["WINEPREFIX"], "/example/fresh")
        self.assertEqual(native["WINEDLLOVERRIDES"], "d3d9=n")
        self.assertNotIn("WINEPREFIX", proton)
        self.assertNotIn("PROTON_USE_WINED3D", proton)
        self.assertEqual(gl["PROTON_USE_WINED3D"], "1")
        self.assertNotIn("PYTHONPATH", gl)
        self.assertTrue(preserved)

    def test_fresh_workspace_only(self):
        with tempfile.TemporaryDirectory() as root:
            parent = Path(root).resolve()
            game = parent / "kritika_test"
            game.mkdir(mode=0o700)
            fresh = parent / "new copy"
            launch.new_state(fresh, game)
            self.assertFalse(fresh.exists())
            for blocked in [game / "new", game, parent]:
                with self.assertRaises(ValueError):
                    launch.new_state(blocked, game)
            fresh.symlink_to(parent / "unknown")
            with self.assertRaises(ValueError):
                launch.new_state(fresh, game)

    def test_unconfirmed_input_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            first = Path(root) / "a"
            first.write_bytes(b"abcdef")
            first.chmod(0o600)
            with self.assertRaises(ValueError):
                launch.verify_x86(first, False)
            with self.assertRaises(ValueError):
                launch.verify_hash(first, "0" * 64)
            os.link(first, first.parent / "second")
            with self.assertRaises(ValueError):
                launch.checked(first.parent, "a")


if __name__ == "__main__":
    if sys.argv[1:] == ["--child-display"]:
        print(json.dumps(host.display_kind()))
    elif sys.argv[1:] == ["--child-plan"] and os.environ.get("WINEPREFIX") == "old":
        print(json.dumps(child_snapshot(), sort_keys=True))
    else:
        unittest.main()
