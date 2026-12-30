# 【模块职责】集中定义既有 SBF4 的结构顾名、窄串和字段类型映射。
# 【上游入口与下游输出】明文 XML 编译器和独立回读器共用字段契约，不共用字节读写。
# 【线程模型与不变量】只有纯字段计算和名称缓存；不猜测没有类型依据的字段。
# 【安全修改指南】保留原 Action/Params 窄串与镜像 Radius，未知类型先核对原生读取证据。
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import re
import xml.etree.ElementTree as ET
from sbf4_decimal import FLOAT_LEAD_RE, STRIP_NUMERIC, as_float, as_float32, as_int, finite_values
from sbf4_decimal import EXACT_EXPONENT, INTEGRAL_POINT, InvalidVectorSpelling, unsigned_decimal_text
from sbf4_source_types import (
    native_text_normalization, native_text_step, restore_declared_peers, restore_authored_type_aliases,
    restore_native_string_maps, restore_native_event_values, restore_native_exact_catalog_types,
)
from sbf4_xml_physical import FOUR_BYTE_XML, normalize_known_comment, parse_four_byte_xml, plain_document
from sbf4_native_action_values import restore_native_action_values
from sbf4_native_skill_values import restore_native_skill_distance
from sbf4_native_projectile_speed import restore_native_projectile_values
from sbf4_native_pet_positions import restore_native_pet_positions
from sbf4_native_tutorial_combo import restore_native_tutorial_combo_times

SBF4_MAGIC = 0x000FE126

# Canonical container type fixes (matches JFZR.exe C++ expectedTypeName exactly)
CONTAINER_TYPE_MAP = {
    "Apple::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Appdle::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::ActsionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::ActsionInfo::State": "Apple::StaticDatabase::Action::State",
    "Aspple::Sdb::ActionInfo::State": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::ActionInfo::Stand": "Apple::StaticDatabase::Action::State",
    "Apple::Sdb::Start": "Apple::StaticDatabase::Action::State",
    "Apple::Sd`b::ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::3ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::Actio nInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActionInfow": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActsionInfo": "Apple::Sdb::ActionInfo",
    "AppleCN_banshee_Atk03a_d_PSdb::ActionInfo": "Apple::Sdb::ActionInfo",
    "Apple::Sdb::ActionkCommand": "Apple::Sdb::ActionCommand",
    "Apple::Sdbk::ActionCommand": "Apple::Sdb::ActionCommand",
    "Apple: db::ActionInfo::FadeEffectInfo": "Apple::Sdb::ActionInfo::FadeEffectInfo",
    "Apple:Sdb::ActionInfo::NpcFadeInfo": "Apple::Sdb::ActionInfo::FadeEffectInfo",
    "Apple::Sdb::Effectinfo": "Apple::Sdb::EffectInfo",
    "Apple::PlayerInfoState": "array",
    "ardray": "array",
    "array>": "array",
    "arrary": "array",
    "apair": "pair",
    "associtive_array": "associative_array",
    "assosiative_array": "associative_array",
    "associahtive_array": "associative_array",
    "associative_a11rray": "associative_array",
    "associative_ar": "associative_array",
    "associative_arhray": "associative_array",
    "associative_array>": "associative_array",
    "associatived_array": "associative_array",
    "associatsive_array": "associative_array",
}

