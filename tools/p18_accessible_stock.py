"""【职责】在经授权普通 XML 中核对真实 AOE 显示表登记，不把职业光标当成敌我危险标签。"""

import argparse, hashlib, json, subprocess
from pathlib import Path
from lxml import etree as E


def source_tables(archive):
    base = "Resource/Common/Database/"
    docs = {}
    for name in ("DBList.xml", "AoeVisualInfo.xml"):
        b = subprocess.check_output(["tar", "--zstd", "-xOf", archive, base + name])
        docs[name] = (
            E.fromstring(b, E.XMLParser(no_network=True, resolve_entities=False)),
            hashlib.sha256(b).hexdigest(),
        )
    return docs


def main(a):
    with a.archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != a.sha256:
            raise ValueError("wrong owner resource")
    docs = source_tables(a.archive)
    owner = docs["DBList.xml"][0]
    aoe = docs["AoeVisualInfo.xml"][0]
    binds = [
        e.tag
        for e in owner.iter()
        if isinstance(e.tag, str)
        and (e.get("value") or "").lower() == "/database/aoevisualinfo.xml"
    ]
    if not binds:
        raise ValueError("source registry does not bind AoeVisualInfo")
    rows = aoe.xpath("./AoeVisualInfo/AoeVisualInfos/item")
    ids = [v.find("Id").get("value") for v in rows]
    source = [
        (e.tag, e.get("value"))
        for row in rows
        for e in row
        if e.get("value") is not None
    ]
    paths = [
        v
        for k, v in source
        if k in ("TexturePath", "MaxRangeTexturePath", "MouseCursorPath")
    ]
    entry = subprocess.check_output(
        ["tar", "--zstd", "-tf", a.archive], text=True
    ).splitlines()
    normalized = {s.casefold() for s in entry}
    present = sum(("Resource/Common" + v).casefold() in normalized for v in set(paths))
    obj = dict(
        registry_fields=binds,
        registered_rows=len(rows),
        unique_ids=len(set(ids)),
        actual_field_names=sorted({k for k, _ in source}),
        unique_texture_and_cursor_paths=len(set(paths)),
        file_matches_in_same_container=present,
        ids_digest=hashlib.sha256(
            json.dumps(ids, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest(),
        db_sha256=docs["DBList.xml"][1],
        aoe_xml_sha256=docs["AoeVisualInfo.xml"][1],
        original_enemy_safe_semantics_verified=False,
        original_textures_opened=0,
    )
    a.out.write_text(json.dumps(obj, indent=2) + "\n")
    print(json.dumps(obj))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("archive", type=Path)
    p.add_argument("sha256")
    p.add_argument("--out", type=Path, required=True)
    main(p.parse_args())
