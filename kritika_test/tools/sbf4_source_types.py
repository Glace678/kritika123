# 【职责】只在同一份 XML 同一具名结构路径上，用明确声明恢复偶尔漏写的原始标量类型。
# 【输入输出】瞬时解析树 → 仅补齐有至少两个一致同表证据的 type；文件原字节不变。
# 【不变量】不跨文档、不依值猜类型；缺证据、异型容器和版本差异保留原失败。
# 【修改指南】须同时跑同路、异路、异型、单例、容器混型和源 SHA 不变的夹具。
from collections import defaultdict
from hashlib import sha256
import re

from sbf4_native_buff_values import restore_native_buff_values
from sbf4_native_catalog_keys import (restore_native_battlepass_keys, restore_native_fixed_npc_show,
                                    restore_native_building_event_rates,
                                    restore_native_power_chaos_ids)

SCALARS = frozenset("""
    bool boolean string wstring resource locale float float2 float3 float4 floatquat double int int2 int16
    int32 int64 uint uint16 uint32 uint64 short ushort long ulong
""".split())


# Explicit declarations from the same two original classes with no version attribute.
# Projectile.TimeToLive: 16,684 authored uint32 values in 424 files, no conflicting kind.
# IncreaseStatus.Value: 5,949 authored float values in 21 valid files; 965 independently
# well-formed records in a malformed file agree. The malformed file is NOT accepted.
CATALOG_FIELDS = {
    ("Apple::Sdb::Projectile", "", "TimeToLive"): "uint32",
    ("Apple::IncreaseStatus", "", "Value"): "float",
}


# Original native SQLite evidence: 105 QuizInfo owners, 372 counted UTF-16 names.
# SubMissionInfo: 12 unique owners contain the one exact BurstCharge SkillId string,
# at byte 254; UseSkillCount is present eight bytes after the counted string.
QUIZ_EXAMPLE, SUBMISSION_SKILL = 4, 8
NATIVE_TEXT_PATH = {
    (0, "allm", "QuizInfo", "array"): 1,
    (1, "QuizInfo", "item", "Apple::Sdb::QuizInfo"): 2,
    (2, "item", "ExampleInfos", "array"): 3,
    (3, "ExampleInfos", "item", "Apple::Sdb::QuizInfo::QuizExampleInfo"): QUIZ_EXAMPLE,
    (0, "allm", "SubMissionInfo", "array"): 5,
    (5, "SubMissionInfo", "item", "Apple::Sdb::SubMissionInfo"): 6,
    (6, "item", "CompleteCondition", "Apple::Sdb::SubMissionInfo::Condition"): 7,
    (7, "CompleteCondition", "SkillCondition",
     "Apple::Sdb::SubMission::Condition::SkillConditionInfo"): SUBMISSION_SKILL,
}
QUIZ_LOCALE_KEY = re.compile(r"Quiz\.QuizInfo\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+")


def native_text_step(state, parent, tag, kind, version):
    if state < 0 or version:
        return -1
    return NATIVE_TEXT_PATH.get((state, parent, tag, kind), -1)


def native_text_normalization(child, scope):
    if child.get("version") or len(child):
        return None
    state, value = scope.native_text_state, child.get("value", "")
    if (state == QUIZ_EXAMPLE and child.tag == "ExampleName" and child.get("type") == "float"
            and QUIZ_LOCALE_KEY.fullmatch(value) is not None):
        return "native_quiz_example_name_utf16"
    if (state == SUBMISSION_SKILL and child.tag == "SkillId"
            and child.get("type") == "int" and value == "BurstCharge"):
        return "native_submission_skill_id_utf16"
    return None


# These original versionless owning paths contain an explicit type token under a misspelled
# XML attribute. The 6 + 2 repeated int declarations and the two stated types are not
# inferred from values, and must never seed the separate omitted-type peer inference.
AUTHORED_TYPE_ALIASES = (
    (
        (("AutoHuntingInfo", "Apple::Sdb::AutoHuntingInfo"), ("StepInfos", "array"),
         ("item", "Apple::Sdb::AutoHuntingInfo::StepInfo")),
        "Level", "Type", "int", "authored_type_case",
    ),
    (
        (("ChannelPropertyInfo", "Apple::Sdb::ChannelPropertyInfo"), ("Properties", "array"),
         ("item", "Apple::Sdb::ChannelPropertyInfo::ChannelProperty")),
        "EnterLevel", "Type", "int", "authored_type_case",
    ),
    (
        (("EventInfos", "array"), ("item", "Apple::Sdb::EventInfo"), ("Effects", "array"),
         ("item", ""), ("EventIntrusionInfos", ""),
         ("item", "Apple::Sdb::EventEffectInfo::EventIntrusionInfo")),
        "EventIntrusionGroupProbability", "tpye", "double", "authored_type_spelling",
    ),
    (
        (("MileageInfo", "Apple::Sdb::MileageInfo"),),
        "EnableMileageSystemForReturnee", "tyepe", "bool", "authored_type_spelling",
    ),
)