FLOAT_TYPES = {"float", "falot", "fapdloat", "fl111oat"}
INT_TYPES = {"int", "Int", "int32", "long"}
UINT_TYPES = {"uint", "uint32", "ulong", "unsigned int", "unit32=", "usint32"}
SHORT_TYPES = {"short", "int16"}
USHORT_TYPES = {"ushort", "uint16"}
INT64_TYPES = {"int64", "__int64"}
UINT64_TYPES = {"uint64", "unsigned __int64"}
DOUBLE_TYPES = {"double"}
BOOL_TYPES = {"bool", "boolean", "IsFixedSudden"}
FLOAT4_TYPES = {"float4", "AllM::float4", "floatquat"}
UNTYPED_LEAF_MAP = {
    "CanBeCounterAttacked": "bool",
    "SyncEffect": "bool",
    "UseDefaultTimeType": "bool",
    "Id": "wstring",
    "FootprintEffectId": "wstring",
}
# Exact C++ tag-type overrides for hand-edited Korean XML typos (verified by full 2,798-file audit)
ACTION_TAG_TYPE_FIX = {
    "FilePath": "wstring",
    "PositionType": "wstring",
    "DirectionType": "wstring",
    "ScaleType": "wstring",
    "PauseWhenFreeze": "bool",
    "StartActionId": "wstring",
    "AttackPowerRate": "uint32",
    "ExpectedHitCount": "int",
    "FixedZoom": "bool",
    "Interval": "float2",
}
# Exact C++ tag-type overrides verified across Class / NpcList / Stage SBF4 audits
STRUCT_TAG_TYPE_FIX = {
    ("Apple::CollisionShape", "BoxSize"): "float3",
    ("Apple::Sdb::CharacterCreateInfo::CharacterInfo", "ClassGuideStatus"): "wstring",
    ("Apple::Sdb::SectorInfo::AdditionalNpcPopInfo::PopGroupInfo", "RateValue"): "float",
}
# Exact C++ narrow std::string fields verified from JFZR.exe FUN_0042ae30 (+0x28)
NARROW_STRING_FIELDS = {
    ("Apple::StaticDatabase::Action::State", "Id"),
    ("Apple::Sdb::Buff", "StateId"),
    ("EventSystem::OnGmEventInfo", "GmEventType"),
    ("ShaderParams", "Name"),
    ("AllM::Net::Address", "Ip"),
    ("Apple::Client::Audio::FmodEvent", "Name"),
    ("Apple::Client::Audio::FmodGroup", "Name"),
    ("Apple::Client::Audio::FmodCategory", "Name"),
    ("Apple::Client::Audio::FmodReverb", "Name"),
    ("Apple::Client::Audio::FmodMusicCue", "Name"),
    ("Apple::Client::Audio::FmodMusicParameter", "Name"),
}

VEC_RE = re.compile(
    r"^\s*\(\s*([^,]+)\s*,\s*([^,)]+)(?:\s*,\s*([^,)]+))?(?:\s*,\s*([^,)]+))?\s*,?\s*\)\s*$"
)
# Old source also writes exact integral literals with a float suffix (e.g., 5f).
PAIR_NUMERIC = re.compile(r"[+-]?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?[fF]?)")
# Only the GoldDropInfo business reader treats one parenthesized decimal as a scalar probability.
GOLD_DECIMAL = re.compile(r"\([ \t]*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)[ \t]*\)")
VECTOR_ARITY = {"float2": 2, "float3": 3, "int2": 2, **dict.fromkeys(FLOAT4_TYPES, 4)}
INTEGER_FORMATS = {
    **dict.fromkeys(INT_TYPES, ("i", None)),
    **dict.fromkeys(UINT_TYPES, ("I", 0xFFFFFFFF)),
    **dict.fromkeys(INT64_TYPES, ("q", None)),
    **dict.fromkeys(UINT64_TYPES, ("Q", 0xFFFFFFFFFFFFFFFF)),
    **dict.fromkeys(SHORT_TYPES, ("h", None)),
    **dict.fromkeys(USHORT_TYPES, ("H", 0xFFFF)),
}

# The original 32 ClassList records contain count-prefixed RGB arrays at all three exact paths.
# No other float3 field has the same fixed opaque fourth-token contract.
CLASS_PALETTE = 6
PALETTE_PATH = {
    (0, "allm", "Class", "array"): 1,
    (1, "Class", "item", "Apple::Sdb::ClassInfo"): 2,
    (2, "item", "Customizing", "Apple::Sdb::ClassInfo::CustomizingInfo"): 3,
    (3, "Customizing", "CustomizingPartInfos", "array"): 4,
    (4, "CustomizingPartInfos", "item", "CustomizingPartInfo"): 5,
    (5, "item", "SelectablePart1Colors", "array"): CLASS_PALETTE,
    (5, "item", "SelectablePart2Colors", "array"): CLASS_PALETTE,
    (3, "Customizing", "SelectableSkinColors", "array"): CLASS_PALETTE,
}


