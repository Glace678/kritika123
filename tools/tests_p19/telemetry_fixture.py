# 【职责】为已存在的 F9 浏览器集成测试生成三个原创的极小教学数据行。
# 【入口】python tools/tests_p19/telemetry_fixture.py EMPTY_FOLDER，再用生成的 teaching.sqlite。
# 【边界】只使用教学界面约定的三个人物标识，数值、动作与几何皆为合成，不是原版掉落或 AI。
# 【复核】走正式 NPC 明表索引器：独立 SHA、完整 DBList 注册与 SQLite 完整性检查都保留。
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import zstandard

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import p18_npc_codex, p18_npc_rows, p18_npc_sources

TEACHING = "/Database/NpcList/Teaching/Example.xml"


def authored_rows():
    tree = ET.Element("allm")
    group = ET.SubElement(tree, "Npcs")
    for who in ("GoblinInfantry", "GoblinThrower", "Goblin"):
        npc = ET.SubElement(group, "item", type=p18_npc_rows.NORMAL)
        fields = (("Id", who), ("Rank", "NORMAL"), ("ActionListId", "Teaching"),
                  ("DefaultActionId", "TeachingIdle"), ("Sight", "9"))
        for tag, value in fields:
            ET.SubElement(npc, tag, value=value)
        shape = ET.SubElement(npc, "CollisionShape")
        ET.SubElement(shape, "Radius", value="0.3")
        ET.SubElement(shape, "Height", value="1.7")
        condition = ET.SubElement(ET.SubElement(npc, "ActionConditions"), "item", type=p18_npc_rows.BAND)
        ET.SubElement(condition, "Distance", value="4")
        option = ET.SubElement(ET.SubElement(condition, "ProbabilityTables"), "item", type=p18_npc_rows.CHOICE)
        ET.SubElement(option, "ActionId", value="TeachingSwing")
        ET.SubElement(option, "Probability", value="1")
    return ET.tostring(tree)


def sources():
    doc = ET.Element("allm")
    group = ET.SubElement(doc, "DatabaseList")
    files = {TEACHING: authored_rows()}
    for field, path in p18_npc_sources.TABLES.items():
        ET.SubElement(group, field, value=path)
        tree = ET.Element("allm")
        if field in p18_npc_sources.NATIVE:
            items = ET.SubElement(tree, p18_npc_sources.NATIVE[field])
            if field == "NpcListFilePath":
                ET.SubElement(items, "item", type="resource", value=TEACHING)
        files[path] = ET.tostring(tree)
    files[p18_npc_sources.ROOT] = ET.tostring(doc)
    return files


def write_archive(output):
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as target:
        for name, data in sorted(sources().items()):
            entry = tarfile.TarInfo(p18_npc_sources.PREFIX + name)
            entry.size = len(data)
            target.addfile(entry, io.BytesIO(data))
    archive = zstandard.ZstdCompressor().compress(content.getvalue())
    with output.open("xb") as dest:
        dest.write(archive)
    return hashlib.sha256(archive).hexdigest()


def main():
    cli = argparse.ArgumentParser(description="Original synthetic NPC fixture for the F9 UI regression only.")
    cli.add_argument("folder", type=Path)
    args = cli.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    archive = args.folder / "teaching-fixture.tar.zst"
    checksum = write_archive(archive)
    result = p18_npc_codex.build(SimpleNamespace(
        archive=archive, expect_archive_sha256=checksum, output=args.folder / "teaching.sqlite"))
    print(json.dumps({"source": "original_synthetic_fixture", "index": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
