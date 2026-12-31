# 【模块职责】验证原始字节流前置 XML 静态消毒审计器的 9 类恶意向量拦截、确定性 Fuzz 与全仓 56 个合法 XML 零误报。
# 【上游入口与下游输出】直接调用同目录 sbf_container_fuzzer.py 接口，输出 pytest 回归与压测结果。
# 【线程模型与不变量】只读扫描仓内合法 XML，落盘测试仅使用 pytest tmp_path 临时目录，不改动任何已有资产。
# 【安全修改指南】运行 pytest tools/asset_auditor/test_l192_sbf_container_fuzzer.py -v，保持 0% 误报与 100% 拦截。
from __future__ import annotations

from pathlib import Path
import random
import struct
import sys

import pytest

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import sbf_container_fuzzer as fuzzer  # noqa: E402


@pytest.mark.parametrize(
    ("name", "payload", "expected_code"),
    [
        (k, v[0], v[1])
        for k, v in fuzzer.build_nine_malicious_vectors().items()
    ],
)
def test_nine_malicious_xml_vectors_intercepted(name: str, payload: bytes, expected_code: str) -> None:
    res = fuzzer.audit_xml_bytes(payload)
    assert res.ok is False, f"{name} unexpectedly passed"
    assert res.code == expected_code, f"{name}: got {res.code}, expected {expected_code}"
    assert res.byte_offset is not None and res.byte_offset >= 0


def test_encoding_and_utf16_surrogate_validation() -> None:
    valid_utf8_bom = b"\xef\xbb\xbf<cfg k='1'/>"
    res_bom = fuzzer.audit_xml_bytes(valid_utf8_bom)
    assert res_bom.ok is True
    assert res_bom.encoding == "utf-8-sig"

    valid_utf16_be = b"\xfe\xff" + "<cfg>ok \U0001F600</cfg>".encode("utf-16-be")
    res_be = fuzzer.audit_xml_bytes(valid_utf16_be)
    assert res_be.ok is True
    assert res_be.encoding == "utf-16-be"

    lone_low_be = b"\xfe\xff" + "<a>".encode("utf-16-be") + struct.pack(">H", 0xDC00) + "</a>".encode("utf-16-be")
    res_low = fuzzer.audit_xml_bytes(lone_low_be)
    assert res_low.ok is False
    assert res_low.code == fuzzer.CODE_UTF16_SURROGATE
    assert res_low.byte_offset == 2 + len("<a>".encode("utf-16-be"))

    odd_utf16 = b"\xff\xfe" + "<a>".encode("utf-16-le") + b"\x00"
    res_odd = fuzzer.audit_xml_bytes(odd_utf16)
    assert res_odd.ok is False
    assert res_odd.code == fuzzer.CODE_UTF16_SURROGATE


@pytest.mark.parametrize(
    "bad_utf8",
    [
        b"<a>\x80</a>",
        b"<a>\xc0\xaf</a>",
        b"<a>\xed\xa0\x80</a>",
        b"\xef\xbb\xbf<a>\xff</a>",
    ],
)
def test_invalid_utf8_rejected_without_uncaught_exception(bad_utf8: bytes) -> None:
    res = fuzzer.audit_xml_bytes(bad_utf8)
    assert res.ok is False
    assert res.code == fuzzer.CODE_INVALID_UTF8
    assert res.byte_offset is not None and res.byte_offset >= 3


def test_control_characters_rules() -> None:
    allowed = b"<root>\tline1\r\nline2\n</root>"
    assert fuzzer.audit_xml_bytes(allowed).ok is True

    forbidden_codes = list(range(0x00, 0x09)) + [0x0B, 0x0C] + list(range(0x0E, 0x20))
    for code_point in forbidden_codes:
        payload = b"<r>" + bytes([code_point]) + b"</r>"
        res = fuzzer.audit_xml_bytes(payload)
        assert res.ok is False
        assert res.code == fuzzer.CODE_CONTROL_CHAR
        assert res.byte_offset == 3


