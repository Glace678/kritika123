"""【模块职责】校验 diagnose-local-env.ps1 的配置编码、INI 白名单、XML Schema 与跨文件世界号契约。
【上游入口与下游输出】读取仓库基线配置并在临时目录构造正常与 6 类篡改样本；输出 unittest/pytest 断言结果。
【线程模型与不变量】单进程只读仓库文件，所有篡改样本仅写入进程自建的临时目录，不触碰真实游戏目录。
【安全修改指南（供人类与轻量 AI 阅读）】禁止放宽白名单、BOM、严格 UTF-8、无协议前缀或世界号一致性断言。
"""
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[2]
KRITIKA_DIR = REPO_ROOT / "kritika_test"
DIAGNOSE_SCRIPT = KRITIKA_DIR / "diagnose-local-env.ps1"
OFFLINE_DISPLAY = KRITIKA_DIR / "offline-display.ps1"
PATCH_INI = KRITIKA_DIR / "PatchConfig.ini"
WORLD_XML = KRITIKA_DIR / "WorldList.xml"
SYSTEM_XML = KRITIKA_DIR / "systemconfig.xml"

ALLOWED_INI_KEYS = {("language", "current"), ("world", "current")}
HOST_PORT_RE = re.compile(r"^(?:\[([^\]]+)\]|([^:\[\]]+)):(\d+)$")


def find_powershell_engine():
    override = os.environ.get("L154_PWSH_ENGINE", "").strip()
    if override:
        return override
    if platform.system() == "Windows":
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        winps = Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if winps.is_file():
            return str(winps)
        return shutil.which("powershell") or shutil.which("pwsh")
    return shutil.which("pwsh")


def decode_utf16le_with_bom(raw: bytes) -> str:
    if len(raw) < 4 or len(raw) % 2 != 0 or raw[:2] != b"\xff\xfe":
        raise ValueError("Missing or malformed UTF-16LE BOM")
    return raw[2:].decode("utf-16-le", errors="strict")


def decode_strict_utf8(raw: bytes) -> str:
    body = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
    return body.decode("utf-8", errors="strict")


def parse_patch_ini(text: str):
    section = ""
    world_ids = []
    entries = []
    for line in re.split(r"\r?\n", text):
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        sec_match = re.match(r"^\[([^\]]+)\]$", stripped)
        if sec_match:
            section = sec_match.group(1).strip()
            if section.lower() not in {"language", "world"}:
                raise ValueError(f"Non-whitelisted section: {section}")
            continue
        if "=" not in stripped:
            raise ValueError(f"Malformed INI line: {stripped}")
        key, value = [part.strip() for part in stripped.split("=", 1)]
        pair = (section.lower(), key.lower())
        if pair not in ALLOWED_INI_KEYS:
            raise ValueError(f"Non-whitelisted INI key: {pair}")
        entries.append((section, key, value))
        if pair == ("world", "current"):
            world_ids.append(int(value))
    return entries, world_ids


def is_loopback_host_port(value: str, expected_port: int) -> bool:
    if not value or "://" in value or re.search(r"[\s/@?#]", value):
        return False
    match = HOST_PORT_RE.match(value)
    if not match:
        return False
    host = match.group(1) or match.group(2)
    if int(match.group(3)) != expected_port:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def stage_fixture(root: Path) -> Path:
    kt = root / "kritika_test"
    kt.mkdir(parents=True)
    for src in (DIAGNOSE_SCRIPT, OFFLINE_DISPLAY, PATCH_INI, WORLD_XML, SYSTEM_XML):
        shutil.copyfile(src, kt / src.name)
    return kt


def run_diagnose(engine: str, game_root: Path):
    script = game_root / "kritika_test" / "diagnose-local-env.ps1"
    args = [
        engine, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(script), "-GameRoot", str(game_root), "-Json",
    ]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if proc.returncode not in (0, 2):
        raise AssertionError(f"Unexpected exit {proc.returncode}: {proc.stderr}")
    if proc.stderr.strip():
        raise AssertionError(f"Unexpected stderr: {proc.stderr}")
    payload = json.loads(proc.stdout)
    return {item["check"]: item for item in payload["checks"]}


