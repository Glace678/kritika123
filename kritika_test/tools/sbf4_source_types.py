# 【职责】只在同一份 XML 同一具名结构路径上，用明确声明恢复偶尔漏写的原始标量类型。
# 【输入输出】瞬时解析树 → 仅补齐有至少两个一致同表证据的 type；文件原字节不变。
# 【不变量】不跨文档、不依值猜类型；缺证据、异型容器和版本差异保留原失败。
# 【修改指南】须同时跑同路、异路、异型、单例、容器混型和源 SHA 不变的夹具。
from collections import defaultdict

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


def contract_for(ancestors, label):
    _, parent, version = ancestors[-1]
    return parent, version, label


def choose_kind(key, kinds, conflicts):
    ancestors, label = key
    contract = contract_for(ancestors, label)
    fixed = CATALOG_FIELDS.get(contract)
    if fixed and contract not in conflicts and all(kind == fixed for kind in kinds):
        return fixed
    if len(kinds) >= 2 and kinds[0] in SCALARS and all(kind == kinds[0] for kind in kinds):
        return kinds[0]
    return None


def record_peer(kinds, kind):
    """Two agreeing declarations suffice; keep a later disagreement permanently visible."""
    if len(kinds) < 2:
        kinds.append(kind)
    elif kind != kinds[0]:
        kinds[1] = kind


def elements(parent, ancestry):
    for child in parent:
        yield ancestry, child
        if len(child):
            declaration = (child.tag, child.get("type", ""), child.get("version", ""))
            yield from elements(child, (*ancestry, declaration))


def restore_declared_peers(root, preserved_labels=()):
    # Most catalogs either declare all scalar types or use only the schema's fixed field names.
    candidates = (node for node in root.iter() if node.get("value") is not None and not node.get("type"))
    if not any(node.tag not in preserved_labels and not len(node) for node in candidates):
        return 0
    origin = ((root.tag, root.get("type", ""), root.get("version", "")),)
    missing = defaultdict(list)
    for ancestors, node in elements(root, origin):
        if node.tag in preserved_labels or node.get("value") is None or node.get("type") or len(node):
            continue
        if any("::" in entry[1] for entry in ancestors):
            missing[(ancestors, node.tag)].append(node)
    if not missing:
        return 0
    observations = defaultdict(list)
    conflicts = set()
    for ancestors, node in elements(root, origin):
        contract = contract_for(ancestors, node.tag)
        fixed = CATALOG_FIELDS.get(contract)
        if fixed and (len(node) or node.get("value") is None or node.get("type") not in (None, "", fixed)):
            conflicts.add(contract)
        key = ancestors, node.tag
        if key not in missing:
            continue
        if len(node) or node.get("value") is None:
            record_peer(observations[key], None)
        elif node.get("type"):
            record_peer(observations[key], node.get("type"))
    count = 0
    for key, nodes in missing.items():
        kind = choose_kind(key, observations[key], conflicts)
        if not kind:
            continue
        for node in nodes:
            node.set("type", kind)
        count += len(nodes)
    return count
