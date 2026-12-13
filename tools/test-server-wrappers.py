"""Exit-code and installed-location regression for the Windows server control wrappers."""

from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WRAPPERS = {"启动服务端.cmd": "start", "停止服务端.cmd": "stop"}


class ServerControlTest(unittest.TestCase):
    def test_deployment_contract(self):
        manifest = (ROOT / "overlay.sha256").read_text("utf-8").splitlines()
        for name, action in WRAPPERS.items():
            rel = "kritika_test/" + name
            data = (ROOT / rel).read_bytes()
            self.assertIn(f"{hashlib.sha256(data).hexdigest()}  {rel}", manifest)
            script = data.decode("ascii").splitlines()
            delegated = script.index(f'call "ser\\{action}-server.cmd"')
            self.assertEqual(script[delegated + 1], 'set "rc=%errorlevel%"')
            self.assertGreater(script.index("pause"), delegated)
            self.assertEqual(script[-1], "exit /b %rc%")

    @unittest.skipUnless(os.name == "nt", "requires actual cmd.exe")
    def assert_delegated_exit(self, server, action, status, game):
        (server / f"{action}-server.cmd").write_bytes(f"@echo off\r\nexit /b {status}\r\n".encode("ascii"))
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "wrapper.cmd"],
            cwd=game,
            input=b"\r\n",
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, status)
        if action == "start":
            self.assertEqual(b"Logs:" in result.stdout, status == 0)

    def test_delegated_results(self):
        with tempfile.TemporaryDirectory(prefix="Kritika wrapper ") as tmp:
            game = Path(tmp, "kritika_test")
            server = game / "ser"
            server.mkdir(parents=True)
            for name, action in WRAPPERS.items():
                dest = game / "wrapper.cmd"
                shutil.copyfile(ROOT / "kritika_test" / name, dest)
                for status in (0, 17):
                    with self.subTest(action=action, status=status):
                        self.assert_delegated_exit(server, action, status, game)


if __name__ == "__main__":
    unittest.main()
