# 【模块职责】从普通自有XML中提取保持完全字段语义的紧凑候选。
# 【上下游】Turbo覆盖构建、独立v4压缩输入文本或隔离文件路径；返回原值不丢失的新文本。
# 【不变量】CDATA、属性字面、混合内容和xml:space不能被格式化吞掉。
# 【复核】真实旧/新Python普通合成输入；不得改客户原件或扩大已有类型规范化规则。
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path


XML_DECL_RE = re.compile(r"<\?xml\b[^?]*\?>", re.IGNORECASE)
LEADING_PROLOG_RE = re.compile(r"^(?:\s*(?:<!--.*?-->|<\?xml\b[^?]*\?>)\s*)+", re.IGNORECASE | re.DOTALL)
WS_BETWEEN_TAGS_RE = re.compile(r">[ \t\r\n]+<")
EMPTY_PAIR_RE = re.compile(r'<([A-Za-z0-9_:-]+)((?:\s+[^>"\']*="[^"]*")*)\s*></\1>')
LEAF_TYPE_RE = re.compile(r'(<[A-Za-z0-9_:-]+)\s+type="[^"]*"(\s+value="[^"]*"\s*/>)')
SPACE_CLOSE_RE = re.compile(r"\s+/>")

# Exact 1-to-1 container type= canonicalizations verified against JFZR.exe slot[7] (0x100792c0).
# Matching expectedTypeName hits the instant fast path (0x10079371: je 0x1007987e), skipping
# ~340,000+ slow LogStream string formats/heap allocations (309,192 on the single ActionList thread!).
TYPE_FIXES: tuple[tuple[str, str], ...] = (
    ('type="Apple::Sdb::ActionInfo::State"', 'type="Apple::StaticDatabase::Action::State"'),
    ('type="Apple::PlayerInfoState"', 'type="array"'),
    ('type="Apple::StaticDatabase::Quest::Condition"', 'type="Apple::Condition"'),
    ('type="Apple::Sdb::ItemOptionInfo::Status"', 'type="Apple::Sdb::BasicItemOptionInfo::Status"'),
    ('type="Apple::Sdb::StageInfo::AmbientSoundEvent"', 'type="Apple::AmbientSoundEvent"'),
    (
        'type="Apple::Sdb::DailyTodoInfo::AcceptConditionInfo"',
        'type="Apple::Sdb::DailyTodoInfo::ConditionInfo"',
    ),
    (
        'type="Apple::Sdb::SkillInfo::CreateProjectileIds"',
        'type="Apple::Sdb::SkillTooltipInfo::CreateProjectileInfo::ProjectileOverrideInfo"',
    ),
    (
        'type="Apple::Sdb::ItemOptionInfo::EventOption"',
        'type="Apple::Sdb::BasicItemOptionInfo::EventOption"',
    ),
    ('type="Apple::Sdb::Skill::ActionListInfo"', 'type="Apple::Sdb::SkillInfo::_ActionListInfo"'),
    ('type="Apple::Sdb::Skill::SkillDetailInfo"', 'type="Apple::Sdb::SkillInfo::SkillDetailInfo"'),
    ('type="Apple::Sdb::DescParams::Params"', 'type="Apple::Sdb::SkillInfo::DescParamsInfo::ParamInfo"'),
    (
        'type="Apple::StaticDatabase::Quest::Condition::NpcCondition"',
        'type="Apple::Condition::NpcCondition"',
    ),
    ('type="Apple::Sdb::RaidInfo::StepClearReward"', 'type="Apple::Sdb::RaidInfo:::StepClearReward"'),
    ('type="associtive_array"', 'type="associative_array"'),
    ('type="Apple::Sdb::ArmorOverrideInfo"', 'type="Apple::Sdb::SkillTooltipInfo::ArmorOverrideInfo"'),
    (
        'type="Apple::Sdb::SuperArmorCrashOverrideInfo"',
        'type="Apple::Sdb::SkillTooltipInfo::SuperArmorCrashOverrideInfo"',
    ),
    (
        'type="Apple::Sdb::CreateProjectileInfo"',
        'type="Apple::Sdb::SkillTooltipInfo::CreateProjectileInfo"',
    ),
    ('type="Apple::Sdb::CreateProjectileIdsOverrideInfo"', 'type="array"'),
    (
        'type="Apple::Sdb::Skill::IncreaseStatusInfo"',
        'type="Apple::Sdb::SkillInfo::SkillInfo::IncreaseStatusInfo"',
    ),
    ('type="MeshInfo"', 'type="Apple::Sdb::ClassInfo::CustomizingInfo::CustomizingPartInfo::MeshInfo"'),
    (
        'type="Apple::Sdb::ItemOptionInfo::MasteryStatusInfo::MasteryStatus"',
        'type="Apple::Sdb::BasicItemOptionInfo::MasteryStatusInfo::MasteryStatus"',
    ),
    ('type="Apple::Sdb::DescParams"', 'type="Apple::Sdb::SkillInfo::DescParamsInfo"'),
    ('type="Apple::Sdb::Effectinfo"', 'type="Apple::Sdb::EffectInfo"'),
    (
        'type="Apple::Sdb::FixedNpcinfo::RandomStandingAnimationInfo::Pose"',
        'type="Apple::Sdb::FixedNpcInfo::RandomStandingAnimationInfo::Pose"',
    ),
    (
        'type="Apple::Sdb::QuestInfo::EventInfo::CreateNpc"',
        'type="Apple::Sdb::QuestInfo::CreateNpcInfo::CreateNpc"',
    ),
    ('type="Apple::ItemInfo::Extend"', 'type="Apple::Sdb::ItemInfo::Extend"'),
    (
        'type="Apple::Sdb::EnhanceSupportInfo::DestroyPreventItemInfo"',
        'type="Apple::Sdb::DestroyPreventItemInfo"',
    ),
)