@dataclass(frozen=True, slots=True)
class Context:
    parent_tag: str
    parent_type: str = ""
    ancestor_tag: str = ""
    action: bool = False
    parameters: bool = False
    palette_state: int = 0
    native_text_state: int = 0

    def inside(self, tag: str, kind: str, version: str = "") -> Context:
        new_params = tag == "Params" and self.parent_type in (
            "Apple::StaticDatabase::Action::State", "Apple::Sdb::Buff"
        )
        palette = -1
        if self.palette_state >= 0:
            palette = PALETTE_PATH.get((self.palette_state, self.parent_tag, tag, kind), -1)
        text_state = native_text_step(self.native_text_state, self.parent_tag, tag, kind, version)
        return Context(tag, kind, self.parent_tag, self.action, self.parameters or new_params, palette, text_state)


@dataclass(frozen=True, slots=True)
class Field:
    kind: str
    value: str | None

    def is_leaf(self) -> bool:
        return self.value is not None


TOKEN = re.compile(
    r"<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>|<\?[\s\S]*?\?>"
    r"|<[A-Za-z_:][^<>\"']*(?:(?:\"[^\"]*\"|'[^']*')[^<>\"']*)*>"
)
TEXT_LEAF = re.compile(
    r'''<(?P<tag>Caution|Desc)\s+type="wstring"\s+value="(?P<value>[^"]*)"\s*/>'''
)
BR = re.compile(r"<br[ \t]*/?>")
XML_SPACE = re.compile(r"[ \t\r\n]*")


def text_breaks(token):
    leaf = TEXT_LEAF.fullmatch(token)
    if not leaf:
        return token, 0
    value = leaf["value"]
    fixed, count = BR.subn(lambda m: "&lt;" + m[0][1:-1] + "&gt;", value)
    if "<" in fixed or not count:
        return token, 0
    return token[:leaf.start("value")] + fixed + token[leaf.end("value"):], count


def adapt_markup(token, counts):
    if token.startswith("<!--"):
        body = token[4:-3]
        plain = body.replace("<!--", "")
        if "--" in body and "<" not in plain and ">" not in plain:
            counts["decorative_comment"] += 1
            return "<!-- -->"
    if token.startswith(("<Desc", "<Caution")):
        fixed, count = text_breaks(token)
        if count:
            counts["literal_text_break"] += count
        return fixed
    return token


def after_leading_comments(text):
    pos = 0
    count = 0
    while True:
        pos = XML_SPACE.match(text, pos).end()
        if not text.startswith("<!--", pos):
            break
        close = text.find("-->", pos + 4)
        if close < 0 or "--" in text[pos + 4:close]:
            return 0
        pos = close + 3
        count += 1
    return pos if count else 0


DECL = re.compile(r"""<\?xml\s+version=(["'])1\.0\1(?:\s+encoding=(["'])[A-Za-z][A-Za-z0-9_.-]*\2)?\s*\?>""")


def normalize_legacy_markup(text, counts):
    if "<!DOCTYPE" in text:
        return text
    start = after_leading_comments(text)
    decl = DECL.match(text, start) if start else None
    if decl:
        text = text[:start] + text[decl.end():]
        counts["declaration_after_comments"] += 1
    return TOKEN.sub(lambda m: adapt_markup(m[0], counts), text)


def source_document(raw: bytes, normalized=None) -> ET.Element:
    four_byte = FOUR_BYTE_XML.get(raw[:4])
    if four_byte:
        return parse_four_byte_xml(raw, *four_byte)
    # UTF-16LE/BE documents may explicitly declare their byte order without a BOM.
    # Expat checks both the declaration and the source bytes on this unambiguous branch.
    if raw.startswith((b"<\x00?\x00x\x00m\x00l\x00", b"\x00<\x00?\x00x\x00m\x00l")):
        try:
            return ET.fromstring(raw)
        except LookupError as error:
            # An unknown declared codec is an input error, not a failed batch worker.
            raise UnicodeError(str(error)) from error
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig")
    # Preserve the original physical-codec rule for legacy files with a stale encoding label.
    # A real declaration must still pass XML syntax; never erase a malformed prolog.
    start = XML_SPACE.match(text).end()
    if start and DECL.match(text, start):
        text = text[start:]
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        counts = Counter()
        fixed = normalize_legacy_markup(normalize_known_comment(text, raw, counts), counts)
        if not counts:
            raise
        root = ET.fromstring(fixed)
        if normalized is not None:
            normalized.update(counts)
    return root


