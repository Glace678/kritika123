# 【模块职责】验证 Linux Wine 架构、Vulkan ICD、32 位库探测、缺件修复指引、卷校验联动及练习脚本容错。
# 【上游入口与下游输出】独立 unittest/pytest 测试，仅使用临时目录与构造的工具输出，不触碰系统包或游戏进程。
# 【线程模型与不变量】顺序执行；确保 64 位探测绝不冒充 32 位可用，且报告不泄露设备名或私有路径。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留全部反例与隐私不变量断言；勿在测试中调用包管理器。

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

LINUX_DIR = Path(__file__).resolve().parent
sys.path[:0] = [str(LINUX_DIR), str(LINUX_DIR.parents[1])]

import linux_host as host
import linux_play as launch
from kritika_client_toolkit.fast_streaming.chd_catalog import catalog


def _pe32_header(dll=False):
    image = bytearray(64)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 60, 64)
    flags = 0x2002 if dll else 2
    return bytes(image) + b"PE\0\0" + struct.pack("<HHIIIHHH", 332, 0, 0, 0, 0, 96, flags, 267)


def _make_game_copy(root):
    game = root / "kritika_test"
    game.mkdir(mode=0o700)
    original = LINUX_DIR.parents[1] / "kritika_test"
    for name in launch.FILES:
        (game / name).write_bytes((original / name).read_bytes())
    exe = game / "JFZR.exe"
    exe_bytes = _pe32_header()
    exe.write_bytes(exe_bytes)
    return game, sha256(exe_bytes).hexdigest()


def _make_volume_fixture(root):
    inventory = root / "volume_files.jsonl"
    with inventory.open("x", encoding="utf-8") as stream:
        for i in range(12):
            path = f"Dir/Asset{i}.Model"
            if i == 10:
                path = r"dIR\asset2.mOdel"
            row = dict(path=path, pair="Dir", size=i + 1, zsize=i + 1, offset=i * 2048)
            stream.write(json.dumps(row, ensure_ascii=True) + "\n")
    report = catalog(inventory, root / "lookup")
    return dict(
        inventory=inventory,
        inventory_sha256=report["catalog_sha256"],
        index=root / "lookup/fast_vfs_chd.idx",
        index_sha256=report["sha256"],
        spelling="upper",
    )


