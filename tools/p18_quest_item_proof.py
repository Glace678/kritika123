"""【模块职责】独立重算真实任务所需 ID 与注册明表和名字库的交集。
【上游入口与下游输出】只取明文资源和独立核实的本地字典，复核每个 ID 的证据等级。
【线程模型与不变量】一次一表/一本，不读取名字正文；不改输入或账户状态。
【安全修改指南】无论结果多少，都不能把“未证实”写成道具不存在或解锁条件应删除。
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tarfile
import zipfile

from lxml import etree
import zstandard


def sha(data):
    return hashlib.sha256(data).hexdigest()


def matching_sets(raw, sources, needed):
    selected = {p: v["name_match"] for p, v in sources.items()}
    exact = set()
    case_only = set()
    hits = {}
    with (
        zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)) as source,
        tarfile.open(fileobj=source, mode="r|") as stream,
    ):
        for member in stream:
            logical = member.name.removeprefix("Resource/Common")
            names = [p for p in selected if p.casefold() == logical.casefold()]
            if len(names) != 1:
                continue
            name = names[0]
            data = stream.extractfile(member).read()
            parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
            xml = etree.fromstring(data, parser)
            values = xml.xpath(
                "/allm/Items/item[@type='Apple::ItemInfo' or @type='Apple::Sdb::ItemInfo']"
                "/Id[@type='wstring']/@value"
            )
            found = set(values).intersection(needed)
            hits[name] = len(found)
            if selected[name] == "exact":
                exact.update(found)
            else:
                case_only.update(found)
    return exact, case_only, hits


def dictionary_ids(pack, entry):
    with zipfile.ZipFile(pack) as source:
        data = source.read(entry["name"])
    if sha(data) != entry["sha256"]:
        raise ValueError("native dictionary changed from original manifest")
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(data)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        names = [x[0] for x in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
        ids = set()
        for name in names:
            if name.isascii() and name.isdigit():
                ids.update(x[0] for x in db.execute('SELECT DISTINCT id FROM "' + name + '"'))
        return ids
    finally:
        db.close()


def independent_dicts(folder, manifest, needed):
    stats = {}
    memberships = {key: [] for key in needed}
    for locale, record in sorted(manifest.items()):
        ids = dictionary_ids(folder / ("kritika_l10n_" + locale + ".zip"), record["items"])
        exact = needed & ids
        folded = {v.casefold() for v in ids}
        for ident in exact:
            memberships[ident].append(locale)
        stats[locale] = {
            "distinct_native_dictionary_ids": len(ids),
            "exact_required_ids": len(exact),
            "case_only_possible_ids": sum(k not in exact and k.casefold() in folded for k in needed),
            "sorted_id_sha256": sha("\n".join(sorted(ids)).encode()),
        }
    return memberships, stats


def evidence_label(key, exact, case_only, native):
    if key in exact:
        return "exact_registered_xml"
    if key in case_only:
        return "case_only_registered_xml"
    if native[key]:
        return "dictionary_only"
    return "not_proven"


def validate(args):
    report = json.loads(args.report.read_text())
    records = report["required_ids"]
    needed = set(records)
    raw = args.archive.read_bytes()
    if sha(raw) != args.expect_archive_sha256:
        raise ValueError("wrong source archive fingerprint")
    original = report["registered_sources"]["per_registered_source"]
    exact, case_only, hits = matching_sets(raw, original, needed)
    expected = {name: entry["required_ids_found"] for name, entry in original.items()}
    if hits != expected:
        raise ValueError("reported source coverage differs from independent original XML XPath")
    f = Path(__file__).resolve().parents[1] / "config/p18_language_catalog.json"
    native, stats = independent_dicts(args.locale_dir, json.loads(f.read_text())["locales"], needed)
    for key, record in records.items():
        if native[key] != record["named_in"]:
            raise ValueError("localized native ID membership differs")
        tier = evidence_label(key, exact, case_only, native)
        if tier != record["tier"]:
            raise ValueError("ID evidence tier differs from independent source: " + key)
    return {
        "summary": report["summary"],
        "independently_compared_required_ids": len(records),
        "independently_checked_loose_files": len(hits),
        "per_locale_rows": stats,
        "full_private_report_sha256": sha(args.report.read_bytes()),
        "scope": "loose-source ID and dictionary parity only; no game, accounts or reward writes",
    }


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("archive", "report", "locale-dir", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--expect-archive-sha256", required=True)
    args = p.parse_args()
    result = validate(args)
    with args.output.open("x", encoding="utf8") as out:
        out.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
