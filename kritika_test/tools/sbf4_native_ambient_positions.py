# 【职责】仅修复单份原Stage03环境声音位置的已证实尾部单字符拼写。
# 【上游与下游】SBF4共用解析契约；原始文件SHA绑定，独立回读逐字节核对。
# 【不变量】原生整个环境音sector/event/坐标map精确相同；只接受已证1处。
# 【修改指南】未知SHA、其他标点、其他Stage和版本冲突不恢复，不更改原版声音位置。
from hashlib import sha256

TARGETS = {
    # Stage/Ep01/Stage03.xml
    'ec5bbdccd7b4fb11e94238b91a9c9cbab9dfc010a6e7c04d40c4fe8c97706734': (
        'Ep01Stage03', (
            ('Sector02', 1,
             '/Ambience/Object/Amb_WaterStream_loop',
             '(130.83, 1.0, 124.70s)', '(130.83, 1.0, 124.70)'),
        ),
    ),
}


def value(node, field):
    child = node.find(field)
    return child.get("value") if child is not None else None


def restore_native_ambient_positions(root, raw, counts):
    stages = root.find("Stage")
    if stages is None:
        return
    target = TARGETS.get(sha256(raw).hexdigest())
    if target is None:
        return
    stage_id, rows = target
    owners = [item for item in stages.findall("item") if value(item, "Id") == stage_id]
    if len(owners) != 1:
        raise ValueError("Proven ambient stage owner changed")
    mapping = owners[0].find("AmbientSoundEvents")
    if mapping is None or mapping.attrib != {"type": "associative_array"}:
        raise ValueError("Proven ambient map changed")
    for sector, ordinal, event, source, corrected in rows:
        field = ambient_position(mapping, sector, ordinal, event, source)
        field.set("value", corrected)
        if counts is not None:
            counts["native_ambient_position_suffix"] += 1


def ambient_position(mapping, sector, ordinal, event, source):
    matches = [item for item in mapping.findall("item") if value(item, "key") == sector]
    if len(matches) != 1:
        raise ValueError("Proven ambient sector changed")
    items = matches[0].findall("./value/item")
    if len(items) <= ordinal or value(items[ordinal], "EventId") != event:
        raise ValueError("Proven ambient event changed")
    field = items[ordinal].find("Position")
    if field is None or field.attrib != {"type": "float3", "value": source} or len(field):
        raise ValueError("Proven ambient position changed")
    return field
