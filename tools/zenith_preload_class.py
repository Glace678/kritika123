# 【模块职责】逐一核实 ClassList 三端职业编号、原版模型、简化模型与预加载槽位。
# 【上游入口与下游输出】从离线 XML 清单和 ClassList.db 读取身份，按 ClassType 而非 SDBM 连接预加载库。
# 【线程模型与不变量】未指明角色时不追加任何角色资源；指定后只将本职业明确模型前置，不猜开场动作。
# 【安全修改指南（供人类与轻量 AI 阅读）】运行 test_zenith_preload_schedule.py。不要把职业静态关系当作该角色已经穿戴或进入战斗。

from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from zenith_preload import HEAD
from zenith_preload_graph import resource_key
from zenith_preload_sdb import Reader, require, stage_hash
from zenith_preload_store import AVATARS, CLASSES, PRELOAD, reader, rows, sha, signature

FIELDS = ("Id", "ClassName", "ModelPath", "VillageSimplifiedModelPath", "StageSimplifiedModelPath")


def read_xml(path):
    require(path.is_file() and not path.is_symlink(), "expected local XML file")
    require(0 < path.stat().st_size <= 4 << 20, "XML size")
    data = path.read_bytes()
    plain = data.replace(b"\0", b"").upper()
    require(b"<!DOCTYPE" not in plain and b"<!ENTITY" not in plain, "markup extensions disabled")
    return ElementTree.fromstring(data)


def member(node, name):
    fields = node.findall(name)
    require(len(fields) == 1 and "value" in fields[0].attrib, "ambiguous class property")
    return fields[0].get("value")


def declaration(path):
    items = read_xml(path).findall("Class/item")
    require(len(items) == 1, "ambiguous class file")
    node = items[0]
    return int(member(node, "ClassType")), tuple(member(node, key) for key in FIELDS)


def declarations(folder):
    folder = Path(folder).resolve(strict=True)
    directory = folder / "Class"
    require(directory.is_dir() and not directory.is_symlink(), "unsafe class folder")
    actual = {}
    for path in directory.glob("*.xml"):
        require(path.name.casefold() not in actual, "case collision")
        actual[path.name.casefold()] = path
    items = read_xml(folder / "ClassList.xml").findall("ClassList/item")
    result = {}
    folded = 0
    for node in items:
        name = node.get("value", "")
        leaf = PurePosixPath(name).name
        require(name == "/Database/Class/" + leaf and leaf.casefold() in actual, "unlisted XML")
        path = actual[leaf.casefold()]
        folded += int(path.name != leaf)
        number, fields = declaration(path)
        require(number > 0 and number not in result, "ambiguous class ID")
        result[number] = fields
    require(result, "no classes")
    return result, folded


def read_class_rows(path):
    result = {}
    with reader(path, (AVATARS,)) as source:
        for key, blob in rows(source, AVATARS):
            cursor = Reader(blob)
            data = tuple(cursor.string() for _ in FIELDS)
            require(stage_hash(data[0]) == key, "wrong class key")
            require(data[0] not in result, "repeated class name")
            result[data[0]] = data
    return result


def examine(number, blob, by_number, by_id):
    fields = by_number[number]
    require(by_id.get(fields[0]) == fields, "class source disagrees")
    cursor = Reader(blob)
    slots = cursor.element()
    cursor.finish()
    require(all(p in slots[0] for p in fields[2:] if p), "class model not in preload")
    current = {resource_key(name) for name in (fields[2], fields[4]) if name}
    require(current, "empty class model")
    keys = {resource_key(name) for group in slots for name in group if name}
    return current, keys - current


def avatar(folder, sdb, preview, item, pair):
    by_number, folded = declarations(folder)
    path = sdb / "ClassList.db"
    by_id = read_class_rows(path)
    require(set(by_id) == {v[0] for v in by_number.values()}, "class identity set mismatch")
    profiles = {}
    observed = []
    with reader(preview / HEAD, PRELOAD) as db:
        for number, blob in rows(db, CLASSES):
            profiles[number] = examine(number, blob, by_number, by_id)
            observed.append(signature(number, blob))
    require(observed == pair["classes"] and profiles.keys() == by_number.keys(), "roster mismatch")
    require(item in profiles, "unknown class")
    source = dict(classes=len(profiles), selected=item, folded=folded, class_sha256=sha(path))
    return profiles[item], source


def merge_profile(plan, profile):
    current, later = profile
    plan.entry.update(current)
    plan.later.update(later)
    plan.later.difference_update(plan.entry)
    plan.counts["class_model_requests"] += len(current)