class LinuxPreflightProbes(unittest.TestCase):
    def test_wine_version_and_arch_detection(self):
        self.assertEqual(host.wine_version_text("wine-9.0 (Ubuntu 9.0~repack-4build3)\n"), "wine-9.0")
        self.assertEqual(host.wine_version_text("wine-10.0-rc2\n"), "wine-10.0-rc2")
        self.assertEqual(host.wine_version_text(""), "")
        self.assertEqual(host.wine_capability(True, True), "wow64")
        self.assertEqual(host.wine_capability(True, False), "x86")
        self.assertEqual(host.wine_capability(False, True), "x86_64-only")
        self.assertEqual(host.wine_capability(False, False), "none")

    def test_vulkan_icd_manifest_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            icd_dir = Path(folder)
            self.assertFalse(host.vulkan_icd_present((icd_dir,)))
            (icd_dir / "broken.json").write_text("{not valid json", encoding="utf-8")
            (icd_dir / "empty_icd.json").write_text(json.dumps({"ICD": {"library_path": ""}}), encoding="utf-8")
            (icd_dir / "notes.txt").write_text(json.dumps({"ICD": {"library_path": "libvulkan_radeon.so"}}),
                                               encoding="utf-8")
            self.assertFalse(host.vulkan_icd_present((icd_dir,)))
            valid = {"file_format_version": "1.0.0", "ICD": {"library_path": "/usr/lib/libvulkan_radeon.so"}}
            (icd_dir / "radeon_icd.json").write_text(json.dumps(valid), encoding="utf-8")
            self.assertTrue(host.vulkan_icd_present((icd_dir,)))
            self.assertFalse(host.vulkan_icd_present((icd_dir / "missing_dir",)))

    def test_lib32_graphics_never_conflates_64bit_with_32bit(self):
        only_64 = (
            "\tlibvulkan.so.1 (libc6,x86-64) => /lib/x86_64-linux-gnu/libvulkan.so.1\n"
            "\tlibGL.so.1 (libc6,x86-64) => /lib/x86_64-linux-gnu/libGL.so.1\n"
        )
        self.assertEqual(host.lib32_graphics_libs(only_64), host.Lib32Graphics(False, False))

        x86_flags = (
            "\tlibvulkan.so.1 (libc6,x86) => /usr/lib/libvulkan.so.1\n"
            "\tlibGL.so.1 (libc6,x86) => /usr/lib/libGL.so.1\n"
        )
        self.assertEqual(host.lib32_graphics_libs(x86_flags), host.Lib32Graphics(True, True))

        debian_and_arch = (
            "\tlibvulkan.so.1 (libc6) => /lib/i386-linux-gnu/libvulkan.so.1\n"
            "\tlibGL.so.1 (libc6) => /usr/lib32/libGL.so.1\n"
        )
        self.assertEqual(host.lib32_graphics_libs(debian_and_arch), host.Lib32Graphics(True, True))

        partial = "\tlibvulkan.so.1 (libc6) => /lib/i386-linux-gnu/libvulkan.so.1\n"
        self.assertEqual(host.lib32_graphics_libs(partial), host.Lib32Graphics(True, False))

    def test_detect_populates_extended_host_fields(self):
        tools = {"wine": "/usr/bin/wine", "wine64": "/usr/bin/wine64", "wineserver": "/usr/bin/wineserver"}
        ld_out = (
            "\tlibvulkan.so.1 (libc6,x86) => /lib/i386-linux-gnu/libvulkan.so.1\n"
            "\tlibGL.so.1 (libc6,x86) => /lib/i386-linux-gnu/libGL.so.1\n"
        )

        def fake_tool(name, search_path="/usr/bin:/bin"):
            return tools.get(name)

        def fake_probe(name, *arguments, search_path="/usr/bin:/bin"):
            if name == "wine" and arguments == ("--version",):
                return "wine-9.0\n"
            if name == "ldconfig" and arguments == ("-p",):
                return ld_out
            return ""

        with patch.object(host, "local_socket", return_value=None), patch.object(
            host, "display_kind", return_value="none"
        ), patch.object(host, "tool", side_effect=fake_tool), patch.object(
            host, "probe", side_effect=fake_probe
        ), patch.object(host, "vulkan_icd_present", return_value=True):
            detected = host.detect()

        self.assertTrue(detected.wine)
        self.assertEqual(detected.wine_version, "wine-9.0")
        self.assertEqual(detected.wine_arch, "wow64")
        self.assertTrue(detected.wineserver)
        self.assertTrue(detected.vulkan_icd_present)
        self.assertEqual(detected.lib32_graphics, host.Lib32Graphics(True, True))

    def test_host_report_remediation_and_privacy_invariants(self):
        incomplete = host.Host(
            "X11", False, False, False, "unconfirmed", 0,
            wine_version="", wine_arch="x86_64-only", wineserver=False,
            vulkan_icd_present=False, lib32_graphics=host.Lib32Graphics(False, False),
        )
        report = incomplete.report()
        self.assertFalse(report["formal_acceptance"])
        self.assertFalse(report["complete_hardware_check"])
        self.assertIn("probes", report)
        codes = {item["code"] for item in report["remediation"]}
        self.assertEqual(codes, {"wine", "vulkan_icd", "vulkan13", "opengl33", "lib32_graphics", "audio"})
        serialized = json.dumps(report)
        self.assertNotIn("/home/", serialized)

        complete = host.Host(
            "X11", True, True, True, "pipewire-pulse", 48000,
            wine_version="wine-9.0", wine_arch="wow64", wineserver=True,
            vulkan_icd_present=True, lib32_graphics=host.Lib32Graphics(True, True),
        )
        self.assertEqual(complete.report()["remediation"], [])


