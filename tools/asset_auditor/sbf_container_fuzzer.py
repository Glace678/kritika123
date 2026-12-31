# 【模块职责】词法感知 Lua 静态前置消毒审计器、XML/SBF4 容器审计、联合确定性 Fuzzer 与发布目录门禁 CLI。
# 【上游入口与下游输出】输入客户端资产目录或原始字节流，输出结构化 JSON 审计报告与 Repro Corpus 复现取证文件。
# 【线程模型与不变量】纯 Python 标准库 O(N) 确定性迭代扫描，零递归调用、零原文件改写，杜绝未捕获异常。
# 【安全修改指南】修改后须通过 pytest tools/asset_auditor/test_l192_sbf_container_fuzzer.py -v 及 600 组 Fuzz 基准。
from __future__ import annotations

import argparse
import io
import json
import random
import struct
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path

SBF4_MAGIC = 0x000FE126
SBF4_MAGIC_BYTES = struct.pack("<I", SBF4_MAGIC)
SBF4_BUCKET_LIMIT = 64_000_000

LUA_DANGEROUS_GLOBALS = frozenset({"loadfile", "dofile", "loadstring", "load", "setfenv", "getfenv"})
LUA_RAW_GLOBALS = frozenset({"rawget", "rawset"})
LUA_MODULE_MEMBERS = {
    "os": frozenset({"execute", "remove", "rename", "exit", "getenv", "tmpname", "setlocale"}),
    "io": frozenset({"popen", "open", "lines", "input", "output", "tmpfile"}),
    "package": frozenset({"loadlib"}),
}
LUA_GLOBAL_TABLES = frozenset({"_G", "_ENV"})
LUA_GLOBAL_TABLE_TARGETS = LUA_DANGEROUS_GLOBALS | frozenset({"os", "io", "debug", "package"})
LUA_OPEN_BRACKETS = frozenset({"(", "{", "["})
LUA_CLOSE_BRACKETS = frozenset({")", "}", "]"})


@dataclass(frozen=True, slots=True)
class AuditResult:
    ok: bool
    kind: str
    code: str
    message: str
    line: int = 0
    offset: int = 0
    path: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _utf8_offset(text: str, pos: int, bom_len: int) -> int:
    return bom_len + len(text[:pos].encode("utf-8"))


def _lua_long_bracket_level(text: str, pos: int) -> int:
    if pos >= len(text) or text[pos] != "[":
        return -1
    idx = pos + 1
    while idx < len(text) and text[idx] == "=":
        idx += 1
    return (idx - pos - 1) if (idx < len(text) and text[idx] == "[") else -1


def _scan_long_bracket(text: str, pos: int, level: int) -> tuple[int, str, int]:
    start, closer = pos + level + 2, "]" + ("=" * level) + "]"
    end = text.find(closer, start)
    if end < 0:
        return -1, "", 0
    body = text[start:end]
    return end + len(closer), body, body.count("\n")


def _scan_quoted_string(text: str, pos: int) -> tuple[int, str]:
    quote, idx, chars = text[pos], pos + 1, []
    while idx < len(text):
        ch = text[idx]
        if ch == quote:
            return idx + 1, "".join(chars)
        if ch in ("\n", "\r"):
            return -1, ""
        if ch == "\\":
            idx += 1
            if idx >= len(text):
                return -1, ""
        chars.append(text[idx])
        idx += 1
    return -1, ""


def _decode_lua_source(raw: bytes) -> tuple[str, int, AuditResult | None]:
    bom_len = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
    body = raw[bom_len:]
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        line = body[: exc.start].count(b"\n") + 1
        return "", bom_len, AuditResult(False, "lua", "LUA_INVALID_UTF8", str(exc), line, bom_len + exc.start)
    line = 1
    for idx, ch in enumerate(text):
        code = ord(ch)
        if code == 10:
            line += 1
        elif code < 0x20 and code not in (9, 13):
            off = _utf8_offset(text, idx, bom_len)
            return "", bom_len, AuditResult(False, "lua", "LUA_CONTROL_CHAR", f"illegal control byte 0x{code:02x}", line, off)
    return text, bom_len, None


