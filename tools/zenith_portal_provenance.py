# 【模块职责】沿有向门读取缺失演员与模型声明，交叉核对静态资源审计。
# 【上游入口与下游输出】传入原审计及其各项来源，标准输出逐向证据和来源摘要。
# 【线程模型与不变量】单进程只读；校验同版结构与计数，不修改原审计，也不补写资源键。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑同名测试；未知、空默认网格及路径候选均不能当作已就绪。
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from zenith_portal_book import PortalBook
from zenith_portal_audit import binding_failures
from zenith_preload_actors import ActorGraph, MODEL, decode
from zenith_preload_schedule import build_schedules, token
from zenith_preload_store import sha
from zenith_portal_identity import bindings
from zenith_preload_sdb import Reader, stage_hash, require
from zenith_preload_store import NPCS, reader, rows as records


def source_token(value):
    if not value:
        return "-"
    return token(value)


def offline_rows(db):
    require(db.is_file() and not db.is_symlink(), "expected one offline NPC table")
    with reader(db, (NPCS,)) as connection:
        yield from records(connection, NPCS)


def describe_mesh(raw):
    node = decode(raw, "ModelInfo")
    knobs = node.findall("DefaultMesh")
    bones = node.findall("SkeletonFilename")
    if (len(knobs) == 1 and knobs[0].get("type") == "array" and not len(knobs[0])
            and not (knobs[0].text or "").strip() and len(bones) == 1
            and bones[0].get("type") == "resource"
            and bones[0].get("value", "").casefold().endswith(".bone")):
        return "declared_empty_default_mesh"
    return "unproven_default_mesh"


def path_boundary(raw, sizes):
    # Use a folded spelling solely as diagnostic evidence; never add it to a plan.
    key = raw.replace("\\", "/").casefold()
    if not key.startswith("/") or key.startswith("//") or "//" not in key[1:]:
        return "unproven_path", None
    pieces = [x for x in key[1:].split("/") if x]
    if any(x in (".", "..") or ":" in x or any(ord(c) < 32 for c in x) for x in pieces):
        return "unproven_path", None
    sample = "/".join(pieces)
    if sizes.get(sample) is None or not sample.endswith(MODEL):
        return "unproven_path", None
    return "duplicate_separator_archive_candidate", sample


class Inspector(PortalBook):
    def __init__(self, names):
        super().__init__(names)
        self.unbound_models = {}

    def expand(self, stage, actors, sizes):
        selected = self.selected[stage]
        super().expand(stage, actors, sizes)
        for sector in selected:
            need = self.requirements[stage, sector]
            self.unbound_models[stage, sector] = sorted(need.keys & actors.unbound)


def read_xml(path, consumed=None):
    require(path.is_file() and not path.is_symlink(), "not an XML record")
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        require(0 < size <= 64 << 20, "invalid XML length")
        raw = stream.read(size + 1)
    require(len(raw) == size, "XML length changed")
    if consumed is not None:
        consumed[path] = sha256(raw).hexdigest()
    plain = raw.replace(b"\0", b"").upper()
    if b"<!DTD" in plain or b"<!DOCTYPE" in plain or b"<!ENTITY" in plain:
        raise ValueError("unexpected XML declarations")
    return ET.fromstring(raw)


def xml_index(paths, tag, wanted, consumed=None):
    matches = defaultdict(dict)
    unreadable = []
    for path in sorted(paths, key=lambda item: item.as_posix()):
        try:
            root = read_xml(path, consumed)
        except (ET.ParseError, ValueError, OSError):
            unreadable.append(path)
            continue
        for node in root.iter(tag):
            value = node.get("value", "")
            digest = source_token(value)
            if digest in wanted:
                matches[digest][path] = value
    return matches, unreadable


def find_records(db, wanted):
    return index_records(offline_rows(db), wanted)


def index_records(records_to_match, wanted):
    rows = {}
    for key, blob in records_to_match:
        row = Reader(blob)
        name = row.string()
        require(stage_hash(name) == key, "NPC key mismatch")
        digest = source_token(name)
        if digest in wanted:
            for _ in range(3):
                row.string()
            require(digest not in rows, "ambiguous NPC")
            rows[digest] = (key, row.string())
    return rows