def test_dtd_entity_case_insensitivity_and_comment_cdata_skipping() -> None:
    benign = (
        b'<?xml version="1.0"?>'
        b"<!-- <!DOCTYPE ignored> <!ENTITY ignored> -->"
        b'<root attr="a>b" other="x/>"><![CDATA[<!DOCTYPE cdata> <!ENTITY c>]]></root>'
    )
    res_ok = fuzzer.audit_xml_bytes(benign)
    assert res_ok.ok is True
    assert res_ok.max_depth_seen == 1

    mixed_case_dtd = b"<!-- ok --><!DoCtYpE root [ <!-- <!ENTITY ignored> --> ]><root/>"
    res_dtd = fuzzer.audit_xml_bytes(mixed_case_dtd)
    assert res_dtd.ok is False
    assert res_dtd.code == fuzzer.CODE_DOCTYPE_FORBIDDEN

    mixed_case_ent = b'<!dOcTyPe r [<!EnTiTy e "v">]><r/>'
    res_ent = fuzzer.audit_xml_bytes(mixed_case_ent)
    assert res_ent.ok is False
    assert res_ent.code == fuzzer.CODE_ENTITY_FORBIDDEN


def test_depth_boundary_and_unbalanced_tags() -> None:
    at_limit = ("<a>" * 256 + "</a>" * 256).encode("utf-8")
    res_256 = fuzzer.audit_xml_bytes(at_limit, max_depth=256)
    assert res_256.ok is True
    assert res_256.max_depth_seen == 256

    over_limit = ("<a>" * 257 + "</a>" * 257).encode("utf-8")
    res_257 = fuzzer.audit_xml_bytes(over_limit, max_depth=256)
    assert res_257.ok is False
    assert res_257.code == fuzzer.CODE_DEPTH_EXCEEDED

    for bad_xml in (b"", b"<a><b></a></b>", b"<a>", b"</a>", b"<!-- unclosed"):
        res = fuzzer.audit_xml_bytes(bad_xml)
        assert res.ok is False
        assert res.code == fuzzer.CODE_UNBALANCED_TAG


def test_deterministic_xml_fuzz_150_plus_and_500_throughput(tmp_path: Path) -> None:
    rng = random.Random(192)
    for idx in range(200):
        name, payload, expected_code = fuzzer.generate_xml_fuzz_sample(rng, idx)
        res = fuzzer.audit_xml_bytes(payload)
        assert res.ok is False, f"sample {idx} ({name}) escaped"
        assert res.code == expected_code

    rep1 = fuzzer.run_xml_fuzz_suite(count=500, seed=192, repro_dir=tmp_path / "repro1")
    rep2 = fuzzer.run_xml_fuzz_suite(count=500, seed=192, repro_dir=tmp_path / "repro2")
    assert rep1.total == 500
    assert rep1.intercepted == 500
    assert rep1.escaped == 0
    assert rep1.elapsed_sec < 5.0
    assert rep1.code_counts == rep2.code_counts
    assert rep1.repro_paths == []


def test_repro_corpus_dumps_escaped_samples(tmp_path: Path) -> None:
    repro_dir = tmp_path / "repro_escape"
    rep = fuzzer.run_xml_fuzz_suite(count=20, seed=192, repro_dir=repro_dir, max_depth=1000)
    assert rep.escaped > 0
    assert len(rep.repro_paths) == rep.escaped
    for file_path in rep.repro_paths:
        assert Path(file_path).is_file()


def test_all_56_repo_xml_files_zero_false_positives() -> None:
    results = fuzzer.audit_xml_directory(REPO_ROOT)
    assert len(results) == 56
    failed = [r for r in results if not r.ok]
    assert failed == [], f"False positives detected: {failed}"

    by_rel = {Path(r.path).relative_to(REPO_ROOT).as_posix(): r for r in results if r.path}
    drop_rule = by_rel["kritika_test/fast_overlay/Database/DropRuleInfos.xml"]
    assert drop_rule.encoding == "utf-16-le"
    assert drop_rule.ok is True

    sys_cfg = by_rel["kritika_test/systemconfig.xml"]
    assert sys_cfg.encoding == "utf-8-sig"
    assert sys_cfg.ok is True


def test_cli_scan_and_fuzz_exit_zero() -> None:
    rc = fuzzer.main(["--scan-dir", str(REPO_ROOT), "--fuzz", "500", "--seed", "192"])
    assert rc == 0