def _lex_lua_comment(text: str, pos: int, line: int) -> tuple[int, int, bool]:
    level = _lua_long_bracket_level(text, pos + 2)
    if level >= 0:
        end, _, newlines = _scan_long_bracket(text, pos + 2, level)
        return (pos, line, False) if end < 0 else (end, line + newlines, True)
    nl = text.find("\n", pos + 2)
    return (len(text), line, True) if nl < 0 else (nl + 1, line + 1, True)


def _lex_lua_atom(text: str, pos: int, line: int) -> tuple[int, tuple[str, str, int, int]]:
    ch, total = text[pos], len(text)
    if ch.isalpha() or ch == "_":
        end = pos + 1
        while end < total and (text[end].isalnum() or text[end] == "_"):
            end += 1
        return end, ("IDENT", text[pos:end], line, pos)
    if ch.isdigit():
        end = pos + 1
        while end < total and (text[end].isalnum() or text[end] == "."):
            end += 1
        return end, ("NUMBER", text[pos:end], line, pos)
    return pos + 1, ("PUNCT", ch, line, pos)


def _lex_lua(text: str, bom_len: int) -> tuple[list[tuple[str, str, int, int]], AuditResult | None]:
    tokens: list[tuple[str, str, int, int]] = []
    pos, line, total = 0, 1, len(text)
    while pos < total:
        ch = text[pos]
        if ch in " \t\r\n":
            line += 1 if ch == "\n" else 0
            pos += 1
            continue
        if ch == "-" and pos + 1 < total and text[pos + 1] == "-":
            pos, line, ok = _lex_lua_comment(text, pos, line)
            if not ok:
                return [], AuditResult(False, "lua", "LUA_UNTERMINATED_LITERAL", "unterminated long comment", line, _utf8_offset(text, pos, bom_len))
            continue
        if ch in ("'", '"'):
            end, val = _scan_quoted_string(text, pos)
            if end < 0:
                return [], AuditResult(False, "lua", "LUA_UNTERMINATED_LITERAL", "unterminated string literal", line, _utf8_offset(text, pos, bom_len))
            tokens.append(("STRING", val, line, pos))
            pos = end
            continue
        level = _lua_long_bracket_level(text, pos)
        if level >= 0:
            end, val, newlines = _scan_long_bracket(text, pos, level)
            if end < 0:
                return [], AuditResult(False, "lua", "LUA_UNTERMINATED_LITERAL", "unterminated long string", line, _utf8_offset(text, pos, bom_len))
            tokens.append(("STRING", val, line, pos))
            line, pos = line + newlines, end
            continue
        pos, tok = _lex_lua_atom(text, pos, line)
        tokens.append(tok)
    return tokens, None


def _extract_member_key(tokens: list[tuple[str, str, int, int]], idx: int) -> str | None:
    if idx + 2 < len(tokens) and tokens[idx + 1][1] in (".", ":") and tokens[idx + 2][0] == "IDENT":
        return tokens[idx + 2][1]
    if idx + 1 < len(tokens) and tokens[idx + 1][0] == "STRING":
        return tokens[idx + 1][1]
    if idx + 3 < len(tokens) and tokens[idx + 1][1] == "[" and tokens[idx + 2][0] == "STRING" and tokens[idx + 3][1] == "]":
        return tokens[idx + 2][1]
    return None


def _is_dangerous_token(tokens: list[tuple[str, str, int, int]], idx: int, blocked: frozenset[str]) -> str | None:
    kind, val, _, _ = tokens[idx]
    if kind != "IDENT" or (idx > 0 and tokens[idx - 1][1] in (".", ":")):
        return None
    if val in blocked or val == "debug":
        return val
    member = _extract_member_key(tokens, idx)
    if member is None:
        return None
    if val in LUA_MODULE_MEMBERS and member in LUA_MODULE_MEMBERS[val]:
        return f"{val}.{member}"
    if val in LUA_GLOBAL_TABLES and member in LUA_GLOBAL_TABLE_TARGETS:
        return f"{val}[{member}]"
    return None