def authored_stage(stores, graph, entry, requested):
    from zenith_preload_schedule import layers

    name = entry["id"]
    result = {}
    for sector in layers(stores, graph, entry):
        identity = name, sector.name
        if identity in requested:
            result[identity] = {path for path in sector.resources() if path}
    return result


def authored_sets(pair, handoff, wanted, preview):
    # Independent read of original source-bound preview/later lists, not graph-derived path spelling.
    from zenith_preload import HEAD, TAIL
    from zenith_preload_store import reader, PRELOAD, STAGES
    out = {}
    with reader(preview / HEAD, PRELOAD) as head, reader(preview / TAIL, (STAGES,)) as tail:
        for item in pair:
            name = item["id"]
            if name in wanted:
                out.update(authored_stage((head, tail), handoff[name], item, wanted[name]))
    return out


def check_audit(book, audited, rows):
    if audited["formal_acceptance"] is not False or book.summary() != audited["topology"]:
        raise ValueError("audit topology or scope drift")
    if binding_failures(book) != audited["binding_failure_reasons"]:
        raise ValueError("audit binding classification drift")
    grouped = Counter(st for st, *_ in rows)
    current = book.routes.keys()
    if current != audited["stages"].keys():
        raise ValueError("audit stage set drift")
    for stage in current:
        observed = sum(map(len, book.routes[stage].values()))
        record = audited["stages"][stage]
        if observed != record["directed"] or grouped[stage] != record["unresolved"]:
            raise ValueError("audit stage directional counts drift")
    if audited["totals"]["unresolved"] != len(rows):
        raise ValueError("audit total unresolved drift")


def directed_routes(book):
    for stage, sectors in sorted(book.routes.items()):
        for origin, choices in sorted(sectors.items()):
            yield from ((stage, origin, door) for door in choices)


def pending(book, graph):
    tally = Counter()
    places = defaultdict(set)
    tokens = set()
    unresolved = []
    for stage, origin, door in directed_routes(book):
        target = stage, door.target
        need = book.requirements[target]
        if not need.unbound:
            continue
        tally.update(dict(need.causes))
        unresolved.append((stage, origin, door, need.causes))
        absent = graph[stage]["sectors"][door.target]["absent_initial"]
        tokens.update(absent)
        if absent:
            places[stage].add(target)
    return tally, unresolved, places, tokens


def reported_actor(key, digest, count, lookup):
    stage, _ = key
    npc, authored, sizes, stage_xml, actor_xml, root = lookup
    matches = sorted(p.relative_to(root).as_posix() for p in actor_xml[digest])
    scenes = sorted(p.relative_to(root).as_posix() for p in stage_xml[digest] if p.stem == stage)
    event = dict(spawn_sha256=digest, count=count, exact_xml_ids=matches, stage_xml=scenes)
    if digest not in npc:
        event["source"] = "unproven_npc_definition"
        if not matches and scenes:
            event["source"] = "missing_exact_npc_sdb_and_parsed_xml"
        return event
    pk, raw = npc[digest]
    kind, candidate = path_boundary(raw, sizes)
    match = raw in authored.get(key, ())
    if not match:
        kind = "unproven_path"
    event.update(source=kind, sdb_hash=pk, preload_exact_spelling=match)
    if match and candidate is not None:
        event["inventory_candidate_not_bound"] = candidate
        event["raw_path_sha256"] = token(raw)
    return event


def scope_files(root, path):
    folder = root / path
    require(folder.is_dir() and not folder.is_symlink(), "missing XML input directory")
    files = sorted(folder.rglob("*.xml"), key=lambda file: file.relative_to(root).as_posix())
    require(0 < len(files) <= 10000, "unsupported XML input count")
    require(all(f.resolve() == f.absolute() and f.is_file() for f in files), "XML input alias")
    return files


def inventory_fingerprint(root, files, consumed=None):
    from zenith_portal_identity import digest
    hashes = {file: sha(file) for file in files} if consumed is None else consumed
    require(hashes.keys() == set(files), "XML snapshot incomplete")
    return digest((file.relative_to(root).as_posix(), hashes[file]) for file in files)