def parse_xml(raw: bytes, normalized=None, type_normalizations=None, numeric_normalizations=None) -> ET.Element:
    root = source_document(raw, normalized)
    restore_declared_peers(root, UNTYPED_LEAF_MAP)
    restore_authored_type_aliases(root, type_normalizations)
    restore_native_string_maps(root, type_normalizations)
    restore_native_exact_catalog_types(root, raw, type_normalizations)
    restore_native_event_values(root, numeric_normalizations)
    restore_native_action_values(root, raw, numeric_normalizations)
    restore_native_skill_distance(root, raw, numeric_normalizations)
    restore_native_projectile_values(root, raw, numeric_normalizations)
    restore_native_pet_positions(root, raw, numeric_normalizations)
    restore_native_tutorial_combo_times(root, raw, numeric_normalizations)
    return root


@lru_cache(maxsize=8192)
def sbf4_hash(name: str) -> int:
    value = 0
    units = name.encode("utf-16-le")
    for i in range(0, len(units), 2):
        unit = units[i] | units[i + 1] << 8
        value = (value * 31 + unit % 31) % 64_000_000
    return value


VERSION_PAIR = re.compile(r"\(\s*([+-]?[0-9]+)\s*,\s*([+-]?[0-9]+)\s*\)")


def version(text: str | None) -> tuple[int, int]:
    if text is None:
        return 0, 0
    # A container stores exactly two unsigned 32-bit words. Never discard a component.
    match = VERSION_PAIR.fullmatch(text.strip())
    if not match:
        raise ValueError("Container version requires exactly two integer components")
    major, minor = (int(part, 10) for part in match.groups())
    if not (0 <= major <= 0xFFFFFFFF and 0 <= minor <= 0xFFFFFFFF):
        raise ValueError("Container version outside unsigned 32-bit range")
    return major, minor


def field_for(child: ET.Element, scope: Context) -> Field:
    value = child.get("value")
    label = child.tag
    kind = child.get("type", "").strip()
    if value is None and not len(child) and scope.action and label == "AnimationPath":
        return Field("wstring", "")
    if value is not None and not len(child):
        legacy = legacy_container(scope, label, kind)
        if legacy is not None:
            return Field(legacy, None)
        if (label == "Probability" and kind == "double" and scope.parent_tag == "Gold"
                and scope.parent_type == "Apple::Sdb::ItemDropRuleInfo::GoldDropInfo"):
            if scalar := GOLD_DECIMAL.fullmatch(value.strip()):
                value = scalar[1]
        if native_text_normalization(child, scope):
            return Field("wstring", value)
        return Field(leaf_kind(label, kind, value, scope), value)
    return Field(container_kind(label, kind, scope.parent_tag), None)


def legacy_container(scope: Context, label: str, declared: str) -> str | None:
    if scope.parent_tag == "MeshPaths" and label == "item":
        return container_kind(label, declared, scope.parent_tag)
    if scope.parent_type == "Apple::Sdb::StageInfo" and label == "RecommandMemberNumber":
        return "associative_array"
    return None


def container_kind(label: str, kind: str, parent_tag: str) -> str:
    if not kind:
        if label in ("OverrideAnimationPathByClassList", "DecorationObjects"):
            return "array"
        if label == "item" and parent_tag == "OverrideAnimationPathByClassList":
            return "Apple::Sdb::ActionInfo::OverrideAnimationPathByClass"
    return CONTAINER_TYPE_MAP.get(kind, kind)