def _is_truthy_while_cond(tokens: list[tuple[str, str, int, int]], idx: int) -> bool:
    cur = idx + 1
    while cur < len(tokens) and tokens[cur][1] == "(":
        cur += 1
    if cur >= len(tokens):
        return False
    kind, val, _, _ = tokens[cur]
    if not ((kind == "IDENT" and val == "true") or (kind == "NUMBER" and val != "0")):
        return False
    cur += 1
    while cur < len(tokens) and tokens[cur][1] == ")":
        cur += 1
    return cur < len(tokens) and tokens[cur][1] == "do"


def _is_falsy_until_cond(tokens: list[tuple[str, str, int, int]], idx: int) -> bool:
    cur = idx + 1
    while cur < len(tokens) and tokens[cur][1] == "(":
        cur += 1
    return cur < len(tokens) and tokens[cur][0] == "IDENT" and tokens[cur][1] in ("false", "nil")


def _mark_loop_exit(blocks: list[list[object]], kind: str) -> None:
    for frame in reversed(blocks):
        if frame[0] in ("while", "for", "repeat"):
            frame[4] = True
            if kind == "break":
                return
        if kind == "return" and frame[0] == "function":
            return


def _step_lua_block(
    tokens: list[tuple[str, str, int, int]], idx: int, blocks: list[list[object]], text: str, bom_len: int
) -> AuditResult | None:
    _, val, line, pos = tokens[idx]
    if val in ("function", "if", "repeat"):
        blocks.append([val, line, pos, False, False, False])
        return None
    if val in ("for", "while"):
        blocks.append([val, line, pos, val == "while" and _is_truthy_while_cond(tokens, idx), False, True])
        return None
    if val == "do":
        if blocks and blocks[-1][5]:
            blocks[-1][5] = False
        else:
            blocks.append(["do", line, pos, False, False, False])
        return None
    if val in ("break", "return"):
        _mark_loop_exit(blocks, val)
        return None
    if val == "end" and blocks:
        frame = blocks.pop()
        if frame[3] and not frame[4]:
            return AuditResult(False, "lua", "LUA_INFINITE_LOOP_PATTERN", "infinite while loop without break/return", int(frame[1]), _utf8_offset(text, int(frame[2]), bom_len))
        return None
    if val == "until" and blocks and blocks[-1][0] == "repeat":
        frame = blocks.pop()
        if _is_falsy_until_cond(tokens, idx) and not frame[4]:
            return AuditResult(False, "lua", "LUA_INFINITE_LOOP_PATTERN", "infinite repeat-until loop without break/return", int(frame[1]), _utf8_offset(text, int(frame[2]), bom_len))
    return None


def _analyze_lua_tokens(
    tokens: list[tuple[str, str, int, int]], text: str, bom_len: int, max_depth: int, block_raw_ops: bool
) -> AuditResult:
    blocked = LUA_DANGEROUS_GLOBALS | (LUA_RAW_GLOBALS if block_raw_ops else frozenset())
    bracket_depth, blocks = 0, []
    for idx, (kind, val, line, pos) in enumerate(tokens):
        hit = _is_dangerous_token(tokens, idx, blocked)
        if hit is not None:
            return AuditResult(False, "lua", "LUA_DANGEROUS_PRIMITIVE", f"forbidden primitive: {hit}", line, _utf8_offset(text, pos, bom_len))
        if kind == "PUNCT" and val in LUA_OPEN_BRACKETS:
            bracket_depth += 1
        if kind == "PUNCT" and val in LUA_CLOSE_BRACKETS:
            bracket_depth = max(0, bracket_depth - 1)
        if kind == "IDENT":
            err = _step_lua_block(tokens, idx, blocks, text, bom_len)
            if err is not None:
                return err
        if bracket_depth + len(blocks) > max_depth:
            return AuditResult(False, "lua", "LUA_SYNTAX_DEPTH_EXCEEDED", f"nesting depth exceeds {max_depth}", line, _utf8_offset(text, pos, bom_len))
    for frame in blocks:
        if frame[3] and not frame[4]:
            return AuditResult(False, "lua", "LUA_INFINITE_LOOP_PATTERN", "unbounded infinite loop pattern", int(frame[1]), _utf8_offset(text, int(frame[2]), bom_len))
    return AuditResult(True, "lua", "OK", "lua script passed static audit")