def owners_at(root, path):
    owners = [root]
    for tag, kind in path:
        matches = []
        for parent in owners:
            matches.extend(
                child for child in parent
                if child.tag == tag and child.get("type", "") == kind and not child.get("version")
            )
        owners = matches
        if not owners:
            break
    return owners


def normalize_authored_alias(child, alias, kind):
    authored = child.get(alias)
    if authored is None or len(child) or child.get("value") is None:
        return False
    declared = child.get("type")
    if declared is not None and declared != authored:
        raise ValueError("Conflicting explicitly authored source type " + child.tag)
    if authored != kind:
        return False
    allowed = {alias, "value"} if declared is None else {alias, "type", "value"}
    if set(child.attrib) != allowed:
        return False
    child.set("type", child.attrib.pop(alias))
    return True


# Original StatusDeltaInfo version (0,0): all 587 misplaced float declarations have
# exact counted UTF-16 keys and literal strings in 164 complete native maps. Keys
# are 1..13 and the value is that same key followed by "_". Other values stay strict.
STATUS_STRING_KEYS = frozenset(str(i) for i in range(1, 14))
STATUS_STRING_PAIRS = (
    ("StatusDeltaInfo", "array"), ("item", "Apple::Sdb::StatusDeltaInfo"),
    ("StringParams", "associative_array"), ("item", "pair"),
)


