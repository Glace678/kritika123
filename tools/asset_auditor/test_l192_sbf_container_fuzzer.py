# 【模块职责】验证词法感知 Lua 静态消毒器、XML/SBF4 审计器、600 组联合 Fuzz 与 Repro Corpus 闭环。
# 【上游入口与下游输出】直接导入 sbf_container_fuzzer 并扫描仓库真实 Lua/XML 资产，输出 pytest 断言结果。
# 【线程模型与不变量】所有测试均只读访问仓库文件，临时 Repro 文件严格落盘在 pytest tmp_path。
# 【安全修改指南】运行 pytest tools/asset_auditor/test_l192_sbf_container_fuzzer.py -v 验证全绿。
from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = Path(__file__).resolve().parent / "sbf_container_fuzzer.py"


def _load_auditor():
    spec = importlib.util.spec_from_file_location("sbf_container_fuzzer", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


AUD = _load_auditor()


@pytest.mark.parametrize(
    ("name", "payload", "expected_code"),
    [
        ("os_execute", b'os.execute("whoami")', "LUA_DANGEROUS_PRIMITIVE"),
        ("io_popen", b'io.popen("dir")', "LUA_DANGEROUS_PRIMITIVE"),
        ("loadfile", b'loadfile("evil.lua")()', "LUA_DANGEROUS_PRIMITIVE"),
        ("debug_setupvalue", b"debug.setupvalue(fn, 1, nil)", "LUA_DANGEROUS_PRIMITIVE"),
        ("paren_1200", (b"(" * 1200) + b"1" + (b")" * 1200), "LUA_SYNTAX_DEPTH_EXCEEDED"),
        ("if_1200", (b"if true then " * 1200) + b"local x=1 " + (b"end " * 1200), "LUA_SYNTAX_DEPTH_EXCEEDED"),
        ("nul_control", b"local a = 1\x00\nreturn a", "LUA_CONTROL_CHAR"),
        ("infinite_while_true", b"while true do local x = 1 end", "LUA_INFINITE_LOOP_PATTERN"),
        ("infinite_while_1", b"while 1 do local y = 2 end", "LUA_INFINITE_LOOP_PATTERN"),
        ("invalid_utf8", b"local s = '\xff\xfe'", "LUA_INVALID_UTF8"),
        ("unterminated_str", b'local s = "missing_end', "LUA_UNTERMINATED_LITERAL"),
        ("unterminated_long", b"local s = [=[missing_end", "LUA_UNTERMINATED_LITERAL"),
        ("unterminated_comment", b"--[[ unclosed comment", "LUA_UNTERMINATED_LITERAL"),
    ],
)
def test_nine_malicious_lua_vectors_intercepted(name: str, payload: bytes, expected_code: str) -> None:
    res = AUD.audit_lua_bytes(payload)
    assert not res.ok, f"vector {name} unexpectedly passed"
    assert res.code == expected_code, f"vector {name}: got {res.code}, expected {expected_code}"


@pytest.mark.parametrize(
    "payload",
    [
        b'os . execute("id")',
        b'os["execute"]("id")',
        b"os [ 'remove' ]('a')",
        b'io["popen"]("ls")',
        b"io[[open]]('/etc/passwd')",
        b'_G["os"].getenv("PATH")',
        b"_G['loadfile']('x.lua')",
        b"_G.debug.getregistry()",
        b'debug["setupvalue"](f, 1, 2)',
        b'package.loadlib("evil.dll", "init")',
        b'dofile("hack.lua")',
        b'loadstring("return 1")()',
        b'setfenv(1, {})',
    ],
)
def test_whitespace_and_subscript_bypass_blocked(payload: bytes) -> None:
    res = AUD.audit_lua_bytes(payload)
    assert not res.ok
    assert res.code == "LUA_DANGEROUS_PRIMITIVE"


def test_comments_and_strings_do_not_false_positive() -> None:
    safe_script = (
        b"\xef\xbb\xbf"
        b'-- os.execute("rm -rf /") should be ignored\n'
        b"--[[ io.popen('id') debug.setupvalue(f,1,1) while true do end ]]\n"
        b"--[=[ loadfile('a.lua') _G['os'] ]=]\n"
        b'local msg1 = "os.execute(\\"calc\\")"\n'
        b"local msg2 = 'io.popen(\"id\")'\n"
        b"local msg3 = [[debug.sethook() while true do end]]\n"
        b"local mt = setmetatable({}, {__mode = 'k'})\n"
        b"while true do\n"
        b"    if msg1 then break end\n"
        b"end\n"
        b"local function calc(x)\n"
        b"    while 1 do return x + 1 end\n"
        b"end\n"
        b"return calc(41)\n"
    )
    res = AUD.audit_lua_bytes(safe_script)
    assert res.ok, f"safe script false-positived: {res}"
    assert res.code == "OK"


def test_optional_raw_ops_policy() -> None:
    script = b"local v = rawget(t, 'k')\nrawset(t, 'k', 1)\n"
    assert AUD.audit_lua_bytes(script, block_raw_ops=False).ok
    strict = AUD.audit_lua_bytes(script, block_raw_ops=True)
    assert not strict.ok
    assert strict.code == "LUA_DANGEROUS_PRIMITIVE"


def test_repo_client_lua_and_xml_zero_false_positives() -> None:
    formula_dir = REPO_ROOT / "Resource" / "Common" / "Script" / "Formula"
    config_dir = REPO_ROOT / "config"
    lua_report = AUD.scan_directories([formula_dir, config_dir])
    assert lua_report["scanned"] == 7
    assert lua_report["failed"] == 0, f"unexpected Lua findings: {lua_report['findings']}"

    xml_files = sorted(p for p in REPO_ROOT.rglob("*.xml") if ".git" not in p.parts)
    assert len(xml_files) == 56
    xml_report = AUD.scan_directories(xml_files)
    assert xml_report["scanned"] == 56
    assert xml_report["failed"] == 0, f"unexpected XML findings: {xml_report['findings']}"


def test_directory_gate_scope_isolation_excludes_tools() -> None:
    report = AUD.scan_directories([REPO_ROOT], exclude_dirs={"tools"})
    assert report["scanned"] >= 62
    assert report["failed"] == 0, f"unexpected findings with tools excluded: {report['findings']}"


def test_sbf4_valid_and_malformed_containers() -> None:
    valid_sbf = struct.pack("<IIII", AUD.SBF4_MAGIC, 8, 0, 0)
    assert AUD.audit_sbf_bytes(valid_sbf).ok

    bad_samples = [
        (b"short", "SBF_TRUNCATED"),
        (struct.pack("<IIII", 0x12345678, 8, 0, 0), "SBF_INVALID_MAGIC"),
        (struct.pack("<IIII", AUD.SBF4_MAGIC, 4, 0, 0), "SBF_INVALID_INDEX_OFFSET"),
        (struct.pack("<IIII", AUD.SBF4_MAGIC, 8, 0xFFFFFFFF, 0), "SBF_SLOT_OVERFLOW"),
        (struct.pack("<IIII", AUD.SBF4_MAGIC, 8, 0, 0) + b"\x00", "SBF_TRAILING_BYTES"),
    ]
    for raw, code in bad_samples:
        res = AUD.audit_sbf_bytes(raw)
        assert not res.ok
        assert res.code == code


def test_joint_600_fuzz_benchmark_and_repro_corpus(tmp_path: Path) -> None:
    report = AUD.run_fuzz_suite(count=600, seed=192, repro_dir=tmp_path)
    assert report["count"] == 600
    assert report["caught"] == 600
    assert report["escaped"] == 0
    assert report["exceptions"] == 0
    assert report["interception_rate"] == 1.0
    assert report["elapsed_sec"] < 5.0
    assert report["repro_files"] == []

    injected = AUD.run_fuzz_suite(count=15, seed=192, repro_dir=tmp_path, inject_escape=True)
    assert injected["escaped"] == 1
    assert len(injected["repro_files"]) == 1
    repro_path = Path(injected["repro_files"][0])
    assert repro_path.is_file()

    saved = json.loads(repro_path.read_text(encoding="utf-8"))
    assert saved["seed"] == 192
    assert saved["case_index"] == 0
    assert bytes.fromhex(saved["payload_hex"]) == b"local safe_injected = 1"

    replayed = AUD.replay_repro(repro_path)
    assert replayed["seed"] == 192
    assert replayed["audit"]["ok"] is True


def test_cli_scan_fuzz_and_repro(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    formula_dir = REPO_ROOT / "Resource" / "Common" / "Script" / "Formula"
    config_dir = REPO_ROOT / "config"
    rc_scan = AUD.main(["--scan", str(formula_dir), str(config_dir)])
    assert rc_scan == 0
    scan_out = json.loads(capsys.readouterr().out)
    assert scan_out["scanned"] == 7
    assert scan_out["failed"] == 0

    bad_lua = tmp_path / "evil.lua"
    bad_lua.write_bytes(b'os.execute("calc")')
    rc_bad = AUD.main(["--scan", str(tmp_path)])
    assert rc_bad == 1
    bad_out = json.loads(capsys.readouterr().out)
    assert bad_out["failed"] == 1
    assert bad_out["findings"][0]["code"] == "LUA_DANGEROUS_PRIMITIVE"

    rc_fuzz = AUD.main(["--fuzz", "--count", "600", "--seed", "192"])
    assert rc_fuzz == 0
    fuzz_out = json.loads(capsys.readouterr().out)
    assert fuzz_out["caught"] == 600
    assert fuzz_out["elapsed_sec"] < 5.0
