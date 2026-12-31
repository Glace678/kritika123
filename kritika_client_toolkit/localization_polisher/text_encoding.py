# 【模块职责】集中检测本地化文本的编码可逆性、代理项、BOM、隐形控制符与乱码特征。
# 【上游入口与下游输出】供 direct.py、catalog.py 与离线字节流审计调用，输出异常或确定性诊断字典。
# 【线程模型与不变量】纯函数无全局可变状态；零误报放行中文间隔号“·”、全角标点与字面转义“\n”。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整规则后须运行 localization_polisher 全量单测与 test_l155_*.py。

import codecs
import unicodedata
import re

UTF8_BOM = b"\xef\xbb\xbf"
UTF32_LE_BOM = b"\xff\xfe\x00\x00"
UTF32_BE_BOM = b"\x00\x00\xfe\xff"
UTF16_LE_BOM = b"\xff\xfe"
UTF16_BE_BOM = b"\xfe\xff"

BOM_SIGNATURES = (
    (UTF32_LE_BOM, "utf-32-le", "utf32_le_bom"),
    (UTF32_BE_BOM, "utf-32-be", "utf32_be_bom"),
    (UTF16_LE_BOM, "utf-16-le", "utf16_le_bom"),
    (UTF16_BE_BOM, "utf-16-be", "utf16_be_bom"),
    (UTF8_BOM, "utf-8", "utf8_bom"),
)

MOJIBAKE_SIGNATURES = ("锟斤拷", "烫烫烫", "屯屯屯", "锘?")
LATIN1_EXT_RUN = re.compile(r"[\u00a1-\u00ff]{3,}")
UTF8_AS_LATIN1_PAIR = re.compile(r"[\u00c2-\u00c3][\u00a0-\u00bf]")


def _classify_codepoint(cp, *, allow_newline):
    if 0xD800 <= cp <= 0xDFFF:
        return "lone_surrogate"
    if cp == 0xFFFD:
        return "replacement_char"
    if cp == 0xFEFF:
        return "inline_bom"
    if 0x200B <= cp <= 0x200F:
        return "zero_width_format"
    if 0x202A <= cp <= 0x202E:
        return "bidi_override"
    if 0x2060 <= cp <= 0x206F:
        return "invisible_format"
    if cp == 0x0A and allow_newline:
        return None
    if cp <= 0x1F or cp == 0x7F:
        return "c0_control"
    if 0x80 <= cp <= 0x9F:
        return "c1_control"
    if 0xE000 <= cp <= 0xF8FF:
        return "private_use_area"
    return None


def _check_roundtrip(text):
    for encoding in ("utf-8", "utf-16-le"):
        try:
            rebuilt = text.encode(encoding, errors="strict").decode(encoding, errors="strict")
        except UnicodeError as exc:
            raise ValueError(f"Encoding round-trip failed ({encoding}): {exc}") from exc
        if rebuilt != text:
            raise ValueError(f"Encoding round-trip mismatch ({encoding})")


def _check_mojibake(text):
    for signature in MOJIBAKE_SIGNATURES:
        idx = text.find(signature)
        if idx != -1:
            raise ValueError(f"Pollution [mojibake_signature] at index {idx}: {signature!r}")
    for match in LATIN1_EXT_RUN.finditer(text):
        segment = match.group(0)
        if not all(ch == "\u00b7" for ch in segment):
            raise ValueError(f"Pollution [mojibake_latin1_run] at index {match.start()}: {segment!r}")
    pair_match = UTF8_AS_LATIN1_PAIR.search(text)
    if pair_match is not None:
        raise ValueError(
            f"Pollution [mojibake_utf8_latin1] at index {pair_match.start()}: {pair_match.group(0)!r}"
        )


def check_text_cleanliness(text, *, allow_newline=False):
    if not isinstance(text, str):
        raise ValueError("Text cleanliness check requires str input")
    for idx, ch in enumerate(text):
        cp = ord(ch)
        kind = _classify_codepoint(cp, allow_newline=allow_newline)
        if kind is not None:
            raise ValueError(f"Pollution [{kind}] at index {idx}: U+{cp:04X}")
    _check_roundtrip(text)
    _check_mojibake(text)
    return text


def _detect_bom(data):
    for prefix, bom_name, issue_kind in BOM_SIGNATURES:
        if data.startswith(prefix):
            return prefix, bom_name, issue_kind
    return b"", None, None


def _collect_invalid_utf8_spans(data):
    spans = []
    pos = 0
    length = len(data)
    while pos < length:
        if data[pos] < 0x80:
            pos += 1
            continue
        run_end = pos
        while run_end < length and data[run_end] >= 0x80:
            run_end += 1
        try:
            data[pos:run_end].decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            spans.append((pos + exc.start, run_end))
        pos = run_end
    return spans


def _probe_legacy_encodings(data, spans):
    matched = []
    for enc in ("cp949", "gbk"):
        try:
            data.decode(enc, errors="strict")
            matched.append(enc)
            continue
        except UnicodeDecodeError:
            pass
        if spans and _spans_decode_with(data, spans, enc):
            matched.append(enc)
    return matched


def _spans_decode_with(data, spans, encoding):
    for start, end in spans:
        chunk = data[start:end]
        if not chunk:
            continue
        try:
            chunk.decode(encoding, errors="strict")
        except UnicodeDecodeError:
            return False
    return True


