"""【模块职责】在隔离临时目录中验证 diagnose-local-env.ps1 的五大环境检测、D3D9 解耦与 JSON 契约。
【上游入口与下游输出】直接调用仓库内 kritika_test/diagnose-local-env.ps1 并传入隔离 GameRoot；输出 unittest/pytest 断言结果。
【线程模型与不变量】单进程串行执行；仅操作 TemporaryDirectory 内合成夹具与本机回环临时端口，绝不写入真实游戏目录。
【安全修改指南（供人类与轻量 AI 阅读）】Linux pwsh 验证不能替代 Windows 5.1 实机运行库/注册表/w32tm 验收；禁止跳过只读不变性校验。
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "kritika_test" / "diagnose-local-env.ps1"
VALID_STATUSES = {"pass", "warn", "fail", "unknown", "info"}
REQUIRED_CHECKS = (
    "vcpp_runtime",
    "directx9_runtime",
    "d3d9_mode",
    "file_readonly_locks",
    "clock_drift",
    "WorldList.xml",
    "PatchConfig.ini",
    "systemconfig.xml",
    "world_id_consistency",
    "option_xml",
)


def find_powershell():
    candidates = [
        os.environ.get("PWSH_BIN", ""),
        shutil.which("pwsh") or "",
        shutil.which("powershell") or "",
        shutil.which("powershell.exe") or "",
        "/tmp/pwsh/pwsh",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def snapshot_hashes(root):
    records = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            records[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return records


def build_isolated_fixture(root, ports=(23331, 23332, 23333)):
    game_port, gw_port, ws_port = ports
    kt = root / "kritika_test"
    ser = kt / "ser"
    for rel in ("runtime/bin", "app", "data", "server-source/logs"):
        (ser / rel).mkdir(parents=True, exist_ok=True)
    for rel in ("runtime/bin/java.exe", "app/server.jar", "data/jfzr.db"):
        (ser / rel).write_bytes(b"synthetic")
    (ser / "config.properties").write_text(
        f"port.game={game_port}\nport.gateway={gw_port}\nport.worldstatus={ws_port}\n",
        encoding="utf-8",
    )
    (kt / "PatchConfig.ini").write_bytes(
        b"\xff\xfe" + "[World]\r\nCurrent=1\r\n".encode("utf-16-le")
    )
    (kt / "WorldList.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<allm><WorldStatusServerList type="array"><item type="WorldStatusServiceInfo">'
        '<WorldNumber type="int" value="1" />'
        '<WorldName type="wstring" value="LocalTest" />'
        f'<WorldStatusServiceAddress type="wstring" value="127.0.0.1:{ws_port}" />'
        "</item></WorldStatusServerList></allm>\n",
        encoding="utf-8",
    )
    (kt / "systemconfig.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<config>"
        f'<gateway><ip value="127.0.0.1" /><port value="{gw_port}" /></gateway>'
        f'<publisher_tencent><serverip value="127.0.0.1" /><serverport value="{gw_port}" /></publisher_tencent>'
        '<dev><worldlisturl value="WorldList.xml" /></dev>'
        "</config>\n",
        encoding="utf-8",
    )
    opt_xml = '<allm><Option><Resolution value="(1280, 720)"/><ScreenMode value="0"/></Option></allm>'
    (kt / "option.xml").write_bytes(b"\xff\xfe" + opt_xml.encode("utf-16-le"))
    return kt


def run_diagnose(engine, game_root, extra_args=()):
    cmd = [engine, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT_PATH)]
    if game_root is not None:
        cmd.extend(["-GameRoot", str(game_root)])
    cmd.extend(extra_args)
    start = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    elapsed = time.monotonic() - start
    if proc.returncode not in (0, 2):
        raise AssertionError(f"Unexpected exit {proc.returncode}: stderr={proc.stderr!r}")
    payload = json.loads(proc.stdout)
    return payload, elapsed, proc.returncode


def checks_by_name(payload):
    return {item["check"]: item for item in payload["checks"]}


class TestDiagnoseLocalEnv(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = find_powershell()
        if not cls.engine:
            raise unittest.SkipTest("No PowerShell runtime (pwsh/powershell) available on PATH.")

    def test_bom_crlf_and_selftest(self):
        raw = SCRIPT_PATH.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "diagnose-local-env.ps1 must have UTF-8 BOM")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "diagnose-local-env.ps1 must use CRLF")
        payload, elapsed, code = run_diagnose(self.engine, None, ("-SelfTest", "-Json"))
        self.assertEqual(code, 0)
        self.assertTrue(payload.get("self_test"))
        self.assertTrue(payload.get("ok"))
        self.assertLess(elapsed, 15.0)

    def test_full_schema_and_readonly_invariance(self):
        with tempfile.TemporaryDirectory(prefix="l154-diag-base-") as tmp:
            root = Path(tmp)
            build_isolated_fixture(root)
            before = snapshot_hashes(root)
            payload, elapsed, _ = run_diagnose(self.engine, root, ("-Json",))
            after = snapshot_hashes(root)
            self.assertEqual(before, after, "Read-only diagnose script modified fixture files")
            self.assertLess(elapsed, 15.0)
            self.assertIn("ok", payload)
            self.assertIn("failed", payload)
            self.assertIsInstance(payload.get("checks"), list)
            by_name = checks_by_name(payload)
            for key in REQUIRED_CHECKS:
                self.assertIn(key, by_name, f"Missing required check: {key}")
            for port in (23331, 23332, 23333):
                self.assertIn(f"loopback_{port}", by_name)
                self.assertIn(f"port_owner_{port}", by_name)
            for item in payload["checks"]:
                self.assertIn(item["status"], VALID_STATUSES, f"Invalid status in {item}")
                self.assertTrue(isinstance(item["detail"], str) and item["detail"].strip())
            self.assertEqual(by_name["file_readonly_locks"]["status"], "pass")
            for cfg_key in ("WorldList.xml", "PatchConfig.ini", "systemconfig.xml", "world_id_consistency"):
                self.assertEqual(by_name[cfg_key]["status"], "pass", by_name[cfg_key])

    def test_readonly_patch_config_detected(self):
        with tempfile.TemporaryDirectory(prefix="l154-diag-ro-") as tmp:
            root = Path(tmp)
            kt = build_isolated_fixture(root)
            patch_ini = kt / "PatchConfig.ini"
            orig_mode = patch_ini.stat().st_mode
            os.chmod(patch_ini, stat.S_IREAD)
            try:
                payload, _, _ = run_diagnose(self.engine, root, ("-Json",))
            finally:
                os.chmod(patch_ini, orig_mode | stat.S_IWRITE)
            by_name = checks_by_name(payload)
            ro_check = by_name["file_readonly_locks"]
            self.assertIn(ro_check["status"], ("fail", "warn"))
            self.assertIn("PatchConfig.ini", ro_check["detail"])

    def test_local_port_23333_owner_reported(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        target_port = 23333
        try:
            sock.bind(("127.0.0.1", target_port))
        except OSError:
            sock.bind(("127.0.0.1", 0))
            target_port = sock.getsockname()[1]
        sock.listen(1)
        try:
            with tempfile.TemporaryDirectory(prefix="l154-diag-port-") as tmp:
                root = Path(tmp)
                build_isolated_fixture(root, ports=(23331, 23332, target_port))
                payload, _, _ = run_diagnose(self.engine, root, ("-Json",))
        finally:
            sock.close()
        by_name = checks_by_name(payload)
        self.assertEqual(by_name[f"loopback_{target_port}"]["status"], "pass")
        owner = by_name[f"port_owner_{target_port}"]
        self.assertEqual(owner["status"], "fail")
        self.assertIn(str(os.getpid()), owner["detail"])
        self.assertIn("process=", owner["detail"])

    def test_missing_option_xml_decouples_d3d9_and_directx(self):
        with tempfile.TemporaryDirectory(prefix="l154-diag-opt-") as tmp:
            root = Path(tmp)
            kt = build_isolated_fixture(root)
            (kt / "option.xml").unlink()
            payload, _, _ = run_diagnose(self.engine, root, ("-Json",))
            by_name = checks_by_name(payload)
            self.assertEqual(by_name["option_xml"]["status"], "fail")
            self.assertIn("d3d9_mode", by_name, "d3d9_mode must not be skipped when option.xml is missing")
            self.assertIn(by_name["d3d9_mode"]["status"], ("warn", "unknown", "pass", "fail"))
            self.assertIn("option.xml", by_name["d3d9_mode"]["detail"])
            self.assertIn("directx9_runtime", by_name)
            self.assertIn(by_name["directx9_runtime"]["status"], ("pass", "warn", "fail", "unknown"))
            self.assertIn("vcpp_runtime", by_name)
            self.assertIn(by_name["vcpp_runtime"]["status"], ("pass", "warn", "fail", "unknown"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
