# 【职责】只在同一份 XML 同一具名结构路径上，用明确声明恢复偶尔漏写的原始标量类型。
# 【输入输出】瞬时解析树 → 仅补齐有至少两个一致同表证据的 type；文件原字节不变。
# 【不变量】不跨文档、不依值猜类型；缺证据、异型容器和版本差异保留原失败。
# 【修改指南】须同时跑同路、异路、异型、单例、容器混型和源 SHA 不变的夹具。
from collections import defaultdict

SCALARS = frozenset("""
    bool boolean string wstring resource locale float float2 float3 float4 floatquat double int int2 int16
    int32 int64 uint uint16 uint32 uint64 short ushort long ulong
""".split())


def elements(parent, ancestry):
    for child in parent:
        yield ancestry, child
        if len(child):
            declaration = (child.tag, child.get("type", ""), child.get("version", ""))
            yield from elements(child, (*ancestry, declaration))


def restore_declared_peers(root, preserved_labels=()):
    if not any(node.get("value") is not None and not node.get("type") for node in root.iter()):
        return 0
    origin = ((root.tag, root.get("type", ""), root.get("version", "")),)
    missing = defaultdict(list)
    for ancestors, node in elements(root, origin):
        if node.tag in preserved_labels or node.get("value") is None or node.get("type") or len(node):
            continue
        if any("::" in entry[1] for entry in ancestors):
            missing[(ancestors, node.tag)].append(node)
    observations = defaultdict(list)
    for ancestors, node in elements(root, origin):
        key = ancestors, node.tag
        if key not in missing:
            continue
        if len(node) or node.get("value") is None:
            observations[key].append(None)
        elif node.get("type"):
            observations[key].append(node.get("type"))
    count = 0
    for key, nodes in missing.items():
        declared = observations[key]
        if len(declared) < 2 or declared[0] not in SCALARS or any(kind != declared[0] for kind in declared):
            continue
        for node in nodes:
            node.set("type", declared[0])
        count += len(nodes)
    return count
