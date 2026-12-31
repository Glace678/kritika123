# 【模块职责】提供原始字节流前置 XML 静态消毒审计器与确定性恶意 XML 炸弹变异引擎。
# 【上游入口与下游输出】接收原始字节流或 XML 目录路径，在任何 XML 解析器执行前输出标准故障分类码与字节偏移。
# 【线程模型与不变量】纯无状态 O(N) 迭代扫描，无递归调用、无第三方依赖，对孤立代理对/非法编码不抛未捕获异常。
# 【安全修改指南】修改状态机或编码校验后，须运行 pytest tools/asset_auditor/test_l192_sbf_container_fuzzer.py -v 验证。
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import random
import re
import struct
import sys
import time

DEFAULT_MAX_DEPTH = 256

CODE_OK = "OK"
CODE_INVALID_UTF8 = "XML_INVALID_UTF8"
CODE_UTF16_SURROGATE = "XML_UTF16_SURROGATE"
CODE_CONTROL_CHAR = "XML_CONTROL_CHAR"
CODE_ENTITY_FORBIDDEN = "XML_ENTITY_FORBIDDEN"
CODE_DOCTYPE_FORBIDDEN = "XML_DOCTYPE_FORBIDDEN"
CODE_DEPTH_EXCEEDED = "XML_DEPTH_EXCEEDED"
CODE_UNBALANCED_TAG = "XML_UNBALANCED_TAG"

CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
TAG_NAME_STOP = set(" \t\r\n/>")


@dataclass(frozen=True)
class XmlAuditResult:
    ok: bool
    code: str
    encoding: str
    max_depth_seen: int
    byte_offset: int | None
    detail: str
    path: str | None = None


@dataclass(frozen=True)
class FuzzRunReport:
    total: int
    intercepted: int
    escaped: int
    elapsed_sec: float
    code_counts: dict[str, int]
    repro_paths: list[str]


def _char_to_byte_offset(text: str, char_idx: int, encoding: str, bom_len: int) -> int:
    codec = "utf-8" if encoding == "utf-8-sig" else encoding
    return bom_len + len(text[:char_idx].encode(codec))


def _fail(
    code: str, encoding: str, max_depth_seen: int, byte_offset: int | None, detail: str
) -> XmlAuditResult:
    return XmlAuditResult(False, code, encoding, max_depth_seen, byte_offset, detail)


def _validate_utf16_units(payload: bytes, endian: str, encoding: str) -> XmlAuditResult | None:
    if len(payload) % 2 != 0:
        return _fail(CODE_UTF16_SURROGATE, encoding, 0, 2 + len(payload) - 1, "odd trailing byte in UTF-16 stream")
    count = len(payload) // 2
    units = struct.unpack(f"{endian}{count}H", payload)
    idx = 0
    while idx < count:
        unit = units[idx]
        if 0xD800 <= unit <= 0xDBFF:
            has_low = (idx + 1 < count) and (0xDC00 <= units[idx + 1] <= 0xDFFF)
            if not has_low:
                return _fail(CODE_UTF16_SURROGATE, encoding, 0, 2 + idx * 2, f"lone high surrogate 0x{unit:04X}")
            idx += 2
            continue
        if 0xDC00 <= unit <= 0xDFFF:
            return _fail(CODE_UTF16_SURROGATE, encoding, 0, 2 + idx * 2, f"lone low surrogate 0x{unit:04X}")
        idx += 1
    return None


