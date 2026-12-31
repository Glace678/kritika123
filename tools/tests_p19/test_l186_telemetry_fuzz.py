# 【职责】对 ReadyPort 端口/回环地址校验与 fresh_output 七个保留输出路径做 10 组边界 Fuzz。
# 【上下游】直接调用 tools/p18_perf_operator_browser.py 的 ReadyPort 与 tools/p18_perf_browser.py 的 fresh_output。
# 【不变量】纯标准库即可运行，不修改业务源码、不启浏览器进程、不向仓库目录写入临时文件。
# 【复核】python3 -m unittest -v tools/tests_p19/test_l186_telemetry_fuzz.py，10 组用例须全绿。
import io
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest

TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from p18_perf_operator_browser import ReadyPort


def _load_fresh_output():
    try:
        import p18_perf_browser as browser_module
    except ModuleNotFoundError as exc:
        if exc.name not in ("playwright", "playwright.sync_api"):
            raise
        stub_root = types.ModuleType("playwright")
        stub_sync = types.ModuleType("playwright.sync_api")
        stub_sync.sync_playwright = None
        stub_root.sync_api = stub_sync
        sys.modules["playwright"] = stub_root
        sys.modules["playwright.sync_api"] = stub_sync
        import p18_perf_browser as browser_module
    return browser_module.fresh_output


fresh_output = _load_fresh_output()

WORKSHOP_PATTERN = r"Open http://127[.]0[.]0[.]1:([0-9]{1,5})(?:\s|/|$)"
OPERATOR_PATTERN = r"^P26_LOCAL_BROWSER ([0-9]{1,5})(?:\s|$)"
RESERVED_OUTPUTS = (
    "browser.json",
    "browser.json.partial",
    "practice-ui-before-operator.json",
    "practice-ui-before-operator.json.partial",
    "operator-report.json",
    "operator-report.csv",
    "telemetry-hud.png",
)


class _DecodeErrorStream:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        return self

    def __next__(self):
        raise UnicodeDecodeError("utf-8", b"\xff\xfe", 0, 1, "invalid start byte")


class _BlockingStream:
    def __init__(self):
        self.release = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        self.release.wait(timeout=2.0)
        return iter(())


class ReadyPortFuzzTest(unittest.TestCase):
    def _assert_rejected(self, text, pattern, label="fuzz-child"):
        ready = ReadyPort(io.StringIO(text), pattern, label)
        with self.assertRaises(RuntimeError) as ctx:
            ready.wait(1.0)
        self.assertIn("ended before local readiness", str(ctx.exception))
        ready.joined()

    def _assert_accepted(self, text, pattern, expected_port, label="fuzz-child"):
        ready = ReadyPort(io.StringIO(text), pattern, label)
        self.assertEqual(ready.wait(1.0), expected_port)
        ready.joined()

    def test_ready_port_rejects_invalid_port_bounds(self):
        invalid_ports = ("0", "-1", "65536", "99999", "00000", "655360")
        for port in invalid_ports:
            self._assert_rejected(f"Open http://127.0.0.1:{port}\n", WORKSHOP_PATTERN)
            self._assert_rejected(f"P26_LOCAL_BROWSER {port}\n", OPERATOR_PATTERN)

    def test_ready_port_accepts_valid_boundary_ports(self):
        cases = (
            ("Open http://127.0.0.1:1\n", WORKSHOP_PATTERN, 1),
            ("Open http://127.0.0.1:1/zenith\n", WORKSHOP_PATTERN, 1),
            ("Open http://127.0.0.1:65535\n", WORKSHOP_PATTERN, 65535),
            ("Open http://127.0.0.1:65535 ok\n", WORKSHOP_PATTERN, 65535),
            ("P26_LOCAL_BROWSER 1\n", OPERATOR_PATTERN, 1),
            ("P26_LOCAL_BROWSER 65535 ready\n", OPERATOR_PATTERN, 65535),
        )
        for line, pattern, expected in cases:
            self._assert_accepted(line, pattern, expected)

    def test_ready_port_rejects_non_loopback_hosts(self):
        non_loopback = (
            "Open http://0.0.0.0:8080\n",
            "Open http://192.168.1.10:8080\n",
            "Open http://10.0.0.1:8080\n",
            "Open http://localhost:8080\n",
            "Open http://[::1]:8080\n",
            "Open http://127.0.0.2:8080\n",
            "Open http://127.0.0.10:8080\n",
            "Open https://127.0.0.1:8080\n",
            "Open http://127x0x0x1:8080\n",
        )
        for line in non_loopback:
            self._assert_rejected(line, WORKSHOP_PATTERN)

    def test_ready_port_rejects_empty_truncated_and_garbled_lines(self):
        malformed = (
            ("", WORKSHOP_PATTERN),
            ("\n\r\n   \t\n", WORKSHOP_PATTERN),
            ("Open http://127.0.0.1:\n", WORKSHOP_PATTERN),
            ("Open http://127.0.0.1:80a\n", WORKSHOP_PATTERN),
            ("Open http://127.0.0.1:8080extra\n", WORKSHOP_PATTERN),
            ("???\x00\x01garbled-noise-line\n", WORKSHOP_PATTERN),
            ("P26_LOCAL_BROWSER \n", OPERATOR_PATTERN),
            ("P26_LOCAL_BROWSER abc\n", OPERATOR_PATTERN),
            ("prefix P26_LOCAL_BROWSER 8080\n", OPERATOR_PATTERN),
            ("P26_LOCAL_BROWSER 8080extra\n", OPERATOR_PATTERN),
        )
        for payload, pattern in malformed:
            self._assert_rejected(payload, pattern)

    def test_ready_port_multiline_race_and_drain(self):
        lines = [
            "",
            "booting workshop...",
            "Open http://0.0.0.0:8080",
            "Open http://192.168.1.10:8080",
            "Open http://127.0.0.1:0",
            "Open http://127.0.0.1:-1",
            "Open http://127.0.0.1:65536",
            "Open http://127.0.0.1:99999",
            "garbled \x00\x02 line",
            "Open http://127.0.0.1:65535/zenith",
            "Open http://127.0.0.1:12345",
        ]
        lines.extend(f"trailing-log-{idx}" for idx in range(500))
        payload = "\n".join(lines) + "\n"
        self._assert_accepted(payload, WORKSHOP_PATTERN, 65535)

    def test_ready_port_unicode_error_and_timeout(self):
        decode_ready = ReadyPort(_DecodeErrorStream(), WORKSHOP_PATTERN, "bad-utf8")
        with self.assertRaises(UnicodeError):
            decode_ready.wait(1.0)
        decode_ready.joined()

        stream = _BlockingStream()
        stalled = ReadyPort(stream, WORKSHOP_PATTERN, "stalled-child")
        try:
            with self.assertRaises(RuntimeError) as ctx:
                stalled.wait(0.05)
            self.assertIn("timed out before local readiness", str(ctx.exception))
        finally:
            stream.release.set()
            stalled.joined()


