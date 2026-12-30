# 【模块职责】按物理字节序读取 XML，保留声明与原始内容，不修复字段。
# 【上游入口与下游输出】SBF4 清单与地图描述符共用只读 XML 入口。
# 【线程模型与不变量】纯只读解析；四字节序必须与声明一致，未标记序不能猜测。
# 【安全修改指南】改变编码时同步运行 SBF4 与地图描述符原有声明反例。
from hashlib import sha256
import re
import xml.etree.ElementTree as ET


FOUR_BYTE_XML = {
    b"\xff\xfe\x00\x00": ("utf-32-le", 4),
    b"\x00\x00\xfe\xff": ("utf-32-be", 4),
    b"<\x00\x00\x00": ("utf-32-le", 0),
    b"\x00\x00\x00<": ("utf-32-be", 0),
}
XML_PROLOG = re.compile(r"^<\?xml\s+[^?]*\?>")
XML_ENCODING = re.compile(r"""\bencoding\s*=\s*(["'])([A-Za-z][A-Za-z0-9_.-]*)\1""")


def parse_four_byte_xml(raw, codec, bom_size):
    # XML parsers that lack a four-byte byte stream can still check the exact Unicode document.
    text = raw[bom_size:].decode(codec)
    prolog = XML_PROLOG.match(text)
    encoding = XML_ENCODING.search(prolog[0]) if prolog else None
    declared = encoding[2].lower() if encoding else None
    endian = codec.replace("32-", "32")
    if declared != endian and not (bom_size and declared in (None, "utf-32")):
        raise ValueError("UTF-32 XML needs a matching byte order or a matching BOM")
    return ET.fromstring(text)


def plain_document(raw: bytes) -> ET.Element:
    """A retained manifest is read unchanged: never repair its XML or infer field types."""
    four_byte = FOUR_BYTE_XML.get(raw[:4])
    if four_byte:
        return parse_four_byte_xml(raw, *four_byte)
    return ET.fromstring(raw)


# Only the witnessed source has a redundant '<' immediately before a legal comment.
# Its physical byte difference is one UTF-16 code unit; all XML field values are retained.
RETURNING_COMMENT_SOURCE = "d519d66947ce1ca19c3a9523f25ecf91cf205cec0ec7f6e74a927f87b5e755b2"


def normalize_known_comment(text, raw, counts):
    if "<<!--" in text and sha256(raw).hexdigest() == RETURNING_COMMENT_SOURCE:
        counts["duplicate_comment_opener"] += 1
        return text.replace("<<!--", "<!--", 1)
    return text

# The exact authored EnchantInfo closes both wrappers before its final 45 complete items.
ENCHANT_PREMATURE_CLOSE_SOURCE = "dd6d87120f0e7fb343528fe102bcf6d737e5658b89f24bdec4dc6f89990c7eb9"
ENCHANT_CLOSING_PAIR = "\t</EnchantInfo>\r\n</allm>\r\n"


def normalize_known_enchant_root(text, raw, counts):
    if ENCHANT_CLOSING_PAIR not in text or sha256(raw).hexdigest() != ENCHANT_PREMATURE_CLOSE_SOURCE:
        return text
    before, tail = text.split(ENCHANT_CLOSING_PAIR, 1)
    counts["enchant_premature_root_close"] += 1
    return before + tail + ENCHANT_CLOSING_PAIR