def _decode_raw_bytes(raw: bytes) -> tuple[str | None, str, int, XmlAuditResult | None]:
    if raw.startswith(b"\xff\xfe"):
        err = _validate_utf16_units(raw[2:], "<", "utf-16-le")
        if err is not None:
            return None, "utf-16-le", 2, err
        return raw[2:].decode("utf-16-le", errors="strict"), "utf-16-le", 2, None
    if raw.startswith(b"\xfe\xff"):
        err = _validate_utf16_units(raw[2:], ">", "utf-16-be")
        if err is not None:
            return None, "utf-16-be", 2, err
        return raw[2:].decode("utf-16-be", errors="strict"), "utf-16-be", 2, None
    if raw.startswith(b"\xef\xbb\xbf"):
        encoding, bom_len, payload = "utf-8-sig", 3, raw[3:]
    else:
        encoding, bom_len, payload = "utf-8", 0, raw
    try:
        return payload.decode("utf-8", errors="strict"), encoding, bom_len, None
    except UnicodeDecodeError as exc:
        err = _fail(CODE_INVALID_UTF8, encoding, 0, bom_len + exc.start, exc.reason)
        return None, encoding, bom_len, err


def _find_tag_end(text: str, start: int) -> int:
    idx = start
    quote = ""
    length = len(text)
    while idx < length:
        ch = text[idx]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ('"', "'"):
            quote = ch
        elif ch == ">":
            return idx
        idx += 1
    return -1


def _extract_tag_name(text: str, start: int, end: int) -> str:
    idx = start
    while idx < end and text[idx] not in TAG_NAME_STOP:
        idx += 1
    return text[start:idx]


def _classify_doctype_or_entity(text: str, pos: int) -> tuple[str, int, str]:
    upper_head = text[pos : pos + 10].upper()
    if upper_head.startswith("<!ENTITY"):
        return CODE_ENTITY_FORBIDDEN, pos, "forbidden <!ENTITY declaration"
    if not upper_head.startswith("<!DOCTYPE"):
        return CODE_DOCTYPE_FORBIDDEN, pos, "forbidden DTD markup declaration"
    idx = pos + 9
    length = len(text)
    bracket_depth = 0
    while idx < length:
        if text.startswith("<!--", idx):
            end_c = text.find("-->", idx + 4)
            idx = length if end_c == -1 else end_c + 3
            continue
        if text[idx : idx + 8].upper() == "<!ENTITY":
            return CODE_ENTITY_FORBIDDEN, idx, "forbidden <!ENTITY inside <!DOCTYPE"
        ch = text[idx]
        if ch == "[":
            bracket_depth += 1
        elif ch == "]" and bracket_depth > 0:
            bracket_depth -= 1
        elif ch == ">" and bracket_depth == 0:
            break
        idx += 1
    return CODE_DOCTYPE_FORBIDDEN, pos, "forbidden <!DOCTYPE declaration"


def _skip_special_construct(text: str, pos: int) -> tuple[int, str | None]:
    if text.startswith("<!--", pos):
        end = text.find("-->", pos + 4)
        return (-1, "unclosed XML comment") if end == -1 else (end + 3, None)
    if text.startswith("<![CDATA[", pos):
        end = text.find("]]>", pos + 9)
        return (-1, "unclosed CDATA section") if end == -1 else (end + 3, None)
    if text.startswith("<?", pos):
        end = text.find("?>", pos + 2)
        return (-1, "unclosed processing instruction") if end == -1 else (end + 2, None)
    return pos, None


def _handle_closing_tag(
    text: str,
    pos: int,
    stack: list[str],
) -> tuple[int, str | None]:
    end = text.find(">", pos + 2)
    if end == -1:
        return -1, "unclosed closing tag"
    name = text[pos + 2 : end].strip()
    if not name or not stack or stack[-1] != name:
        expected = stack[-1] if stack else "<none>"
        return -1, f"mismatched closing tag </{name}>, expected </{expected}>"
    stack.pop()
    return end + 1, None


def _handle_opening_tag(
    text: str,
    pos: int,
    stack: list[str],
    max_depth: int,
) -> tuple[int, int, str | None, str | None]:
    end = _find_tag_end(text, pos + 1)
    if end == -1:
        return -1, len(stack), CODE_UNBALANCED_TAG, "unclosed opening tag"
    name = _extract_tag_name(text, pos + 1, end)
    if not name:
        return -1, len(stack), CODE_UNBALANCED_TAG, "empty tag name"
    is_self_closing = end > pos + 1 and text[end - 1] == "/"
    depth = len(stack) + 1
    if depth > max_depth:
        return -1, depth, CODE_DEPTH_EXCEEDED, f"nesting depth {depth} exceeds limit {max_depth}"
    if not is_self_closing:
        stack.append(name)
    return end + 1, depth, None, None