class FreshOutputFuzzTest(unittest.TestCase):
    def _assert_reserved_blocked(self, folder, name):
        with self.assertRaises(FileExistsError) as ctx:
            with fresh_output(folder):
                self.fail(f"fresh_output should have blocked {name}")
        self.assertIn(name, str(ctx.exception))
        self.assertFalse((folder / ".p18-perf-active").exists())

    def test_fresh_output_blocks_all_seven_reserved_files(self):
        self.assertEqual(len(RESERVED_OUTPUTS), 7)
        for name in RESERVED_OUTPUTS:
            with tempfile.TemporaryDirectory(prefix="l186-file-") as tmp:
                folder = Path(tmp)
                target = folder / name
                sentinel = f"sentinel:{name}".encode("utf-8")
                target.write_bytes(sentinel)
                self._assert_reserved_blocked(folder, name)
                self.assertEqual(target.read_bytes(), sentinel)

    def test_fresh_output_blocks_all_seven_reserved_subdirectories(self):
        for name in RESERVED_OUTPUTS:
            with tempfile.TemporaryDirectory(prefix="l186-dir-") as tmp:
                folder = Path(tmp)
                subdir = folder / name
                subdir.mkdir()
                marker = subdir / "keep.txt"
                marker.write_text("keep-dir", encoding="utf-8")
                self._assert_reserved_blocked(folder, name)
                self.assertTrue(subdir.is_dir())
                self.assertEqual(marker.read_text(encoding="utf-8"), "keep-dir")

    def test_fresh_output_preserves_non_reserved_sidecars(self):
        sidecars = {
            "standing-native.log": "native-log",
            "browser.json.bak": "backup-json",
            "operator-report.txt": "plain-report",
            "telemetry-hud.jpg": "alt-image",
        }
        with tempfile.TemporaryDirectory(prefix="l186-sidecar-") as tmp:
            folder = Path(tmp)
            for name, content in sidecars.items():
                (folder / name).write_text(content, encoding="utf-8")
            nested = folder / "notes"
            nested.mkdir()
            (nested / "readme.txt").write_text("keep-nested", encoding="utf-8")

            with fresh_output(folder):
                self.assertTrue((folder / ".p18-perf-active").exists())

            self.assertFalse((folder / ".p18-perf-active").exists())
            for name, content in sidecars.items():
                self.assertEqual((folder / name).read_text(encoding="utf-8"), content)
            self.assertEqual((nested / "readme.txt").read_text(encoding="utf-8"), "keep-nested")

    def test_fresh_output_concurrent_claim_and_error_cleanup(self):
        with tempfile.TemporaryDirectory(prefix="l186-claim-") as tmp:
            folder = Path(tmp)
            with fresh_output(folder):
                with self.assertRaises(FileExistsError) as ctx:
                    with fresh_output(folder):
                        self.fail("concurrent claim must be rejected")
                self.assertIn("already claimed", str(ctx.exception))
                self.assertTrue((folder / ".p18-perf-active").exists())
            self.assertFalse((folder / ".p18-perf-active").exists())

            with self.assertRaises(ValueError):
                with fresh_output(folder):
                    raise ValueError("simulated inner failure")
            self.assertFalse((folder / ".p18-perf-active").exists())


if __name__ == "__main__":
    unittest.main()