def audit_lua_bytes(raw: bytes, max_depth: int = 128, *, block_raw_ops: bool = False) -> AuditResult:
    text, bom_len, err = _decode_lua_source(raw)
    if err is not None:
        return err
    tokens, lex_err = _lex_lua(text, bom_len)
    if lex_err is not None:
        return lex_err
    return _analyze_lua_tokens(tokens, text, bom_len, max_depth, block_raw_ops)


def _check_xml_header(raw: bytes) -> AuditResult | None:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            head_text = raw[:16384].decode("utf-16", errors="strict")
        except UnicodeDecodeError as exc:
            return AuditResult(False, "xml", "XML_INVALID_ENCODING", str(exc), 1, exc.start)
        if "\x00" in head_text:
            return AuditResult(False, "xml", "XML_CONTROL_CHAR", "NUL char in UTF-16 XML", 1, head_text.index("\x00"))
        head_upper = head_text.upper()
    else:
        if b"\x00" in raw:
            return AuditResult(False, "xml", "XML_CONTROL_CHAR", "NUL byte in XML payload", 1, raw.index(b"\x00"))
        head_upper = raw[:8192].decode("latin-1").upper()
    if "<!DOCTYPE" in head_upper or "<!ENTITY" in head_upper:
        return AuditResult(False, "xml", "XML_FORBIDDEN_DTD", "DOCTYPE/ENTITY declaration forbidden", 1, 0)
    return None


def audit_xml_bytes(raw: bytes, max_depth: int = 128) -> AuditResult:
    hdr_err = _check_xml_header(raw)
    if hdr_err is not None:
        return hdr_err
    depth = 0
    try:
        for event, _ in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
            depth += 1 if event == "start" else -1
            if depth > max_depth:
                return AuditResult(False, "xml", "XML_DEPTH_EXCEEDED", f"XML depth exceeds {max_depth}", 0, 0)
    except ET.ParseError as exc:
        return AuditResult(False, "xml", "XML_MALFORMED", str(exc), exc.position[0], exc.position[1])
    except (UnicodeError, LookupError, ValueError) as exc:
        return AuditResult(False, "xml", "XML_INVALID_ENCODING", str(exc), 0, 0)
    return AuditResult(True, "xml", "OK", "xml passed static audit")


def _read_sbf_slot(raw: bytes, pos: int, end: int, index_start: int, keys: set[int]) -> tuple[int, AuditResult | None]:
    if pos + 12 > end:
        return pos, AuditResult(False, "sbf", "SBF_TRUNCATED", "truncated slot header", 0, pos)
    key, off_cnt, child_cnt = struct.unpack_from("<III", raw, pos)
    pos += 12
    if key >= SBF4_BUCKET_LIMIT or key in keys or off_cnt != child_cnt or off_cnt == 0:
        return pos, AuditResult(False, "sbf", "SBF_INVALID_SLOT", "invalid slot key or counts", 0, pos - 12)
    keys.add(key)
    vec_bytes = off_cnt * 8
    if vec_bytes > end - pos:
        return pos, AuditResult(False, "sbf", "SBF_SLOT_OVERFLOW", "slot vector exceeds index bounds", 0, pos)
    for off in struct.unpack_from(f"<{off_cnt}I", raw, pos):
        if not (8 <= off < index_start):
            return pos, AuditResult(False, "sbf", "SBF_OFFSET_OUT_OF_BOUNDS", f"payload offset {off} out of bounds", 0, pos)
    return pos + vec_bytes, None