def _scan_xml_structure(
    text: str,
    encoding: str,
    bom_len: int,
    max_depth: int,
) -> XmlAuditResult:
    stack: list[str] = []
    max_depth_seen = 0
    saw_root = False
    pos = 0
    length = len(text)
    while pos < length:
        lt = text.find("<", pos)
        if lt == -1:
            break
        if text.startswith(("<!--", "<![CDATA[", "<?"), lt):
            next_pos, err_msg = _skip_special_construct(text, lt)
            if err_msg is not None:
                off = _char_to_byte_offset(text, lt, encoding, bom_len)
                return _fail(CODE_UNBALANCED_TAG, encoding, max_depth_seen, off, err_msg)
            pos = next_pos
            continue
        if text.startswith("<!", lt):
            code, char_idx, msg = _classify_doctype_or_entity(text, lt)
            off = _char_to_byte_offset(text, char_idx, encoding, bom_len)
            return _fail(code, encoding, max_depth_seen, off, msg)
        if text.startswith("</", lt):
            next_pos, err_msg = _handle_closing_tag(text, lt, stack)
            if err_msg is not None:
                off = _char_to_byte_offset(text, lt, encoding, bom_len)
                return _fail(CODE_UNBALANCED_TAG, encoding, max_depth_seen, off, err_msg)
            pos = next_pos
            continue
        next_pos, depth, err_code, err_msg = _handle_opening_tag(text, lt, stack, max_depth)
        if err_code is not None:
            off = _char_to_byte_offset(text, lt, encoding, bom_len)
            return _fail(err_code, encoding, max(max_depth_seen, depth), off, err_msg or "")
        saw_root = True
        max_depth_seen = max(max_depth_seen, depth)
        pos = next_pos
    if stack:
        off = _char_to_byte_offset(text, length, encoding, bom_len)
        return _fail(CODE_UNBALANCED_TAG, encoding, max_depth_seen, off, f"unclosed tag <{stack[-1]}>")
    if not saw_root:
        return _fail(CODE_UNBALANCED_TAG, encoding, 0, bom_len, "empty XML document: no root element")
    return XmlAuditResult(True, CODE_OK, encoding, max_depth_seen, None, "ok")


def audit_xml_bytes(raw: bytes, max_depth: int = DEFAULT_MAX_DEPTH) -> XmlAuditResult:
    if not isinstance(raw, (bytes, bytearray)):
        raise TypeError("raw must be bytes or bytearray")
    data = bytes(raw)
    text, encoding, bom_len, decode_err = _decode_raw_bytes(data)
    if decode_err is not None or text is None:
        return decode_err or _fail(CODE_INVALID_UTF8, encoding, 0, 0, "decode failed")
    ctrl_match = CONTROL_CHAR_RE.search(text)
    if ctrl_match is not None:
        ch = ctrl_match.group(0)
        off = _char_to_byte_offset(text, ctrl_match.start(), encoding, bom_len)
        return _fail(CODE_CONTROL_CHAR, encoding, 0, off, f"illegal control char 0x{ord(ch):02X}")
    return _scan_xml_structure(text, encoding, bom_len, max_depth)


def audit_xml_file(path: Path, max_depth: int = DEFAULT_MAX_DEPTH) -> XmlAuditResult:
    res = audit_xml_bytes(path.read_bytes(), max_depth=max_depth)
    return XmlAuditResult(res.ok, res.code, res.encoding, res.max_depth_seen, res.byte_offset, res.detail, str(path))