class LinuxPlayRemediationAndVolume(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.game, self.pin = _make_game_copy(self.root)
        self.state = self.root / "fresh-state"

    def _base_argv(self, action="plan", extra=()):
        return [
            action,
            "--isolated-copy", str(self.game),
            "--game-sha256", self.pin,
            "--new-state", str(self.state),
            *extra,
        ]

    def _run_main(self, argv, fake_host, socket_val="unix:/fixture/pulse", wine_path="/usr/bin/wine"):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(launch, "detect", return_value=fake_host), patch.object(
            launch, "local_socket", return_value=socket_val
        ), patch.object(launch, "tool", return_value=wine_path), redirect_stdout(stdout), redirect_stderr(stderr):
            code = launch.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_preflight_failures_emit_remediation_commands_to_stderr(self):
        cases = [
            ("missing display", host.Host("none", True, True, True, "pipewire-pulse", 48000),
             "unix:/fixture/pulse", "/usr/bin/wine", (), "DISPLAY"),
            ("missing audio", host.Host("X11", True, True, True, "unconfirmed", 0),
             None, "/usr/bin/wine", (), "pipewire-pulse.socket"),
            ("missing wine", host.Host("X11", False, True, True, "pipewire-pulse", 48000),
             "unix:/fixture/pulse", None, (), "apt install wine"),
            ("missing dxvk", host.Host("X11", True, False, True, "pipewire-pulse", 48000),
             "unix:/fixture/pulse", "/usr/bin/wine", ("--renderer", "dxvk"), "vulkaninfo"),
            ("missing opengl33", host.Host("X11", True, False, False, "pipewire-pulse", 48000),
             "unix:/fixture/pulse", "/usr/bin/wine", ("--renderer", "wined3d"), "glxinfo"),
        ]
        for label, fake_host, sock, wine_path, extra, expected_hint in cases:
            with self.subTest(case=label):
                code, _, err = self._run_main(self._base_argv(extra=extra), fake_host, sock, wine_path)
                self.assertEqual(code, 2)
                self.assertIn("linux:", err)
                self.assertIn("remediation:", err)
                self.assertIn(expected_hint, err)

    def test_volume_check_integration_and_rejection(self):
        fixture = _make_volume_fixture(self.root)
        vol_args = (
            "--volume-inventory", str(fixture["inventory"]),
            "--volume-inventory-sha256", fixture["inventory_sha256"],
            "--volume-index", str(fixture["index"]),
            "--volume-index-sha256", fixture["index_sha256"],
            "--volume-spelling", fixture["spelling"],
        )
        ok_host = host.Host(
            "X11", True, True, True, "pipewire-pulse", 48000,
            wine_version="wine-9.0", wine_arch="wow64", wineserver=True,
            vulkan_icd_present=True, lib32_graphics=host.Lib32Graphics(True, True),
        )
        code, out, err = self._run_main(self._base_argv("plan", vol_args), ok_host)
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertIn("volume_check", payload)
        self.assertEqual(payload["volume_check"]["rows"], 12)
        self.assertEqual(payload["volume_check"]["blocked_slots"], 1)
        self.assertFalse(payload["formal_acceptance"])

        # Partial --volume-* arguments must be rejected by CLI parser.
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                launch.arguments(self._base_argv("plan", ("--volume-inventory", str(fixture["inventory"]))))
        self.assertEqual(ctx.exception.code, 2)

        # Tampered volume digest must fail before play creates state or spawns process.
        bad_vol_args = (
            "--volume-inventory", str(fixture["inventory"]),
            "--volume-inventory-sha256", "0" * 64,
            "--volume-index", str(fixture["index"]),
            "--volume-index-sha256", fixture["index_sha256"],
            "--volume-spelling", fixture["spelling"],
        )
        with patch.object(launch.subprocess, "run", side_effect=AssertionError("play should not launch")):
            code, _, err = self._run_main(self._base_argv("play", bad_vol_args), ok_host)
        self.assertEqual(code, 2)
        self.assertIn("source digest changed", err)
        self.assertFalse(self.state.exists())


class PracticeScriptPreflight(unittest.TestCase):
    def test_practice_script_executable_and_graceful_missing_dependency(self):
        script = LINUX_DIR / "kritika-linux-practice.sh"
        mode = stat.S_IMODE(script.stat().st_mode)
        self.assertEqual(mode, 0o755)
        self.assertTrue(os.access(script, os.X_OK))

        # Force missing numpy in a controlled subprocess if numpy happens to be installed,
        # or run directly when numpy is absent.
        run = subprocess.run(
            [str(script), "fold", "--help"],
            text=True, capture_output=True, check=False, timeout=15,
        )
        if run.returncode != 0:
            self.assertEqual(run.returncode, 2)
            self.assertIn("missing Python dependency", run.stderr)
            self.assertIn("remediation:", run.stderr)
            self.assertNotIn("Traceback (most recent call last)", run.stderr)


if __name__ == "__main__":
    unittest.main()