def update_xml_quote_state(character, quote, in_tag):
    if quote:
        if character == quote:
            quote = ""
        return quote, in_tag
    if character in ('"', "'"):
        quote = character
    elif character == ">":
        in_tag = False
    return quote, in_tag


def strip_xml_comments_safe(text: str) -> str:
    """State-machine XML comment stripper that never alters quoted attribute values or CDATA."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_tag = False
    quote = ""
    while i < n:
        if not in_tag and text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            if end == -1:
                out.append(text[i:])
                break
            i = end + 3
            continue
        if not in_tag and text.startswith("<![CDATA[", i):
            end = text.find("]]>", i + 9)
            if end == -1:
                out.append(text[i:])
                break
            out.append(text[i : end + 3])
            i = end + 3
            continue
        ch = text[i]
        if in_tag:
            quote, in_tag = update_xml_quote_state(ch, quote, in_tag)
        elif ch == "<":
            in_tag = True
        out.append(ch)
        i += 1
    return "".join(out)


def xml_signature(text: str) -> tuple[int, int, int, int] | None:
    (
        "Return (elem_count, non_leaf_type_attr_count, value_attr_count, "
        "text_nonws_len) if well-formed XML, else None."
    )
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    elems = 0
    non_leaf_attrs = 0
    val_attrs = 0
    tlen = 0
    for e in root.iter():
        elems += 1
        is_leaf_val = len(e) == 0 and not (e.text and e.text.strip()) and "value" in e.attrib
        if "value" in e.attrib:
            val_attrs += 1
        for k in e.attrib:
            if is_leaf_val and k == "type":
                continue
            non_leaf_attrs += 1
        if e.text and e.text.strip():
            tlen += len(e.text.strip())
    return (elems, non_leaf_attrs, val_attrs, tlen)


TYPE_ALIASES = {
    old.removeprefix('type="').removesuffix('"'): new.removeprefix('type="').removesuffix('"')
    for old, new in TYPE_FIXES
}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def significant_text(text, preserve):
    return text or "" if preserve or (text and text.strip()) else ""


def canonical_attributes(element, normalize_types, child_count):
    attrs = element.attrib
    if not normalize_types or "type" not in attrs:
        return sorted(attrs.items())
    if child_count == 0 and not (element.text and element.text.strip()) and "value" in attrs:
        return sorted((key, value) for key, value in attrs.items() if key != "type")
    alias = TYPE_ALIASES.get(attrs["type"])
    if alias is None:
        return sorted(attrs.items())
    return sorted((key, alias if key == "type" else value) for key, value in attrs.items())


def semantic_signature(text, normalize_types=False):
    """Exact ordered element/attribute/text identity, excluding element-only indentation."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    signature = hashlib.sha256()
    pending = [(root, False, False)]
    while pending:
        element, inherited, keep_tail = pending.pop()
        mode = element.get(XML_SPACE)
        preserve = mode == "preserve" or (inherited and mode != "default")
        child_count = len(element)
        mixed = (
            preserve or child_count == 0 or bool(element.text and element.text.strip())
            or any(child.tail and child.tail.strip() for child in element)
        )
        node = (
            element.tag, child_count, canonical_attributes(element, normalize_types, child_count),
            significant_text(element.text, mixed), significant_text(element.tail, keep_tail),
        )
        # Only strings, ints, tuples and sorted string pairs: unambiguous literal representation
        # for this same-process comparison. No external or persisted signature format changes.
        signature.update(repr(node).encode("utf-8"))
        signature.update(b"\n")
        pending.extend((child, preserve, mixed) for child in reversed(element))
    return signature.hexdigest()