# 81 original ChangeHpInfo maps contain exact counted UTF-16 buffId/npcId values.
# The two owners whose native map is empty (and the flattened pair) are not evidence
# for more fields or different hierarchy. Never infer a general float-to-string rule.
CHANGE_HP_STRING_PAIRS = (
    ("ChangeHpInfo", "array"), ("item", "Apple::Sdb::ChangeHpInfo"),
    ("StringParams", "associative_array"), ("item", "pair"),
)
CHANGE_HP_STRING_KEYS = frozenset(("buffId", "npcId"))
CHANGE_HP_SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def restore_native_string_maps(root, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    rules = (
        (STATUS_STRING_PAIRS, restore_status_string_pair, "native_status_delta_string_param_utf16"),
        (CHANGE_HP_STRING_PAIRS, restore_change_hp_string_pair, "native_change_hp_string_param_utf16"),
    )
    for path, restore, receipt in rules:
        total = sum(restore(pair) for pair in owners_at(root, path))
        if total and counts is not None:
            counts[receipt] += total


def misdeclared_string_pair(pair):
    if len(pair) != 2 or pair.attrib != {"type": "pair"}:
        return None
    key, value = pair
    token, literal = key.get("value", ""), value.get("value", "")
    if key.tag != "key" or key.attrib != {"type": "wstring", "value": token} or len(key):
        return None
    if value.tag != "value" or len(value) or value.attrib != {"type": "float", "value": literal}:
        return None
    return key, value


def restore_status_string_pair(pair):
    fields = misdeclared_string_pair(pair)
    if fields is None:
        return False
    key, value = fields
    token = key.get("value")
    if token not in STATUS_STRING_KEYS or value.get("value") != token + "_":
        return False
    value.set("type", "wstring")
    return True


def restore_change_hp_string_pair(pair):
    fields = misdeclared_string_pair(pair)
    if fields is None:
        return False
    key, value = fields
    if key.get("value") not in CHANGE_HP_STRING_KEYS or not CHANGE_HP_SYMBOL.fullmatch(value.get("value")):
        return False
    value.set("type", "wstring")
    return True


# Direct original EventOptionInfoList native proof: 12 explicit controls distinguish one
# bool byte after counted ENEMY / integer count / counted ASCENDING, followed by UNDEFINED.
# These two exact owners both store 1. No general rule for typos, HIT, or absent booleans.
NATIVE_EVENT_BOOL = {
    "GoingWild": ("100", "HIT"),
    "EO_LG_FG_Lower_01": ("1", "ture"),
}
# The native value for precisely these BlueSpring owner conditions is +0. Ten unique
# native records align counted JOJARYONG, float Duration and original TargetCondition;
# 31 explicit controls distinguish 15 authored durations including +0.
NATIVE_EVENT_ZERO_DURATION = frozenset((
    "AL_CO_HI_01", "AL_CO_HI_02", "AL_CO_HI_03", "AL_CO_HI_04",
    "AL_CO_RA_01", "AL_CO_RA_02", "AL_CO_RA_03",
    "AL_CO_LG_01", "AL_CO_LG_02", "AL_CO_MY_01",
))
EVENT_OPTION_OWNERS = (("EventOptionInfo", "array"), ("item", "Apple::Sdb::EventOptionInfo"))
EVENT_OPTION_TARGET = (
    ("Condition", "Apple::Sdb::EventOptionInfo::ConditionInfo"),
    ("TargetCondition", "Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo"),
)


def exact_event_target(owner, count, token):
    conditions = owners_at(owner, EVENT_OPTION_TARGET)
    if len(conditions) != 1:
        return None
    target = conditions[0]
    expected = (
        ("TargetType", "TargetType", "ENEMY"),
        ("TargetCount", "int", count),
        ("DistanceCondition", "SortType", "ASCENDING"),
        ("OnlyHitTarget", "bool", token),
    )
    return target[-1] if exact_event_leaves(target, expected) else None


def exact_event_leaves(children, expected):
    actual = tuple((child.tag, child.get("type"), child.get("value")) for child in children)
    return actual == expected and all(
        not len(child) and set(child.attrib) == {"type", "value"} for child in children
    )


def exact_event_zero_duration(owner):
    conditions = owners_at(owner, EVENT_OPTION_TARGET[:1])
    if len(conditions) != 1:
        return None
    condition = conditions[0]
    tags = ("InvokeCondition", "AdditionalInvokeMatchingIds", "Duration", "OnceAvailableOnSector",
            "Probability", "TargetCondition", "Conditions")
    if tuple(c.tag for c in condition) != tags:
        return None
    invoke, matches, duration, once, probability, target, extra = condition
    leaves = (
        ("InvokeCondition", "InvokeConditionType", "USE_SKILL"),
        ("Duration", "float", ""),
        ("OnceAvailableOnSector", "bool", "false"),
        ("Probability", "float", "1"),
    )
    if not exact_event_leaves((invoke, duration, once, probability), leaves):
        return None
    if matches.attrib != {"type": "array"} or not exact_event_leaves(matches, (("item", "wstring", "JOJARYONG"),)):
        return None
    expected = (("TargetType", "TargetType", "SELF"), ("TargetCount", "int", "1"),
                ("DistanceCondition", "SortType", "ASCENDING"), ("OnlyHitTarget", "bool", "true"))
    if target.attrib != {"type": EVENT_OPTION_TARGET[1][1]} or not exact_event_leaves(target, expected):
        return None
    return duration if extra.attrib == {"type": "array"} and not len(extra) else None


def restore_native_event_values(root, counts):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"}:
        return
    named = defaultdict(list)
    for owner in owners_at(root, EVENT_OPTION_OWNERS):
        ids = owner.findall("Id")
        if len(ids) == 1:
            name = ids[0].get("value")
            if name in NATIVE_EVENT_BOOL or name in NATIVE_EVENT_ZERO_DURATION:
                named[name].append(owner)
    for name, owners in named.items():
        if len(owners) != 1:
            continue
        owner = owners[0]
        ident = owner.find("Id")
        if len(ident) or ident.attrib != {"type": "wstring", "value": name}:
            continue
        if name in NATIVE_EVENT_BOOL:
            node = exact_event_target(owner, *NATIVE_EVENT_BOOL[name])
            value, receipt = "true", "native_event_option_only_hit_target_true"
        else:
            node = exact_event_zero_duration(owner)
            value, receipt = "0", "native_event_option_duration_zero"
        if node is not None:
            node.set("value", value)
            if counts is not None:
                counts[receipt] += 1


def restore_authored_type_aliases(root, counts=None):
    if root.tag != "allm" or root.get("type", "") or root.get("version") != "(0,0)":
        return
    for path, field, alias, kind, receipt in AUTHORED_TYPE_ALIASES:
        count = sum(normalize_owner_aliases(owner, field, alias, kind) for owner in owners_at(root, path))
        if count and counts is not None:
            counts[receipt] += count


def normalize_owner_aliases(owner, field, alias, kind):
    return sum(1 for child in owner if child.tag == field and normalize_authored_alias(child, alias, kind))


def enclosing_catalog(folder):
    for boundary in (folder, *folder.parents):
        if boundary.name.casefold() == "database" and boundary.parent.name.casefold() == "common":
            return boundary
    return None


def action_path(path, catalog=None):
    """A partial batch keeps the schema of its owning Common/Database catalog."""
    if catalog is None:
        path = path.resolve()
        catalog = enclosing_catalog(path.parent)
        if catalog is None:
            return any(folder.casefold() == "action" for folder in path.parts[:-1])
    else:
        catalog = enclosing_catalog(catalog) or catalog
    parts = path.relative_to(catalog).parts
    return len(parts) > 1 and parts[0].casefold() == "action"


def contract_for(ancestors, label):
    _, parent, version = ancestors[-1]
    return parent, version, label


def choose_kind(key, kinds, conflicts):
    ancestors, label = key
    contract = contract_for(ancestors, label)
    fixed = CATALOG_FIELDS.get(contract)
    if fixed:
        # Local repetition cannot overrule conflicting declarations of this exact class field.
        return fixed if contract not in conflicts and all(kind == fixed for kind in kinds) else None
    if len(kinds) >= 2 and kinds[0] in SCALARS and all(kind == kinds[0] for kind in kinds):
        return kinds[0]
    return None


def record_peer(kinds, kind):
    """Two agreeing declarations suffice; keep a later disagreement permanently visible."""
    if len(kinds) < 2:
        kinds.append(kind)
    elif kind != kinds[0]:
        kinds[1] = kind


def declaration(node):
    # field_for uses this same outer whitespace rule for explicit leaf and container types.
    # Never change spelling, inner spaces, versions or type aliases to obtain a peer.
    return node.get("type", "").strip()


def elements(parent, ancestry):
    stack = [(ancestry, iter(parent))]
    while stack:
        ancestry, children = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            continue
        yield ancestry, child
        if len(child):
            owner = (child.tag, declaration(child), child.get("version", ""))
            stack.append(((*ancestry, owner), iter(child)))


def restore_declared_peers(root, preserved_labels=()):
    # Most catalogs either declare all scalar types or use only the schema's fixed field names.
    candidates = (node for node in root.iter() if node.get("value") is not None and not declaration(node))
    if not any(node.tag not in preserved_labels and not len(node) for node in candidates):
        return 0
    origin = ((root.tag, declaration(root), root.get("version", "")),)
    missing = defaultdict(list)
    for ancestors, node in elements(root, origin):
        if node.tag in preserved_labels or node.get("value") is None or declaration(node) or len(node):
            continue
        if any("::" in entry[1] for entry in ancestors):
            missing[(ancestors, node.tag)].append(node)
    if not missing:
        return 0
    observations = defaultdict(list)
    conflicts = set()
    wanted = {label for _, label in missing}
    for ancestors, node in elements(root, origin):
        if node.tag not in wanted:
            continue
        kind = declaration(node)
        contract = contract_for(ancestors, node.tag)
        fixed = CATALOG_FIELDS.get(contract)
        scalar = not len(node) and node.get("value") is not None
        if fixed and (not scalar or kind and kind != fixed):
            conflicts.add(contract)
        key = ancestors, node.tag
        if key not in missing:
            continue
        if not scalar:
            record_peer(observations[key], None)
        elif kind:
            record_peer(observations[key], kind)
    count = 0
    for key, nodes in missing.items():
        kind = choose_kind(key, observations[key], conflicts)
        if not kind:
            continue
        for node in nodes:
            node.set("type", kind)
        count += len(nodes)
    return count

# Original 14 complete StarEngraveInfo native SQLite records confirm all 42
# omitted level RequiredGold types at structural offsets, with typed piece controls.
STAR_ENGRAVE_SOURCE = "ce5b536a4433fa87b1b36900f3b797811ea2794de2d977cb1526adcfa8bbc0b4"
STAR_ENGRAVE_LEVELS = (
    ("StarEngraveInfo", ""), ("item", "Apple::Sdb::StarEngraveInfo"),
    ("LevelInfos", "assortive_array"), ("item", "Apple::Sdb::StarEngraveInfo::EngraveLevelInfo"),
)


def restore_native_star_engrave(root, raw, counts=None):
    if root.tag != "allm" or root.attrib != {"version": "(0,0)"} or root.find("StarEngraveInfo") is None:
        return
    if sha256(raw).hexdigest() != STAR_ENGRAVE_SOURCE:
        return
    levels = owners_at(root, STAR_ENGRAVE_LEVELS)
    fields = []
    for level in levels:
        fields.extend(level.findall("RequiredGold"))
    if len(levels) != 56 or len(fields) != 42:
        raise ValueError("Proven StarEngraveInfo level shape changed")
    for field in fields:
        if len(field) or set(field.attrib) != {"value"} or not re.fullmatch(r"[0-9]+", field.get("value")):
            raise ValueError("Proven StarEngraveInfo RequiredGold shape changed")
    for field in fields:
        field.set("type", "int")
    if counts is not None:
        counts["native_star_engrave_level_gold_i32"] += len(fields)


def restore_native_exact_catalog_types(root, raw, counts=None):
    restore_native_star_engrave(root, raw, counts)
    restore_native_buff_values(root, raw, counts)
    restore_native_battlepass_keys(root, raw, counts)
    restore_native_fixed_npc_show(root, raw, counts)
    restore_native_building_event_rates(root, raw, counts)
    restore_native_power_chaos_ids(root, raw, counts)