def audit_xml_directory(root: Path, max_depth: int = DEFAULT_MAX_DEPTH) -> list[XmlAuditResult]:
    xml_files = sorted(p for p in root.rglob("*.xml") if ".git" not in p.parts)
    return [audit_xml_file(p, max_depth=max_depth) for p in xml_files]


def _make_deep_xml(depth: int, tag: str = "n") -> bytes:
    return (f"<{tag}>" * depth + f"</{tag}>" * depth).encode("utf-8")


def build_nine_malicious_vectors() -> dict[str, tuple[bytes, str]]:
    billion_laughs = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE lolz ['
        b'<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">'
        b'<!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">'
        b']><lolz>&lol4;</lolz>'
    )
    element_xxe = (
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<foo>&xxe;</foo>"
    )
    attr_xxe = (
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "http://127.0.0.1/leak">]>'
        b'<foo attr="&xxe;"/>'
    )
    unreferenced_dtd = b'<!DOCTYPE config SYSTEM "http://evil.invalid/ext.dtd"><config/>'
    utf16_lone_high = (
        b"\xff\xfe"
        + "<root>".encode("utf-16-le")
        + b"\x00\xd8"
        + "</root>".encode("utf-16-le")
    )
    return {
        "billion_laughs": (billion_laughs, CODE_ENTITY_FORBIDDEN),
        "element_xxe": (element_xxe, CODE_ENTITY_FORBIDDEN),
        "attribute_xxe": (attr_xxe, CODE_ENTITY_FORBIDDEN),
        "unreferenced_dtd": (unreferenced_dtd, CODE_DOCTYPE_FORBIDDEN),
        "depth_300": (_make_deep_xml(300), CODE_DEPTH_EXCEEDED),
        "depth_1200": (_make_deep_xml(1200), CODE_DEPTH_EXCEEDED),
        "invalid_utf8": (b"<root>\xff\xfe\xc0\xaf</root>", CODE_INVALID_UTF8),
        "utf16_lone_surrogate": (utf16_lone_high, CODE_UTF16_SURROGATE),
        "control_char_nul_bel": (b"<root>\x00\x07</root>", CODE_CONTROL_CHAR),
    }


def _mutate_case(rng: random.Random, word: str) -> str:
    return "".join(ch.upper() if rng.random() < 0.5 else ch.lower() for ch in word)


def generate_xml_fuzz_sample(rng: random.Random, index: int) -> tuple[str, bytes, str]:
    kind = index % 9
    prefix = f"<!-- pad_{rng.randint(0, 999)} -->" if rng.random() < 0.4 else ""
    if kind == 0:
        layers = rng.randint(2, 6)
        ents = ['<!ENTITY e0 "boom">'] + [
            f'<!{_mutate_case(rng, "ENTITY")} e{i} "&e{i - 1};&e{i - 1};">' for i in range(1, layers)
        ]
        body = f'{prefix}<!{_mutate_case(rng, "DOCTYPE")} b [{"".join(ents)}]><b/>'
        return "fuzz_billion_laughs", body.encode("utf-8"), CODE_ENTITY_FORBIDDEN
    if kind == 1:
        dt = _mutate_case(rng, "DOCTYPE")
        en = _mutate_case(rng, "ENTITY")
        body = f'{prefix}<!{dt} x [<!{en} xxe SYSTEM "file:///etc/hosts">]><x>&xxe;</x>'
        return "fuzz_element_xxe", body.encode("utf-8"), CODE_ENTITY_FORBIDDEN
    if kind == 2:
        dt = _mutate_case(rng, "DOCTYPE")
        en = _mutate_case(rng, "ENTITY")
        body = f'{prefix}<!{dt} x [<!{en} xxe PUBLIC "-//X//Y" "http://x/y">]><x a="&xxe;"/>'
        return "fuzz_attr_xxe", body.encode("utf-8"), CODE_ENTITY_FORBIDDEN
    if kind == 3:
        dt = _mutate_case(rng, "DOCTYPE")
        body = f'{prefix}<!{dt} root SYSTEM "http://example.invalid/{index}.dtd"><root/>'
        return "fuzz_dtd", body.encode("utf-8"), CODE_DOCTYPE_FORBIDDEN
    if kind == 4:
        depth = rng.randint(257, 600)
        return "fuzz_depth", _make_deep_xml(depth, f"d{index % 7}"), CODE_DEPTH_EXCEEDED
    if kind == 5:
        bad = rng.choice([b"\x80", b"\xc0\xaf", b"\xed\xa0\x80", b"\xf5\x80\x80\x80", b"\xff"])
        return "fuzz_invalid_utf8", b"<r>" + bad + b"</r>", CODE_INVALID_UTF8
    if kind == 6:
        bom, endian, enc = rng.choice([(b"\xff\xfe", "<", "utf-16-le"), (b"\xfe\xff", ">", "utf-16-be")])
        surrogate = rng.randint(0xD800, 0xDFFF)
        raw = bom + "<r>".encode(enc) + struct.pack(f"{endian}H", surrogate) + "</r>".encode(enc)
        return "fuzz_utf16_surrogate", raw, CODE_UTF16_SURROGATE
    if kind == 7:
        ctrl = rng.choice([0x00, 0x01, 0x07, 0x08, 0x0B, 0x0C, 0x1B, 0x1F])
        return "fuzz_control_char", b"<r>" + bytes([ctrl]) + b"</r>", CODE_CONTROL_CHAR
    return "fuzz_unbalanced", f"{prefix}<a><b></a></b>".encode("utf-8"), CODE_UNBALANCED_TAG