def _audit_leading_bom(prefix, bom_name, issue_kind, payload, expected_codec, allow_leading_utf8_bom):
    second_prefix, second_bom, _ = _detect_bom(payload)
    if second_prefix:
        merged = f"double-{bom_name}" if second_bom == bom_name else "double-bom"
        return merged, [{
            "kind": "double_bom",
            "offset": len(prefix),
            "detail": f"Consecutive BOMs: {bom_name} followed by {second_bom}",
        }]
    if bom_name == "utf-8" and not allow_leading_utf8_bom:
        return bom_name, [{
            "kind": "unexpected_utf8_bom",
            "offset": 0,
            "detail": "Leading UTF-8 BOM is disallowed",
        }]
    if bom_name != expected_codec:
        return bom_name, [{
            "kind": issue_kind,
            "offset": 0,
            "detail": f"BOM {bom_name} conflicts with expected {expected_codec}",
        }]
    return bom_name, []


def _audit_bom_and_payload(data, expected_codec, allow_leading_utf8_bom):
    issues = []
    prefix, bom_name, issue_kind = _detect_bom(data)
    payload = data[len(prefix):]
    if prefix:
        bom_name, leading_issues = _audit_leading_bom(
            prefix, bom_name, issue_kind, payload, expected_codec, allow_leading_utf8_bom
        )
        issues.extend(leading_issues)
    inline_pos = payload.find(UTF8_BOM)
    if expected_codec == "utf-8" and inline_pos != -1 and not (prefix and inline_pos == 0):
        issues.append({
            "kind": "inline_bom",
            "offset": len(prefix) + inline_pos,
            "detail": "Inline UTF-8 BOM found inside byte stream",
        })
    return bom_name, payload, issues


def _diagnose_decode_failure(payload, decode_codec, exc):
    issue_kind = "invalid_utf8_bytes" if decode_codec == "utf-8" else "invalid_encoded_bytes"
    issues = [{"kind": issue_kind, "offset": exc.start, "detail": str(exc)}]
    if decode_codec != "utf-8":
        return f"invalid-{decode_codec}", issues
    spans = _collect_invalid_utf8_spans(payload)
    legacy = _probe_legacy_encodings(payload, spans)
    if not legacy:
        return "invalid-utf-8", issues
    detected = legacy[0] if len(legacy) == 1 else "mixed-cp949-gbk"
    issues.append({
        "kind": "suspected_cp949_or_gbk",
        "offset": exc.start,
        "detail": f"Invalid UTF-8 bytes match legacy encoding(s): {', '.join(legacy)}",
    })
    return detected, issues


def _decode_and_check_roundtrip(payload, decode_codec, initial_detected):
    try:
        decoded = payload.decode(decode_codec, errors="strict")
    except UnicodeDecodeError as exc:
        detected, issues = _diagnose_decode_failure(payload, decode_codec, exc)
        return False, detected, issues
    reversible = decoded.encode(decode_codec, errors="strict") == payload
    if reversible:
        return True, initial_detected, []
    return False, initial_detected, [{
        "kind": "non_reversible_roundtrip",
        "offset": 0,
        "detail": f"Byte stream is not round-trip reversible under {decode_codec}",
    }]


def audit_raw_bytes(raw_bytes, expected_encoding="utf-8", *, allow_leading_utf8_bom=True):
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValueError("audit_raw_bytes requires bytes or bytearray input")
    data = bytes(raw_bytes)
    expected_codec = codecs.lookup(expected_encoding).name
    bom_name, payload, issues = _audit_bom_and_payload(data, expected_codec, allow_leading_utf8_bom)
    detected = bom_name if bom_name and bom_name != "utf-8" else expected_codec
    if bom_name == "utf-8":
        detected = "utf-8-sig"
    if expected_codec == "utf-8" and not bom_name and b"\x00" in payload:
        issues.append({
            "kind": "null_byte_in_utf8",
            "offset": payload.find(b"\x00"),
            "detail": "NUL byte detected in UTF-8 stream (possible BOM-less UTF-16)",
        })
    is_wide_bom = bool(bom_name and bom_name.startswith(("utf-16", "utf-32")))
    decode_codec = bom_name if is_wide_bom else expected_codec
    reversible, detected, decode_issues = _decode_and_check_roundtrip(payload, decode_codec, detected)
    issues.extend(decode_issues)
    bom_mismatch = any(
        item["kind"] in ("utf16_le_bom", "utf16_be_bom", "utf32_le_bom", "utf32_be_bom")
        for item in issues
    )
    return {
        "ok": len(issues) == 0,
        "expected_encoding": expected_codec,
        "detected_encoding": detected,
        "bom": bom_name,
        "reversible": reversible and not bom_mismatch,
        "issues": issues,
    }


def is_punctuation_only(value):
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return False
    return all(unicodedata.category(ch)[0] in ("P", "S") for ch in stripped if not ch.isspace())


def find_encoding_violations(value, *, forbid_quote=False):
    if not isinstance(value, str):
        return ["non_string_value"]
    reasons = []
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        reasons.append("invalid_utf8_surrogate")
    if "\ufffd" in value:
        reasons.append("replacement_char")
    if "\u25a1" in value:
        reasons.append("tofu_box")
    if "\ufeff" in value:
        reasons.append("embedded_bom")
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value):
        reasons.append("control_character")
    if forbid_quote and '"' in value:
        reasons.append("unescaped_quote")
    return reasons
