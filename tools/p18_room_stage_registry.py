"""【职责】从单个授权普通资源容器只读 DBList→StageList→注册 XML，不输出原始文件或实体。"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tarfile
import zstandard as zstd
from lxml import etree as E

DB = "Resource/Common/Database/DBList.xml"
STAGE = "Resource/Common/Database/StageList.xml"


def selected(archive, wanted):
    found = {}
    with (
        archive.open("rb") as f,
        zstd.ZstdDecompressor().stream_reader(f) as z,
        tarfile.open(fileobj=z, mode="r|") as t,
    ):
        for member in t:
            if member.name not in wanted:
                continue
            if member.name in found or not member.isfile() or member.size > 4 * 1024**2:
                raise ValueError("ambiguous registered loose XML")
            raw = t.extractfile(member).read()
            tree = E.fromstring(
                raw, E.XMLParser(no_network=True, resolve_entities=False)
            )
            found[member.name] = (hashlib.sha256(raw).hexdigest(), tree)
    return found


def main(a):
    with a.archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != a.sha256:
            raise ValueError("wrong explicitly selected stock table source")
    small = selected(a.archive, {DB, STAGE})
    db = small[DB][1]
    reg = small[STAGE][1]
    assert any(x.get("value") == "/Database/StageList.xml" for x in db.iter())
    refs = [e.get("value") for e in reg.xpath("./StageList/item[@type='resource']")]
    names = {
        "Resource/Common" + n
        for n in refs
        if n and n.startswith("/Database/") and ".." not in n
    }
    # Stream each file singly; do not keep hundreds of XML trees in memory.
    stages = []
    seen = set()
    seen_files = 0
    sector_rows = 0
    missing_roots = 0
    hashes = []
    with (
        a.archive.open("rb") as f,
        zstd.ZstdDecompressor().stream_reader(f) as z,
        tarfile.open(fileobj=z, mode="r|") as t,
    ):
        for member in t:
            if member.name not in names:
                continue
            if member.name in seen or not member.isfile() or member.size > 4 * 1024**2:
                raise ValueError("unexpected registered file")
            seen.add(member.name)
            raw = t.extractfile(member).read()
            tree = E.fromstring(
                raw, E.XMLParser(no_network=True, resolve_entities=False)
            )
            hashes.append((member.name, hashlib.sha256(raw).hexdigest()))
            seen_files += 1
            head = tree.xpath("./Stage/item")
            if not head:
                missing_roots += 1
            for row in head:
                id_ = row.find("Id")
                sid = id_.get("value") if id_ is not None else None
                if sid and re.fullmatch(r"[A-Za-z0-9_./-]{1,80}", sid):
                    stages.append(sid)
                sector_rows += len(row.xpath("./Sectors/item/Id|./SectorList/item/Id"))
    ids = sorted(set(stages))
    target = (
        "Ep01Stage01"
        if "Ep01Stage01" in ids
        else next(x for x in ids if x.startswith("Ep01") and "Village" not in x)
    )
    a.ids.write_text("\n".join(ids) + "\n")
    out = dict(
        registry_rows=len(refs),
        distinct_ref_files=len(names),
        loose_files_observed=seen_files,
        missing_files=len(names - seen),
        stage_id_rows=len(stages),
        unique_stage_ids=len(ids),
        unknown_xml_roots=missing_roots,
        enumerated_sector_fields=sector_rows,
        selected_stage=target,
        db_sha=small[DB][0],
        stage_list_sha=small[STAGE][0],
        source_set_sha256=hashlib.sha256(
            json.dumps(sorted(hashes), separators=(",", ":")).encode()
        ).hexdigest(),
        region_map_568_not_equivalent=True,
    )
    a.out.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("archive", type=Path)
    p.add_argument("sha256")
    p.add_argument("--ids", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    main(p.parse_args())
