# 【模块职责】按真实模型和网格描述文件展开分层预载；演员骨架、默认网格和候选开场波次优先。
# 【上游入口与下游输出】预载计划输入出生扇区与本地资源根，输出去重后的同步集、延后集及未解引用计数。
# 【线程模型与不变量】单线程解析并校验大小、摘要、类型和环；不猜服装覆盖、技能动作或未提供的资源。
# 【安全修改指南（供人类与轻量 AI 阅读）】先跑 test_zenith_preload_actors.py。背景面与自定义装备不是默认网格，不把缺文件当作空模型。

from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from p6_assets import key
from p9_turbo_v5_mapload_compiler import asset_index
from zenith_preload_sdb import require
from zenith_actor_tables import actor_table, table_links
from zenith_preload_store import sha

MODEL = ".modelinfo"
MESH = ".meshinfo"
DOCUMENTS = {MODEL: "ModelInfo", MESH: "MeshInfo"}
CORE = {MODEL, MESH, ".mesh", ".meshcluster", ".bone", ".anim"}
IMAGES = {".tga", ".dds"}


def virtual(source, text):
    require(0 < len(text) <= 512 and not any(ord(c) < 32 for c in text), "invalid path length/control")
    clean = text.replace("\\", "/").casefold()
    if clean.startswith("/"):
        return key(clean[1:])
    if clean.startswith("resource/"):
        return key(clean[9:])
    # 有些贴图位于兄弟目录。只按虚拟段折叠父级，绝不拼接到操作系统路径。
    segments = list(PurePosixPath(key(source)).parent.parts)
    for part in clean.split("/"):
        if part == "..":
            require(segments, "asset reference escapes resource root")
            segments.pop()
        else:
            segments.append(key(part))
    return key("/".join(segments))


def decode(raw, kind):
    require(0 < len(raw) <= 4 << 20, "oversized model declaration")
    plain = raw.replace(b"\0", b"").upper()
    require(b"<!DOCTYPE" not in plain and b"<!ENTITY" not in plain, "markup extensions disabled")
    root = ElementTree.fromstring(raw)
    require(root.tag == "allm" and len(root) == 1 and root[0].tag == kind, "unknown model envelope")
    return root[0]


def named_fields(node, wanted):
    return [item for item in node if item.tag == wanted and item.get("type") == "resource"]


def require_shape(node, links):
    if node.tag == "MeshInfo":
        fields = named_fields(node, "Filename")
        require(len(fields) == 1, "mesh reference count")
        require(fields[0].get("value", "").lower().endswith((".mesh", ".meshcluster")), "bad mesh")
    if node.tag == "ModelInfo":
        skeleton = named_fields(node, "SkeletonFilename")
        require(len(skeleton) <= 1, "ambiguous skeleton")
        if skeleton:
            require(skeleton[0].get("value", "").casefold().endswith(".bone"), "ambiguous skeleton type")
    require(len(links) <= 4096, "oversized actor fanout")


def parse_document(name, raw):
    node = decode(raw, DOCUMENTS[PurePosixPath(name).suffix])
    links = set()
    for item in node.iter():
        if item.get("type") != "resource":
            continue
        value = item.get("value")
        require(isinstance(value, str), "missing resource value")
        if value:
            links.add(virtual(name, value))
    require_shape(node, links)
    return frozenset(links)


@dataclass
class Expansion:
    core: set = field(default_factory=set)
    images: set = field(default_factory=set)
    optional: set = field(default_factory=set)
    unknown: set = field(default_factory=set)
    missing: set = field(default_factory=set)
    external: set = field(default_factory=set)
    active: set = field(default_factory=set)