def declared_leaf_kind(label: str, declared: str, value: str, scope: Context) -> str:
    key = (scope.parent_type, label)
    if scope.parameters and label in ("key", "value"):
        return "string"
    if scope.ancestor_tag == "DefaultStatus" and scope.parent_type == "pair" and label in ("key", "value"):
        return "wstring"
    if key in NARROW_STRING_FIELDS:
        return "string"
    # Original NpcList stores signed DeltaLevel immediately before Rank/RaceId, also for uint32 declarations.
    if (key == ("Apple::Sdb::Npc", "DeltaLevel") and declared == "uint32" and value.lstrip().startswith("-")
            and scope.parent_tag == "item" and scope.ancestor_tag == "Npc"):
        return "int32"
    if key in STRUCT_TAG_TYPE_FIX:
        return STRUCT_TAG_TYPE_FIX[key]
    if scope.action and label in ACTION_TAG_TYPE_FIX:
        return ACTION_TAG_TYPE_FIX[label]
    if label == "HideLicenseMessage" and declared in UINT_TYPES:
        return "bool"
    if scope.parent_type == "pair" and declared in INT_TYPES | UINT_TYPES:
        return pair_number_kind(declared, value)
    return declared


def leaf_kind(label: str, declared: str, value: str, scope: Context) -> str:
    kind = declared_leaf_kind(label, declared, value, scope) or UNTYPED_LEAF_MAP.get(label)
    if not kind:
        raise ValueError(f"Untyped leaf {scope.parent_type}/{label}")
    if kind in BOOL_TYPES:
        return bool_field_type(kind, value)
    return kind


def pair_number_kind(declared: str, value: str) -> str:
    number = STRIP_NUMERIC.sub("", value)
    if not number or PAIR_NUMERIC.fullmatch(number):
        return declared
    # A declared integer keeps the same unambiguous grammar inside a pair as in a scalar.
    if INTEGRAL_POINT.fullmatch(number) or EXACT_EXPONENT.fullmatch(number):
        return declared
    if declared in UINT_TYPES and unsigned_decimal_text(number) != number:
        return declared
    return "wstring"


def bool_field_type(kind: str, value: str) -> str:
    if value.strip().startswith("("):
        match = VEC_RE.match(value)
        if match:
            components = sum(part is not None for part in match.groups())
            return f"float{components}"
    elif any(mark in value for mark in ("/", "\\", ".")):
        return "wstring"
    return kind


def mirror_radius(element: ET.Element, scope: Context) -> bool:
    return scope.parent_type == "Apple::CollisionShape" and sum(c.tag == "Radius" for c in element) == 1


def vector_values(kind: str, value: str) -> tuple:
    size = VECTOR_ARITY[kind]
    match = VEC_RE.match(value)
    if not match:
        if kind in ("float2", "float3") and FLOAT_LEAD_RE.match(STRIP_NUMERIC.sub("", value)):
            return (as_float32(value),) + (0.0,) * (size - 1)
        raise InvalidVectorSpelling(kind, value, size)
    parse = as_int if kind == "int2" else as_float32
    values = []
    for ordinal, part in enumerate(match.groups()[:size], start=1):
        try:
            values.append(parse(part) if part is not None else 0.0)
        except ValueError as error:
            issue = InvalidVectorSpelling(kind, value, size)
            issue.shape["component_ordinal_1based"] = ordinal
            raise issue from error
    return tuple(values)


def number_field(kind: str, value: str) -> tuple[str, tuple] | None:
    if kind in INTEGER_FORMATS:
        fmt, mask = INTEGER_FORMATS[kind]
        number = as_int(unsigned_decimal_text(value) if mask is not None else value)
        return fmt, (number if mask is None else number & mask,)
    if kind in BOOL_TYPES:
        return "B", (int(value.strip().lower() in ("true", "1")),)
    if kind in DOUBLE_TYPES:
        return "d", (as_float(value),)
    if kind in FLOAT_TYPES:
        match = VEC_RE.match(value)
        if match and match[4] is None:
            parts = tuple(as_float32(part) for part in match.groups() if part is not None)
            return "f" * len(parts), parts
        return "f", (as_float32(value),)
    if kind in VECTOR_ARITY:
        fmt = "i" if kind == "int2" else "f"
        return fmt * VECTOR_ARITY[kind], vector_values(kind, value)
    return None


def string_encoding(kind: str) -> tuple[str, int]:
    return ("utf-8", 1) if kind == "string" else ("utf-16-le", 2)
