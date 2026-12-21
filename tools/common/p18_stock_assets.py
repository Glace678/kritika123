"""【模块职责】把经核实的八张业务表、原始注册表与全部动作索引构建为私有资源集。
【上游入口与下游输出】共用服务端 stock catalog 读取器；输出十份原字节、保序 SQLite 索引和数据包摘要。
【线程模型与不变量】限量流式读一个授权快照；按原表名、父子顺序、属性入库，不覆盖原版路径。
【安全修改指南】不读受保护资源，不推测残缺表，不把结构化 item 数当作玩法已验收。
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import sqlite3
import importlib.util
from . import p18_native_catalog

SOURCE = "514cbc0d1e2f2347dc1dffcf790d01a58aba9f1e6673eec71faba9d8a2b0747b"
REGISTRY = "f945c5e7502c987f01f3d60ecde2911667728c14ba41bee1e7014e4b03aaeb3e"
FILES = {
    "ArmorGaugeInfoPath": ("Resource/Common/Database/ArmorGaugeInfo.xml", 4),
    "ToughnessGaugeInfoPath": ("Resource/Common/Database/ToughnessGaugeInfo.xml", 5),
    "StageCorrectSettingInfoPath": ("Resource/Common/Database/StageCorrectSettingInfo.xml", 854),
    "RoleCombatInfoPath": ("Resource/Common/Database/RoleCombatInfo.xml", 16),
    "EnhanceFailRewardInfoPath": ("Resource/Common/Database/Item/EnhanceFailRewardInfo.xml", 1741),
    "InheritEnhanceInfoPath": ("Resource/Common/Database/Item/InheritEnhanceInfo.xml", 43),
    "PracticeStageInfoPath": ("Resource/Common/Database/Stage/PracticeStageInfo.xml", 312),
    "AvatarDyePaletteInfoPath": ("Resource/Common/Database/Item/AvatarDyePaletteInfo.xml", 31),
}


def permitted_stock(complete=True):
    names = {"stock/" + PurePosixPath(path).name for path, _ in FILES.values()}
    if complete:
        names.update("stock/" + n for n in p18_native_catalog.NAMES)
    return names | {"stock/p18_stock_index.sqlite"}


def reader(server_root):
    helper = server_root / "tools" / "p18_stock_catalog.py"
    if not helper.is_file():
        raise ValueError("expected the paired Phase 18 server checkout with p18_stock_catalog.py")
    if helper.is_symlink() or hashlib.sha256(helper.read_bytes()).hexdigest() != (
        "78b7850a0654343eaa744e5b1a6941c42347af67f519b0ee9aab6eec12cfd765"
    ):
        raise ValueError("paired reader differs from the reviewed source; update its pin after review")
    spec = importlib.util.spec_from_file_location("phase18_reviewed_stock", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def approved_source(path, helpers):
    with path.open("rb") as source:
        raw = source.read(helpers.MAX_COMPRESSED + 1)
    if len(raw) > helpers.MAX_COMPRESSED or helpers.checksum(raw) != SOURCE:
        raise ValueError("not the declared clear runtime snapshot; original files were not touched")
    _, selected = helpers.read_snapshot(raw, include_action_index=True)
    if helpers.checksum(selected[helpers.REGISTRY]) != REGISTRY:
        raise ValueError("runtime registry did not match")
    listed = set(helpers.registry(selected[helpers.REGISTRY]))
    return selected, listed


def schema(db):
    db.executescript("""
        CREATE TABLE sheets(name TEXT PRIMARY KEY,resource_path TEXT,sha256 TEXT,items INTEGER);
        CREATE TABLE nodes(sheet TEXT,id INTEGER,parent_id INTEGER,position INTEGER,tag TEXT,
                           value TEXT,kind TEXT,attrs_json TEXT,text TEXT,tail TEXT,
                           PRIMARY KEY(sheet,id)) WITHOUT ROWID;
        CREATE INDEX node_field ON nodes(sheet,tag,value);
        CREATE INDEX node_children ON nodes(sheet,parent_id,position);
    """)


def nodes(sheet, element):
    pending = [(element, None, 0)]
    node_id = 0
    while pending:
        node, parent, position = pending.pop()
        node_id += 1
        yield (sheet, node_id, parent, position, node.tag, node.get("value"), node.get("type"),
               json.dumps(node.attrib, ensure_ascii=False, separators=(",", ":")), node.text, node.tail)
        for idx in reversed(range(len(node))):
            pending.append((node[idx], node_id, idx))


def add_table(db, folder, key, selected, listed, helpers):
    src_path, expected_items = FILES[key]
    registered = "/" + src_path.removeprefix("Resource/Common/")
    candidates = [value for tag, value in listed if tag == key and value.casefold() == registered.casefold()]
    if len(candidates) != 1:
        raise ValueError("missing or ambiguous original registration: " + key)
    raw = selected[src_path]
    element = helpers.xml_root(raw)
    count = sum(n.tag == "item" for n in element.iter())
    if count != expected_items:
        raise ValueError("item count changed in " + key)
    target = folder / PurePosixPath(src_path).name
    target.write_bytes(raw)
    fingerprint = hashlib.sha256(raw).hexdigest()
    db.execute("INSERT INTO sheets VALUES(?,?,?,?)", (key, candidates[0], fingerprint, count))
    db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?)", nodes(key, element))
    return target


def make_index(folder, selected, listed, helpers):
    file = folder / "p18_stock_index.sqlite"
    db = sqlite3.connect(file)
    try:
        schema(db)
        paths = [add_table(db, folder, key, selected, listed, helpers) for key in sorted(FILES)]
        native_files, native_counts = p18_native_catalog.insert_original(db, folder, selected, helpers)
        paths.extend(native_files)
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("new stock index did not pass SQLite integrity check")
        count = db.execute("SELECT count(*) FROM nodes").fetchone()[0]
        items = db.execute("SELECT sum(items) FROM sheets").fetchone()[0]
    finally:
        db.close()
    return paths + [file], count, items, native_counts


def build(server_root, archive, output, compare_legacy=False):
    from .p18_shaders import new_stage, index
    helpers = reader(server_root)
    selected, listed = approved_source(archive, helpers)
    with new_stage(output) as stage:
        folder = stage / "stock"
        folder.mkdir()
        paths, count, items, native = make_index(folder, selected, listed, helpers)
        result = index(stage, paths, "stock-faithful-catalog-v2")
    result.update(output=str(output), original_tables=len(FILES), structural_items=items,
                  indexed_nodes=count, native_catalog=native)
    if compare_legacy:
        data = Path(__file__).resolve().parents[2] / "kritika_test/fast_overlay_turbo/Database"
        result["legacy_action_lists"] = {
            name: p18_native_catalog.legacy_counts(selected[helpers.ACTION_INDEX], (data / name).read_bytes(), helpers)
            for name in ("ActionCommandList_Turbo.xml", "OverrideCommandList_Turbo.xml")
        }
    return result