class TestConfigContractStatic(unittest.TestCase):
    def test_repo_patch_config_utf16le_bom_crlf_and_world_id(self):
        raw = PATCH_INI.read_bytes()
        text = decode_utf16le_with_bom(raw)
        self.assertNotIn("\n", text.replace("\r\n", ""), "PatchConfig.ini must use CRLF")
        _, world_ids = parse_patch_ini(text)
        self.assertEqual(world_ids, [1])

    def test_repo_world_list_strict_utf8_schema_and_loopback(self):
        text = decode_strict_utf8(WORLD_XML.read_bytes())
        root = ET.fromstring(text)
        self.assertEqual(root.tag, "allm")
        lists = root.findall("WorldStatusServerList")
        self.assertEqual(len(lists), 1)
        self.assertEqual(lists[0].attrib.get("type"), "array")
        items = list(lists[0])
        self.assertGreaterEqual(len(items), 1)
        for item in items:
            self.assertEqual(item.tag, "item")
            self.assertEqual(item.attrib.get("type"), "WorldStatusServiceInfo")
            num = item.findall("WorldNumber")
            name = item.findall("WorldName")
            addr = item.findall("WorldStatusServiceAddress")
            self.assertEqual((len(num), len(name), len(addr)), (1, 1, 1))
            self.assertEqual(num[0].attrib.get("type"), "int")
            self.assertRegex(num[0].attrib.get("value", ""), r"^\d+$")
            self.assertEqual(name[0].attrib.get("type"), "wstring")
            self.assertTrue(name[0].attrib.get("value", "").strip())
            self.assertEqual(addr[0].attrib.get("type"), "wstring")
            self.assertTrue(is_loopback_host_port(addr[0].attrib.get("value", ""), 23333))

    def test_repo_systemconfig_strict_utf8(self):
        text = decode_strict_utf8(SYSTEM_XML.read_bytes())
        root = ET.fromstring(text)
        self.assertEqual(root.tag, "config")

    def test_repo_cross_file_world_id_consistency(self):
        _, patch_worlds = parse_patch_ini(decode_utf16le_with_bom(PATCH_INI.read_bytes()))
        root = ET.fromstring(decode_strict_utf8(WORLD_XML.read_bytes()))
        world_numbers = {
            int(node.attrib["value"])
            for node in root.findall("./WorldStatusServerList/item/WorldNumber")
        }
        self.assertEqual(len(patch_worlds), 1)
        self.assertIn(patch_worlds[0], world_numbers)

    def test_diagnose_script_bytes_and_ps51_contract(self):
        raw = DIAGNOSE_SCRIPT.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "diagnose-local-env.ps1 must have UTF-8 BOM")
        text = raw[3:].decode("utf-8", errors="strict")
        self.assertNotIn("\n", text.replace("\r\n", ""), "diagnose-local-env.ps1 must use CRLF")
        for required_symbol in (
            "Read-Utf16LeText",
            "Read-StrictUtf8Text",
            "Test-LoopbackHostPort",
            "Inspect-WorldList",
            "Inspect-PatchConfig",
            "world_id_consistency",
        ):
            self.assertIn(required_symbol, text)
        for ps7_op in ("??=", "??", "&&", "||"):
            self.assertNotIn(ps7_op, text, f"PS7-only operator {ps7_op} found")


class TestConfigContractRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = find_powershell_engine()
        if not cls.engine:
            raise unittest.SkipTest("No PowerShell runtime (powershell.exe/pwsh) available on host.")

    def test_ps_selftest_passes(self):
        args = [
            self.engine, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(DIAGNOSE_SCRIPT), "-SelfTest", "-Json",
        ]
        proc = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload.get("self_test"))
        self.assertTrue(payload.get("ok"))

    def test_ps_baseline_config_passes(self):
        with tempfile.TemporaryDirectory(prefix="l154-base-") as tmp:
            stage_fixture(Path(tmp))
            checks = run_diagnose(self.engine, Path(tmp))
            for key in ("WorldList.xml", "PatchConfig.ini", "systemconfig.xml", "world_id_consistency"):
                self.assertEqual(checks[key]["status"], "pass", checks[key])

    def test_ps_rejects_non_whitelist_ini_key(self):
        with tempfile.TemporaryDirectory(prefix="l154-ini-") as tmp:
            kt = stage_fixture(Path(tmp))
            bad_ini = "[Language]\r\nCurrent=en-en\r\n[World]\r\nCurrent=1\r\nCustomMirror=127.0.0.1\r\n"
            (kt / "PatchConfig.ini").write_bytes(b"\xff\xfe" + bad_ini.encode("utf-16-le"))
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["PatchConfig.ini"]["status"], "fail", checks["PatchConfig.ini"])

    def test_ps_rejects_external_host(self):
        with tempfile.TemporaryDirectory(prefix="l154-host-") as tmp:
            kt = stage_fixture(Path(tmp))
            text = WORLD_XML.read_text(encoding="utf-8").replace("127.0.0.1:23333", "evil.example:23333")
            (kt / "WorldList.xml").write_bytes(text.encode("utf-8"))
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["WorldList.xml"]["status"], "fail", checks["WorldList.xml"])

    def test_ps_rejects_http_scheme_prefix(self):
        with tempfile.TemporaryDirectory(prefix="l154-http-") as tmp:
            kt = stage_fixture(Path(tmp))
            text = WORLD_XML.read_text(encoding="utf-8").replace("127.0.0.1:23333", "http://127.0.0.1:23333")
            (kt / "WorldList.xml").write_bytes(text.encode("utf-8"))
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["WorldList.xml"]["status"], "fail", checks["WorldList.xml"])

    def test_ps_rejects_corrupted_patch_bom(self):
        with tempfile.TemporaryDirectory(prefix="l154-bom-") as tmp:
            kt = stage_fixture(Path(tmp))
            (kt / "PatchConfig.ini").write_bytes(b"[Language]\r\nCurrent=en-en\r\n[World]\r\nCurrent=1\r\n")
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["PatchConfig.ini"]["status"], "fail", checks["PatchConfig.ini"])

    def test_ps_rejects_invalid_utf8_bytes(self):
        with tempfile.TemporaryDirectory(prefix="l154-utf8-") as tmp:
            kt = stage_fixture(Path(tmp))
            (kt / "WorldList.xml").write_bytes(WORLD_XML.read_bytes() + b"\n<!-- \xff\xfe -->\n")
            (kt / "systemconfig.xml").write_bytes(SYSTEM_XML.read_bytes() + b"\n<!-- \x80\x81 -->\n")
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["WorldList.xml"]["status"], "fail", checks["WorldList.xml"])
            self.assertEqual(checks["systemconfig.xml"]["status"], "fail", checks["systemconfig.xml"])

    def test_ps_rejects_world_id_mismatch(self):
        with tempfile.TemporaryDirectory(prefix="l154-mismatch-") as tmp:
            kt = stage_fixture(Path(tmp))
            mismatch_ini = "[Language]\r\nCurrent=en-en\r\n[World]\r\nCurrent=2\r\n"
            (kt / "PatchConfig.ini").write_bytes(b"\xff\xfe" + mismatch_ini.encode("utf-16-le"))
            checks = run_diagnose(self.engine, Path(tmp))
            self.assertEqual(checks["WorldList.xml"]["status"], "pass", checks["WorldList.xml"])
            self.assertEqual(checks["PatchConfig.ini"]["status"], "pass", checks["PatchConfig.ini"])
            self.assertEqual(checks["world_id_consistency"]["status"], "fail", checks["world_id_consistency"])


if __name__ == "__main__":
    unittest.main()
