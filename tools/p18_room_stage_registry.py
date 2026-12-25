"""【模块职责】从明确选择的普通资源目录或已校验压缩包读取注册关卡；不输出素材。
【上游入口与输出】DBList → StageList → 原文指定的子表；输出关卡 ID、扇区数和来源摘要。
【线程模型】一次只保留一份关卡 XML，不启动游戏、不改源目录，不覆盖已有报告。
【修改指南】运行归档/目录同源对照；不把已注册关卡等同于全部 568 个区域文件。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tarfile
from xml.etree import ElementTree as ET

DB = "Resource/Common/Database/DBList.xml"
STAGE = "Resource/Common/Database/StageList.xml"
LIMIT = 4 * 1024**2


class PlainXml(ET.TreeBuilder):
    def doctype(self, name, public_id, system_id):
        raise ValueError("only plain authored XML is accepted")


def decode(name, raw):
    if len(raw) > LIMIT:
        raise ValueError(f"oversized registered XML: {name}")
    try:
        tree = ET.fromstring(raw, parser=ET.XMLParser(target=PlainXml()))
    except (ET.ParseError, ValueError) as error:
        raise ValueError(f"invalid registered XML {name}: {error}") from error
    return hashlib.sha256(raw).hexdigest(), tree


def archived(archive, wanted):
    try:
        import zstandard
    except ImportError as error:
        raise ValueError("archive input needs zstandard; a loose resource directory does not") from error
    try:
        yield from archive_members(archive, wanted, zstandard.ZstdDecompressor())
    except (tarfile.TarError, zstandard.ZstdError) as error:
        raise ValueError(f"invalid registration archive {archive.name}: {error}") from error


def archive_members(archive, wanted, decoder):
    with archive.open("rb") as raw, decoder.stream_reader(raw) as unpacked:
        with tarfile.open(fileobj=unpacked, mode="r|") as entries:
            yield from registered_entries(entries, wanted)


def registered_entries(entries, wanted):
    seen = set()
    for member in entries:
        name = member.name
        if name not in wanted:
            continue
        if name in seen or not member.isfile() or member.size > LIMIT:
            raise ValueError(f"ambiguous, nonregular or oversized registered XML: {name}")
        seen.add(name)
        yield name, decode(name, entries.extractfile(member).read(LIMIT + 1))


def loose(root, names):
    for name in sorted(names):
        parts = PurePosixPath(name).parts
        if parts[:3] != ("Resource", "Common", "Database"):
            raise ValueError(f"not a registered database path: {name}")
        path = root.joinpath(*parts[1:])
        if not path.exists():
            continue
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"not a regular local registered XML: {name}")
        with path.open("rb") as source:
            yield name, decode(name, source.read(LIMIT + 1))


def source_files(args):
    if args.resource_dir is not None:
        if args.archive is not None or args.sha256 is not None or not args.registry_sha256:
            raise ValueError("--resource-dir requires only --registry-sha256 as its input identity")
        root = args.resource_dir.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("resource root is not a directory")
        return root, lambda names: loose(root, names)
    if args.archive is None or not args.sha256 or args.registry_sha256:
        raise ValueError("select an archive and its SHA-256, or a resource directory and its registry SHA-256")
    with args.archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != args.sha256:
            raise ValueError("wrong explicitly selected stock table source")
    return args.archive.resolve(), lambda names: archived(args.archive, names)


def registered(fetch, expected):
    small = dict(fetch({DB, STAGE}))
    for name in (DB, STAGE):
        if name not in small:
            raise ValueError(f"missing registration table: {name}")
    db_sha, db = small[DB]
    stage_sha, table = small[STAGE]
    if expected and expected != stage_sha:
        raise ValueError("selected StageList.xml SHA-256 differs")
    if not any(node.get("value") == "/Database/StageList.xml" for node in db.iter()):
        raise ValueError("DBList.xml does not register StageList.xml")
    refs = [entry.get("value") for entry in table.findall("./StageList/item") if entry.get("type") == "resource"]
    names = set()
    for value in refs:
        pieces = (value or "").split("/")
        if pieces[:2] != ["", "Database"] or any(p in ("", ".", "..") for p in pieces[2:]):
            raise ValueError(f"invalid registered database reference: {value}")
        if not value.lower().endswith(".xml") or "\\" in value or ":" in value:
            raise ValueError(f"not a local XML reference: {value}")
        names.add("Resource/Common" + value)
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("registered XML names differ only by case")
    return db_sha, stage_sha, refs, names


def stage_rows(tree):
    rows = tree.findall("./Stage/item")
    ids = []
    sectors = 0
    for row in rows:
        node = row.find("Id")
        value = node.get("value") if node is not None else ""
        if value and re.fullmatch(r"[A-Za-z0-9_./-]{1,80}", value):
            ids.append(value)
        sectors += len(row.findall("./Sectors/item/Id")) + len(row.findall("./SectorList/item/Id"))
    return ids, sectors, not rows


def measure(fetch, registry_sha):
    db_sha, stage_sha, refs, names = registered(fetch, registry_sha)
    hashes = []
    stages = []
    sectors = unknown = 0
    for name, (digest, tree) in fetch(names):
        found, count, missing_root = stage_rows(tree)
        stages.extend(found)
        hashes.append((name, digest))
        sectors += count
        unknown += missing_root
    ids = sorted(set(stages))
    target = "Ep01Stage01" if "Ep01Stage01" in ids else next(
        (item for item in ids if item.startswith("Ep01") and "Village" not in item), None)
    if target is None:
        raise ValueError("no registered playable Ep01 stage was observed")
    identity = hashlib.sha256(json.dumps(sorted(hashes), separators=(",", ":")).encode()).hexdigest()
    report = dict(registry_rows=len(refs), distinct_ref_files=len(names), loose_files_observed=len(hashes),
                  missing_files=len(names) - len(hashes), stage_id_rows=len(stages), unique_stage_ids=len(ids),
                  unknown_xml_roots=unknown, enumerated_sector_fields=sectors, selected_stage=target,
                  db_sha=db_sha, stage_list_sha=stage_sha, source_set_sha256=identity,
                  region_map_568_not_equivalent=True)
    return ids, report


def outputs(args, source):
    paths = [args.ids.resolve(), args.out.resolve()]
    if paths[0] == paths[1] or any(path == source or source in path.parents for path in paths):
        raise ValueError("outputs must be distinct and outside the source")
    if any(path.exists() or not path.parent.is_dir() for path in paths):
        raise ValueError("provide new output files in existing directories")
    return paths


def run(args):
    source, fetch = source_files(args)
    ids_path, report_path = outputs(args, source)
    ids, report = measure(fetch, args.registry_sha256)
    if args.require_complete and (report["missing_files"] or report["unknown_xml_roots"]):
        raise ValueError("registered XML coverage is incomplete; no outputs written")
    if args.expected_source_set and args.expected_source_set != report["source_set_sha256"]:
        raise ValueError("registered source set SHA-256 differs; no outputs written")
    write_outputs([(ids_path, "\n".join(ids) + "\n"), (report_path, json.dumps(report, indent=2) + "\n")])
    return report


def write_outputs(entries):
    created = []
    try:
        for path, text in entries:
            with path.open("x", encoding="utf-8") as target:
                created.append((path, os.fstat(target.fileno())))
                target.write(text)
    except OSError:
        for path, identity in created:
            if path.exists() and os.path.samestat(identity, path.stat()):
                path.unlink()
        raise


def main(args):
    # Direct callers of the original two-positional CLI need no new Namespace fields.
    defaults = dict(resource_dir=None, registry_sha256=None, expected_source_set=None, require_complete=False)
    result = run(argparse.Namespace(**(defaults | vars(args))))
    print(json.dumps(result))
    return result


def options(parser):
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument("sha256", nargs="?")
    parser.add_argument("--resource-dir", type=Path,
                        help="read-only Resource directory containing Common/Database")
    parser.add_argument("--registry-sha256", help="exact StageList.xml identity for directory input")
    parser.add_argument("--expected-source-set", help="verify all observed registered XML identities")
    parser.add_argument("--require-complete", action="store_true")
    parser.add_argument("--ids", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.set_defaults(run=run)


def register(commands):
    options(commands.add_parser("stage-registry", help="核对本地原始关卡注册清单或已选压缩包"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    options(parser)
    try:
        main(parser.parse_args())
    except (OSError, ValueError, tarfile.TarError) as problem:
        parser.exit(1, f"{problem}\n")