def mesh_evidence(model, path):
    raw = path.read_bytes()
    return dict(source=describe_mesh(raw), model=model, sha256=sha256(raw).hexdigest())


def direction_reports(book, rows, actors, graph, lookup):
    out = []
    for stage, origin, door, causes in rows:
        key = stage, door.target
        evidence = [mesh_evidence(model, actors.files[model]) for model in book.unbound_models[key]]
        absent = graph[stage]["sectors"][door.target]["absent_initial"]
        evidence.extend(reported_actor(key, digest, count, lookup) for digest, count in sorted(absent.items()))
        out.append(dict(stage=stage, origin=origin, gate=door.gate, target=door.target,
                        arrival=door.arrival, causes=dict(causes), evidence=evidence))
    return out


def inspected_book(opts, pair, audited):
    book = Inspector([x["id"] for x in pair])
    args = SimpleNamespace(preview_out=opts.preview, handoff=opts.handoff, sdb=opts.sdb,
                           inventory=opts.inventory,
                           portal_table=opts.table, portal_sha256=audited["table_sha256"])
    actors = ActorGraph(opts.actors)
    for stage, _, sizes in build_schedules(args, book=book):
        book.expand(stage, actors, sizes)
    return book, actors, sizes


def run(opts):
    preview, handoff, sdb = opts.preview, opts.handoff, opts.sdb
    table, audit = opts.table, opts.audit
    xml = opts.xml
    sources = [handoff, audit, table, opts.inventory, sdb / "NpcList.db", preview / "preload-check.json"]
    signature = [sha(path) for path in sources]
    audited = json.loads(audit.read_bytes())
    if audited["scope"] != "static directed demand, not player timings":
        raise ValueError("not a static portal audit")
    if sha(handoff) != audited["handoff_sha256"]:
        raise ValueError("audit/handoff digest mismatch")
    pair = json.loads((preview / "preload-check.json").read_bytes())["stages"]
    graph = json.loads(handoff.read_bytes())["stages"]
    book, actors, sizes = inspected_book(opts, pair, audited)
    tally, rows, places, tokens = pending(book, graph)
    require(audited.get("binding_sha256") == bindings(book), "audit destination bindings changed")
    check_audit(book, audited, rows)
    summary = book.summary()
    npc = find_records(sdb / "NpcList.db", tokens)
    stages = scope_files(xml, "Stage")
    definitions = scope_files(xml, "NpcList")
    consumed = {}
    xstage, xstage_bad = xml_index(stages, "NpcId", tokens, consumed)
    xnpc, xnpc_bad = xml_index(definitions, "Id", tokens, consumed)
    tree = inventory_fingerprint(xml, stages + definitions, consumed)
    authored = authored_sets(pair, graph, places, preview)
    lookup = npc, authored, sizes, xstage, xnpc, xml
    out = direction_reports(book, rows, actors, graph, lookup)
    require(tree == inventory_fingerprint(xml, stages + definitions), "XML tree changed")
    require(signature == [sha(path) for path in sources], "evidence changed while reading")
    return dict(scope="offline provenance only; no path alias or model substitution",
                current_xml_sha256=tree, stage_xml=len(stages), actor_xml=len(definitions),
                formal_acceptance=False, audit_sha256=sha(audit), table_sha256=sha(table),
                handoff_sha256=sha(handoff), npc_sdb_sha256=sha(sdb / "NpcList.db"),
                inventory_sha256=sha(opts.inventory), actor_graph_sha256=actors.audit()["sha256"],
                topology=summary, unresolved=len(rows), causes=dict(tally), directions=out,
                exclusions=dict(unparsed_stage_xml=len(xstage_bad), unparsed_npc_xml=len(xnpc_bad),
                                runtime_path_resolution="unverified", runtime_visibility="unverified"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cross-check portal binding evidence without granting readiness")
    for flag in ("preview", "handoff", "actors", "xml", "sdb", "table", "audit", "inventory"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    report = run(args)
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    exclusions = report["exclusions"]
    if exclusions["unparsed_stage_xml"] or exclusions["unparsed_npc_xml"]:
        raise SystemExit(2)
    raise SystemExit(bool(report["unresolved"]))
