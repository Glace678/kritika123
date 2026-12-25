"""【模块职责】核对原始脚印、手柄、声库与运行时声音登记；不打开工程外听音或游戏声库。
【上下游】来源独立摘要和真实 DBList → 五个表的类型、引用数、材质名字以及原反馈设置。
【不变量】运动／受击事件与实测吸声系数不同；FEV 项仅列注册信息，不解包声库。
【修改指南】按原样保留 LeftMoterSpeed 等字段拼写，不替换声音、配音、游戏手柄规则。
"""

import hashlib
from xml.etree import ElementTree as ET
from .p18_npc_sources import payload, source_bytes
from .p18_quest_item_sources import PREFIX, members

SHEETS = {
    "SoundInfoPath": "/Database/SoundInfo.xml",
    "SoundRuntimeEffectInfoPath": "/Database/Effect/SoundRuntimeEffects.xml",
    "FootprintEffectInfoPath": "/Database/Effect/FootprintEffects.xml",
    "NpcFootprintEffectInfoPath": "/Database/Effect/NpcFootprintEffects.xml",
    "GamepadInfoPath": "/Database/GamepadInfo.xml",
}
ROOT = "/Database/DBList.xml"


def parse_table(data, path):
    try:
        return ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError(f"invalid acoustic registration XML {path}: {error}") from error


def row(tag, data):
    path = SHEETS[tag]
    g = next(iter(parse_table(data, path)), None)
    if g is None:
        raise ValueError("acoustic registration has no data group: " + path)
    result = {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "group": g.tag,
        "count": len(g),
    }
    if tag in ("FootprintEffectInfoPath", "NpcFootprintEffectInfoPath"):
        result["ids"] = [z.attrib["value"] for z in g.findall("item/Id")]
    if tag == "SoundInfoPath":
        result["sections"] = {x.tag: len(x) for x in g}
    if tag == "GamepadInfoPath":
        result["native_events"] = {
            k.tag: {x.tag: x.get("value") for x in k} for k in g if k.tag in ("GotHit", "HitTarget")
        }
    return result


def audit(file, sha):
    raw = source_bytes(file, sha)
    blobs = {}
    wanted = {*SHEETS.values(), ROOT}
    with members(raw) as tar:
        for e in tar:
            n = e.name.removeprefix(PREFIX)
            if n not in wanted:
                continue
            if n in blobs:
                raise ValueError("ambiguous native sound registration")
            blobs[n] = payload(tar, e)
    missing = sorted(wanted - blobs.keys())
    if missing:
        raise ValueError("missing acoustic registration XML: " + ", ".join(missing))
    db = parse_table(blobs[ROOT], ROOT)
    result = {}
    for tag, path in SHEETS.items():
        if [x.get("value") for x in db.findall("DatabaseList/" + tag)] != [path]:
            raise ValueError("native sound registration changed: " + tag)
        result[tag] = row(tag, blobs[path])
    return {
        "archive_sha256": sha,
        "sheets": result,
        "original_audio_opened": False,
        "native_attenuation_coefficients_observed": False,
    }