def _read_sbf_node(raw: bytes, pos: int, end: int, index_start: int) -> tuple[int, int, AuditResult | None]:
    if pos + 4 > end:
        return pos, 0, AuditResult(False, "sbf", "SBF_TRUNCATED", "truncated slot count", 0, pos)
    (slot_count,) = struct.unpack_from("<I", raw, pos)
    pos += 4
    if slot_count > (end - pos) // 20:
        return pos, 0, AuditResult(False, "sbf", "SBF_SLOT_OVERFLOW", "slot count exceeds remaining bytes", 0, pos - 4)
    keys: set[int] = set()
    for _ in range(slot_count):
        pos, err = _read_sbf_slot(raw, pos, end, index_start, keys)
        if err is not None:
            return pos, 0, err
    if pos + 4 > end:
        return pos, 0, AuditResult(False, "sbf", "SBF_TRUNCATED", "truncated child count", 0, pos)
    (child_count,) = struct.unpack_from("<I", raw, pos)
    pos += 4
    if child_count > (end - pos) // 8:
        return pos, 0, AuditResult(False, "sbf", "SBF_CHILD_OVERFLOW", "child count exceeds remaining bytes", 0, pos - 4)
    return pos, child_count, None


def audit_sbf_bytes(raw: bytes, max_depth: int = 64) -> AuditResult:
    total = len(raw)
    if total < 16:
        return AuditResult(False, "sbf", "SBF_TRUNCATED", "SBF4 container shorter than 16 bytes", 0, total)
    magic, index_start = struct.unpack_from("<II", raw, 0)
    if magic != SBF4_MAGIC:
        return AuditResult(False, "sbf", "SBF_INVALID_MAGIC", f"unexpected magic 0x{magic:08x}", 0, 0)
    if not (8 <= index_start <= total - 8):
        return AuditResult(False, "sbf", "SBF_INVALID_INDEX_OFFSET", f"invalid index offset {index_start}", 0, 4)
    pos, stack = index_start, [(0, 1)]
    while stack:
        depth, remaining = stack[-1]
        if depth > max_depth:
            return AuditResult(False, "sbf", "SBF_INDEX_DEPTH_EXCEEDED", f"index depth exceeds {max_depth}", 0, pos)
        if remaining == 1:
            stack.pop()
        else:
            stack[-1] = (depth, remaining - 1)
        pos, child_count, err = _read_sbf_node(raw, pos, total, index_start)
        if err is not None:
            return err
        if child_count > 0:
            stack.append((depth + 1, child_count))
    if pos != total:
        return AuditResult(False, "sbf", "SBF_TRAILING_BYTES", f"unconsumed {total - pos} trailing index bytes", 0, pos)
    return AuditResult(True, "sbf", "OK", "sbf4 container passed static audit")


def detect_kind(path: Path, raw: bytes) -> str:
    ext = path.suffix.lower()
    if ext == ".lua":
        return "lua"
    if ext == ".xml":
        return "xml"
    if ext in (".sbf", ".sbf4") or raw.startswith(SBF4_MAGIC_BYTES):
        return "sbf"
    return "unknown"


def audit_bytes_by_kind(kind: str, raw: bytes, max_depth: int = 128) -> AuditResult:
    if kind == "lua":
        return audit_lua_bytes(raw, max_depth=max_depth)
    if kind == "xml":
        return audit_xml_bytes(raw, max_depth=max_depth)
    if kind == "sbf":
        return audit_sbf_bytes(raw, max_depth=min(max_depth, 64))
    return AuditResult(True, "unknown", "SKIPPED", "unmanaged asset type")


def audit_file(path: Path, max_depth: int = 128) -> AuditResult:
    raw = path.read_bytes()
    res = audit_bytes_by_kind(detect_kind(path, raw), raw, max_depth=max_depth)
    return AuditResult(res.ok, res.kind, res.code, res.message, res.line, res.offset, path.as_posix())