class ActorGraph:
    def __init__(self, root):
        anchor = Path(root)
        require(anchor.is_dir() and not anchor.is_symlink(), "expected asset root")
        self.root = anchor.resolve()
        self.files, _, _ = asset_index(self.root, set(DOCUMENTS) | {".xml"})
        self.options = {}
        self.links = {}
        self.digests = {}
        self.missing = set()
        self.opaque = set()
        self.unbound = set()
        self.edges = Counter()

    def links_for(self, name, sizes):
        if name in self.links:
            return self.links[name]
        require(len(self.links) < 65536, "too many actor documents")
        pathname = self.files.get(name)
        if not pathname or sizes.get(name) is None:
            self.missing.add(name)
            return None
        require(pathname.resolve().is_relative_to(self.root) and not pathname.is_symlink(), "indirect actor")
        require(0 < pathname.stat().st_size == sizes[name] <= 4 << 20, "actor length drift")
        raw = pathname.read_bytes()
        require(len(raw) == sizes[name], "actor length changed")
        kind = actor_table(name)
        if kind:
            value, choices = table_links(decode(raw, kind), name, virtual)
            self.options[name] = choices
        else:
            value = parse_document(name, raw)
        self.digests[name] = sha256(raw).hexdigest()
        self.links[name] = value
        if name.endswith(MODEL) and not any(k.endswith(MESH) for k in value):
            self.unbound.add(name)
        for child in value:
            self.edges[PurePosixPath(child).suffix] += 1
        return value

    def visit(self, name, sizes, found):
        require(name not in found.active, "cycle in actor dependencies")
        if name in found.core:
            return
        require(len(found.active) < 32 and len(found.core) < 65536, "excessive nesting or fanout")
        found.core.add(name)
        if sizes.get(name) is None:
            found.external.add(name)
        if PurePosixPath(name).suffix not in DOCUMENTS and not actor_table(name):
            return
        children = self.links_for(name, sizes)
        if children is None:
            found.missing.add(name)
            return
        found.optional.update(self.options.get(name, ()))
        found.active.add(name)
        for child in sorted(children):
            self.expand(child, sizes, found)
        found.active.remove(name)

    def expand(self, name, sizes, found):
        suffix = PurePosixPath(name).suffix
        if suffix in CORE or actor_table(name):
            self.visit(name, sizes, found)
        elif suffix in IMAGES:
            found.images.add(name)
        else:
            self.opaque.add(name)
            found.unknown.add(name)

    def expand_group(self, names, sizes):
        found = Expansion()
        for name in sorted(names):
            if name.endswith(MODEL):
                self.visit(name, sizes, found)
        return found

    def replacements(self, names, sizes):
        found = Expansion()
        for name in sorted(names):
            self.visit(name, sizes, found)
        require(not found.optional, "nested gear replacement requires review")
        return found

    def apply(self, plan, sizes):
        immediate = plan.entry | plan.start_waves
        first = self.expand_group(immediate, sizes)
        rest = self.expand_group(plan.later - immediate, sizes)
        alternatives = self.replacements(first.optional | rest.optional, sizes)
        plan.counts["replacement_candidates"] += len(first.optional | rest.optional)
        plan.counts["replacement_missing"] += len(alternatives.missing)
        plan.counts["replacement_unknown"] += len(alternatives.external | alternatives.unknown)
        plan.later.update(alternatives.core | alternatives.images)
        plan.entry.update(first.core)
        plan.later.update(first.images | rest.core | rest.images)
        plan.later.difference_update(plan.entry)
        plan.counts["entry_wave_models"] += len(plan.start_waves)
        plan.counts["entry_missing_documents"] += len(first.missing)
        plan.counts["entry_unsupported"] += len(first.unknown)
        plan.counts["entry_no_default_mesh"] += len(first.core & self.unbound)
        plan.counts["entry_unknown_keys"] += len(first.external)
        plan.counts["later_missing_documents"] += len(rest.missing)
        plan.counts["later_unsupported"] += len(rest.unknown)
        plan.counts["later_no_default_mesh"] += len(rest.core & self.unbound)
        plan.counts["later_unknown_keys"] += len(rest.external)

    def audit(self):
        for name, digest in self.digests.items():
            require(sha(self.files[name]) == digest, "actor changed during scheduling")
        serial = json.dumps(self.digests, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        return dict(documents=len(self.links), configuration_tables=len(self.options),
                    missing=len(self.missing), unsupported=len(self.opaque),
                    models_without_static_mesh=len(self.unbound),
                    counts=dict(self.edges), sha256=sha256(serial.encode()).hexdigest(),
                    entry_waves="all spawn candidates in the entry sector, not actual appearance time")