def run_xml_fuzz_suite(
    count: int = 500,
    seed: int = 192,
    repro_dir: Path | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> FuzzRunReport:
    rng = random.Random(seed)
    start = time.perf_counter()
    code_counts: dict[str, int] = {}
    repro_paths: list[str] = []
    intercepted = 0
    escaped = 0
    for idx in range(count):
        name, payload, _expected = generate_xml_fuzz_sample(rng, idx)
        res = audit_xml_bytes(payload, max_depth=max_depth)
        code_counts[res.code] = code_counts.get(res.code, 0) + 1
        if not res.ok:
            intercepted += 1
            continue
        escaped += 1
        if repro_dir is not None:
            repro_dir.mkdir(parents=True, exist_ok=True)
            out_path = repro_dir / f"escape_{seed}_{idx:04d}_{name}.xml"
            out_path.write_bytes(payload)
            repro_paths.append(str(out_path))
    elapsed = time.perf_counter() - start
    return FuzzRunReport(count, intercepted, escaped, elapsed, code_counts, repro_paths)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-parse raw-byte XML static sanitizer & fuzzer")
    parser.add_argument("--scan-dir", type=Path, help="Recursively audit all *.xml files in directory")
    parser.add_argument("--fuzz", type=int, default=0, help="Run N deterministic malicious XML fuzz samples")
    parser.add_argument("--seed", type=int, default=192, help="PRNG seed for deterministic fuzzing")
    parser.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH, help="Maximum XML tag depth")
    parser.add_argument("--repro-dir", type=Path, default=None, help="Directory to dump escaped repro samples")
    args = parser.parse_args(argv)
    exit_code = 0
    if args.scan_dir is not None:
        results = audit_xml_directory(args.scan_dir, max_depth=args.max_depth)
        failed = [r for r in results if not r.ok]
        print(f"Scanned {len(results)} XML files: {len(results) - len(failed)} OK, {len(failed)} FAILED")
        for item in failed:
            print(f"  FAIL {item.path} code={item.code} offset={item.byte_offset} detail={item.detail}")
        if failed:
            exit_code = 1
    if args.fuzz > 0:
        rep = run_xml_fuzz_suite(args.fuzz, args.seed, args.repro_dir, args.max_depth)
        print(f"Fuzz {rep.total} samples in {rep.elapsed_sec:.3f}s: intercepted={rep.intercepted} escaped={rep.escaped}")
        if rep.escaped > 0:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