def compact_xml_spacing(text):
    compact = WS_BETWEEN_TAGS_RE.sub("><", strip_xml_comments_safe(text))
    if compact == text:
        return text
    before = semantic_signature(text)
    return compact if before is not None and semantic_signature(compact) == before else text


def minify_xml_lossless(txt_clean: str) -> str:
    """Lossless comment, inter-tag whitespace, empty-pair, leaf-primitive type= stripping,
    and canonical container type= fixing (avoids ~340k+ slot[7] LogStream mismatch allocations)."""
    s = strip_xml_comments_safe(txt_clean)
    s = WS_BETWEEN_TAGS_RE.sub("><", s).strip()
    s = EMPTY_PAIR_RE.sub(r"<\1\2/>", s)
    s = LEAF_TYPE_RE.sub(r"\1\2", s)
    s = SPACE_CLOSE_RE.sub("/>", s)
    for old, new in TYPE_FIXES:
        if old in s:
            s = s.replace(old, new)
    return s


def compact_candidate(txt, txt_clean):
    original = semantic_signature(txt, normalize_types=True)
    if original is None:
        return txt_clean, "utf8_only_quirk"
    compact = minify_xml_lossless(txt_clean)
    if semantic_signature(compact, normalize_types=True) == original:
        return compact, "minified_v2_verified"
    fallback = compact_xml_spacing(txt_clean).strip()
    if semantic_signature(fallback, normalize_types=True) == original:
        return fallback, "minified_v1_fallback"
    return txt_clean, "utf8_only_mismatch_fallback"


def _xml_encoding(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe\0\0", b"\0\0\xfe\xff")):
        return "utf-32"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if len(raw) >= 4:
        # XML may open with an element, a declaration or legal leading whitespace.
        start = b"< \t\r\n"
        if raw[0] in start and raw[1:4] == b"\0\0\0":
            return "utf-32-le"
        if raw[:3] == b"\0\0\0" and raw[3] in start:
            return "utf-32-be"
        if raw[0] in start and raw[1] == raw[3] == 0:
            return "utf-16-le"
        if raw[0] == raw[2] == 0 and raw[1] in start:
            return "utf-16-be"
    return "utf-8-sig"


def decode_xml_bytes(raw: bytes) -> str:
    return raw.decode(_xml_encoding(raw))


def parse_xml_root(raw: bytes) -> ET.Element:
    encoding = _xml_encoding(raw)
    # Expat handles legacy declared byte encodings itself, but not UTF-32.
    if encoding.startswith("utf-32"):
        return ET.fromstring(raw.decode(encoding))
    return ET.fromstring(raw)


def strip_leading_prolog(text: str) -> str:
    return LEADING_PROLOG_RE.sub("", text, count=1).lstrip()


def process_one_xml(args: tuple[str, str]) -> tuple[str, int, int, str]:
    src_s, dst_s = args
    src, dst = Path(src_s), Path(dst_s)
    raw = src.read_bytes()
    txt = decode_xml_bytes(raw)
    txt_clean = strip_leading_prolog(txt)
    compact, mode = compact_candidate(txt, txt_clean)
    out_bytes = compact.encode("utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(out_bytes)
    return src_s, len(raw), len(out_bytes), mode