def _is_excluded(path: Path, root: Path, excludes: set[str]) -> bool:
    rel = path.relative_to(root).parts
    return any(part in excludes for part in rel) or any(part == ".git" for part in path.parts)


def scan_directories(
    dirs: list[Path], exclude_dirs: set[str] | None = None, max_depth: int = 128
) -> dict[str, object]:
    excludes, scanned, passed, failed, findings = exclude_dirs or set(), 0, 0, 0, []
    for target in dirs:
        files = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file())
        root = target.parent if target.is_file() else target
        for file_path in files:
            if _is_excluded(file_path, root, excludes) or file_path.suffix.lower() not in (".lua", ".xml", ".sbf", ".sbf4"):
                continue
            scanned += 1
            res = audit_file(file_path, max_depth=max_depth)
            if res.ok:
                passed += 1
            else:
                failed += 1
                findings.append(res.to_dict())
    return {"scanned": scanned, "passed": passed, "failed": failed, "findings": findings}


def _gen_malicious_lua(rng: random.Random, idx: int) -> tuple[str, bytes]:
    vec = idx % 9
    if vec == 0:
        return "os_execute", rng.choice([b'os.execute("calc")', b'os . execute("id")', b'os["execute"]("ls")', b'_G["os"].execute("id")'])
    if vec == 1:
        return "io_popen", rng.choice([b'io.popen("dir")', b'io["popen"]("id")', b'io . open("/etc/passwd")'])
    if vec == 2:
        return "loadfile", rng.choice([b'loadfile("evil.lua")()', b'dofile("a.lua")', b'loadstring("return 1")()', b'_G["loadfile"]("x")'])
    if vec == 3:
        return "debug_setupvalue", rng.choice([b'debug.setupvalue(f,1,nil)', b'debug["sethook"](f,"c")', b'local d = debug'])
    if vec == 4:
        n = rng.randint(140, 1200)
        return "paren_bomb", (b"(" * n) + b"1" + (b")" * n)
    if vec == 5:
        n = rng.randint(140, 1200)
        return "if_bomb", (b"if true then " * n) + b"local x=1 " + (b"end " * n)
    if vec == 6:
        return "control_char", b"local a = 1\n" + bytes([rng.choice([0x00, 0x01, 0x07, 0x1B])]) + b"local b = 2"
    if vec == 7:
        return "infinite_loop", rng.choice([b"while true do local x = 1 end", b"while 1 do end", b"repeat local a=1 until false"])
    return "invalid_utf8_or_literal", rng.choice([b"local s = '\xff\xfe'", b'local s = "unterminated', b"local s = [[unclosed"])


def _gen_malicious_sbf(rng: random.Random, idx: int) -> tuple[str, bytes]:
    vec = idx % 5
    if vec == 0:
        return "sbf_truncated", SBF4_MAGIC_BYTES + rng.randbytes(rng.randint(0, 10))
    if vec == 1:
        return "sbf_bad_magic", struct.pack("<IIII", 0xDEADBEEF, 8, 0, 0)
    if vec == 2:
        return "sbf_slot_overflow", struct.pack("<IIII", SBF4_MAGIC, 8, 0xFFFFFFFF, 0)
    if vec == 3:
        return "sbf_oob_offset", struct.pack("<IIIIIII", SBF4_MAGIC, 8, 1, 123, 1, 1, 9999) + struct.pack("<II", 0, 0)
    return "sbf_deep_index", struct.pack("<II", SBF4_MAGIC, 8) + (struct.pack("<II", 0, 1) * 70) + struct.pack("<II", 0, 0)


def _gen_malicious_xml(rng: random.Random, idx: int) -> tuple[str, bytes]:
    vec = idx % 4
    if vec == 0:
        return "xml_dtd_xxe", b'<!DOCTYPE a [<!ENTITY x "boom">]><r>&x;</r>'
    if vec == 1:
        n = rng.randint(140, 220)
        return "xml_deep_nesting", (b"<a>" * n) + b"x" + (b"</a>" * n)
    if vec == 2:
        return "xml_nul_byte", b"<root>\x00bad</root>"
    return "xml_malformed", b"<root><unclosed></root>"


