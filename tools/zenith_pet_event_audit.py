# 【模块职责】定位玩家真实宠物按键、装备事件和脚本，用原版 Lua5.1 验证切动作的主体与次数。
# 【上游入口与下游输出】只读客户端静态资料、国服 XML 与原脚本压缩包，输出可重跑的 JSON 审计及地区版本差异。
# 【线程模型与不变量】限定签名、大小和两项回调；只读 SQLite，不打开玩家库；未知布局和版本差异显式记录。
# 【安全修改指南（供人类与轻量 AI 阅读）】按键不是施法授权，模拟 ChangeAction 的调用不是可玩证明，不混淆地区道具。
"""Trace an original client input binding and event source; never send any network traffic."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from zenith_skill_archive import Cursor, closed_table, require, signed_key

PETS = ("Pet_Skill_BabyAngel_01", "Pet_Skill_GuardianAngel_01")
SCRIPT = "Resource/Common/Script/EventOptionScript/EventOption_Pet.lua"
HASHES = {
    "EventOption_Pet.lua": "fab7f3f20ab17522081b95456d11b8154dd7345f30019577dd202bdb8480e3b9",
    "EventOption_PET.xml": "9d5fe109971a93ae9f0eb80eb26c5202f4629265f527637f5f3fc81bffccef5e",
    "CN_Pet.xml": "ac7278847a02d9cb557ead64215f926a97387e550effe6b473c06342bb1387db",
    "InputCommand.xml": "2cf9d5324647754dc9fbaab673868ddc2c75f978c53bf571c891fbf5bc24d8a7",
    "EventOptionInfoList.db": "ac669390205c48ece34ef715bade709066c54727c1c8dc40af8ee046e7452875",
    "ItemList.db": "50ec2891f53c039549521c271a108b5da7f44b8e6e0f92e3211183c67e02d3e0",
}


def verify(path):
    require(path.is_file() and path == path.resolve(), "canonical closed static source")
    require(path.stat().st_size <= 64 << 20, "unexpected source size")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require(actual == HASHES[path.name], "changed static source " + path.name)
    return path


def element(node, path):
    matches = node.findall(path)
    require(len(matches) == 1, "non-unique " + path)
    return matches[0]


def value(node, path):
    return element(node, path).attrib["value"]


def bindings(path):
    found = {}
    for item in ET.parse(verify(path)).iter("item"):
        name = item.get("id")
        if name not in ("PetSkill", "PetSkill2"):
            continue
        require(name not in found, "duplicate input")
        function = element(item, "func")
        require(value(item, "category") == "STAGE" and function.attrib["state"] == "press", "not a stage input")
        found[name] = dict(default_key=value(item, "defaultKey"), command=function.attrib["name"])
    require(len(found) == 2, "missing native input")
    return found


def ownership(path):
    result = {}
    for item in ET.parse(verify(path)).findall("Items/item"):
        slots = item.findall("EquipInfo/EventOptionList/item")
        match = [slot.attrib["value"] for slot in slots if slot.get("value") in PETS]
        if not match:
            continue
        name = value(item, "Id")
        require(len(match) == 1 and name not in result, "ambiguous equipped pet")
        require(value(item, "EquipInfo/EquipPart") == value(item, "EquipInfo/EquipCategory") == "PET", "pet slot")
        result[name] = match[0]
    require(set(result.values()) == set(PETS), "unmapped pet event")
    return result


def condition(node):
    status = element(node, "Condition/Conditions/item/StatusConditions/item")
    target = element(node, "Condition/TargetCondition")
    return dict(invoke=value(node, "Condition/InvokeCondition"), duration=float(value(node, "Condition/Duration")),
                probability=float(value(node, "Condition/Probability")), target_type=value(target, "TargetType"),
                count=int(value(target, "TargetCount")), ordering=value(target, "DistanceCondition"),
                hit_only=value(target, "OnlyHitTarget") == "true", state_type=value(status, "StatusType"),
                key=value(status, "StatusId"), stance=value(status, "StatusValue"), op=value(status, "Condition"),
                script=value(node, "Script/Id"))


def event_xml(path):
    out = {}
    for item in ET.parse(verify(path)).findall("EventOptionInfo/item"):
        name = value(item, "Id")
        if name not in PETS:
            continue
        require(name not in out and value(item, "SkipPrecooldownWhenStartStage") == "true", "stage initialization")
        require(value(item, "Condition/OnceAvailableOnSector") == "false", "sector policy")
        out[name] = condition(item)
    require(set(out) == set(PETS), "missing XML event")
    return out


def read_condition(row):
    invoke = row.string()
    blocked = row.take(22)
    duration, = struct.unpack_from("<f", blocked, 10)
    probability, = struct.unpack_from("<f", blocked, 18)
    target_type = row.string()
    count = row.integer()
    ordering = row.string()
    hit_only = row.take(1)
    require(hit_only in (b"\0", b"\1") and row.string() == "UNDEFINED", "unexpected target profile")
    row.take(18)
    kind, key, stance = row.string(), row.string(), row.string()
    row.take(12)
    op = row.string()
    row.take(32)
    return dict(invoke=invoke, duration=duration, probability=probability, target_type=target_type, count=count,
                ordering=ordering, hit_only=bool(hit_only[0]), state_type=kind, key=key, stance=stance,
                op=op, script=row.string())


def native_event(db, name):
    sql = "SELECT typeof(SerializedBinary),length(SerializedBinary),substr(SerializedBinary,1,1025)"
    rows = db.execute(sql + " FROM EventOptionInfoList WHERE Hash=?", (signed_key(name),)).fetchmany(2)
    require(len(rows) == 1, "missing or duplicate event row")
    kind, count, raw = rows[0]
    require(kind == "blob" and len(raw) == count == 1024, "unexpected native event size")
    row = Cursor(raw)
    require(row.string() == name, "event hash disagrees with full name")
    for _unused in range(3):
        row.string()
    row.take(4)
    # Fixed observations for these two pinned records only. Opaque gaps aren't assigned invented semantics.
    return read_condition(row)


def item_matches(db, name):
    rows = db.execute("SELECT substr(SerializedBinary,1,2048) FROM ItemList WHERE Hash=?",
                      (signed_key(name),)).fetchmany(2)
    if not rows:
        return False
    require(len(rows) == 1, "ambiguous native item")
    row = Cursor(rows[0][0])
    row.take(2)
    require(row.string() == name, "native item primary key conflict")
    return True


def script_source(bundle):
    require(bundle.is_file() and bundle == bundle.resolve() and bundle.stat().st_size <= 32 << 20, "source bundle")
    with ZipFile(bundle) as files:
        matches = [member for member in files.infolist() if member.filename == SCRIPT]
        require(len(matches) == 1 and 0 < matches[0].file_size <= 65536, "ambiguous Lua source")
        data = files.read(matches[0])
    require(hashlib.sha256(data).hexdigest() == HASHES["EventOption_Pet.lua"], "unrecognized Lua source")
    return data


def callbacks(lua, source):
    tool = Path(__file__).with_name("zenith_pet_event_trace.lua")
    cmd = [str(lua), str(tool)]
    run = subprocess.run(cmd, input=source, capture_output=True, timeout=5, check=True)
    result = {}
    for line in run.stdout.decode("ascii").splitlines():
        name, serial, reads, calls, requested = line.split("\t")
        require(name in PETS and name not in result and requested == name, "action identity")
        require(int(reads) == int(calls) == 1, "unexpected game call")
        result[name] = dict(actor=int(serial), serial_reads=int(reads),
                            change_action_calls=int(calls), action=requested)
    require(set(result) == set(PETS) and not run.stderr, "incomplete Lua trace")
    return result


def audit(resource, sdb, bundle, lua):
    item_folder = resource / "Common/Database/Item"
    keys = bindings(resource / "AppleMain/UI2/InputCommand.xml")
    equipment = ownership(item_folder / "CN_Pet.xml")
    xml = event_xml(item_folder / "EventOption_PET.xml")
    with closed_table(verify(sdb / "EventOptionInfoList.db")) as db:
        original = {name: native_event(db, name) for name in PETS}
    require(xml == original, "XML/native input conditions differ")
    with closed_table(verify(sdb / "ItemList.db")) as db:
        exact = {name: item_matches(db, name) for name in sorted(equipment)}
        variants = ("PET_Special_Rare_BabyAngel", "PET_Special_Legend_GuardianAngel")
        other = {name: item_matches(db, name) for name in variants}
    records = callbacks(lua, script_source(bundle))
    return dict(keys=keys, cn_equipment=equipment, cn_exact_native_items=exact, other_native_names=other,
                shared_xml_native_event_fields=original, lua_calls=records, stage_skips_precooldown=True,
                authentic_room_activation_proven=False, hp_regeneration_tick_proven=False)


def main():
    app = argparse.ArgumentParser(description=__doc__)
    for key in ("resource", "sdb", "bundle", "lua"):
        app.add_argument("--" + key, type=Path, required=True)
    app.add_argument("--require-item-parity", action="store_true")
    args = app.parse_args()
    report = audit(args.resource.absolute(), args.sdb.absolute(), args.bundle.absolute(), args.lua)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if args.require_item_parity and not all(report["cn_exact_native_items"].values()):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