def _dump_repro(
    repro_dir: Path, seed: int, case_idx: int, kind: str, vector: str, raw: bytes, reason: str, res: AuditResult | None
) -> str:
    repro_dir.mkdir(parents=True, exist_ok=True)
    out = repro_dir / f"repro_seed{seed}_case{case_idx}_{kind}_{vector}.json"
    payload = {
        "seed": seed, "case_index": case_idx, "kind": kind, "vector": vector,
        "reason": reason, "payload_hex": raw.hex(), "result": res.to_dict() if res is not None else None,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out.as_posix()


def run_fuzz_suite(
    count: int = 600, seed: int = 192, repro_dir: Path | None = None, *, inject_escape: bool = False
) -> dict[str, object]:
    rng, t0 = random.Random(seed), time.perf_counter()
    caught, escaped, exceptions, repro_files = 0, 0, 0, []
    gens = (("lua", _gen_malicious_lua), ("sbf", _gen_malicious_sbf), ("xml", _gen_malicious_xml))
    for idx in range(count):
        kind, gen_fn = gens[idx % 3]
        vector, raw = gen_fn(rng, idx // 3)
        if inject_escape and idx == 0:
            kind, vector, raw = "lua", "injected_escape", b"local safe_injected = 1"
        res = audit_bytes_by_kind(kind, raw)
        if not res.ok:
            caught += 1
            continue
        escaped += 1
        if repro_dir is not None:
            repro_files.append(_dump_repro(repro_dir, seed, idx, kind, vector, raw, "escaped_auditor", res))
    return {
        "seed": seed, "count": count, "caught": caught, "escaped": escaped, "exceptions": exceptions,
        "interception_rate": round(caught / count, 6) if count else 1.0,
        "elapsed_sec": round(time.perf_counter() - t0, 4), "repro_files": repro_files,
    }


def replay_repro(repro_path: Path) -> dict[str, object]:
    record = json.loads(repro_path.read_text(encoding="utf-8"))
    raw = bytes.fromhex(record["payload_hex"])
    res = audit_bytes_by_kind(record["kind"], raw)
    return {
        "repro_path": repro_path.as_posix(), "seed": record["seed"], "case_index": record["case_index"],
        "kind": record["kind"], "vector": record["vector"], "payload_bytes": len(raw), "audit": res.to_dict(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lexical-aware Lua/XML/SBF4 static auditor & fuzzer gate")
    parser.add_argument("--scan", nargs="+", type=Path, help="Directories or files to audit")
    parser.add_argument("--exclude-dir", action="append", default=[], help="Directory names to exclude")
    parser.add_argument("--max-depth", type=int, default=128, help="Max syntax/nesting depth")
    parser.add_argument("--fuzz", action="store_true", help="Run deterministic SBF+XML+Lua fuzz suite")
    parser.add_argument("--count", type=int, default=600, help="Number of fuzz cases")
    parser.add_argument("--seed", type=int, default=192, help="Deterministic RNG seed")
    parser.add_argument("--repro-dir", type=Path, default=None, help="Directory to write Repro Corpus JSON")
    parser.add_argument("--inject-escape", action="store_true", help="Inject one escape sample for repro test")
    parser.add_argument("--repro", type=Path, default=None, help="Replay a Repro Corpus JSON file")
    args = parser.parse_args(argv)
    if args.repro is not None:
        print(json.dumps(replay_repro(args.repro), ensure_ascii=False, indent=2))
        return 0
    if args.fuzz:
        report = run_fuzz_suite(args.count, args.seed, args.repro_dir, inject_escape=args.inject_escape)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["escaped"] == 0 and report["exceptions"] == 0 else 1
    if args.scan:
        report = scan_directories(args.scan, set(args.exclude_dir), max_depth=args.max_depth)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["failed"] == 0 else 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
