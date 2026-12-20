"""【模块职责】校验并发布显式授权的配方和直接结算候选导出。
【上游入口与下游输出】工坊启动参数指定 JSON 和 SHA-256，只提供固定回环 GET。
【线程模型与不变量】启动读入后保存不变字节，不提供路径、上传或账号入口。
【安全修改指南】结算权重只作原文，原始缺项照实显示，不添加掉率或可制作承诺。
"""
from decimal import Decimal
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import stat
import sqlite3

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 4096
ROLE_CATALOG_SHA = "8190daa3c526925b9b60be9544ca0968419a3b236e8b2c8e43464814108ef56e"
ROLE_CATALOG_SIZE = 151207936
# Stocked ROLE categories from FeatureSchema.createInventoryTabMap and seedRoleConsumableTab.
# These are semantic labels for display, not a new wire tab binding.
REVIEWED_ROLE_CATEGORIES = frozenset(("EQUIPMENT_TAB", "CONSUME_TAB"))
SCHEMA = "zenith.recipe-codex.v1"
SCOPE = "approved-cn-crafting-only"
SETTLEMENT_CATALOG_SHA = "04f0ef161236594c40bcc4410fcf35910f220a478a6304be4518b97da8bb7e8c"
SETTLEMENT_FIELDS = {"schema", "scope", "catalogSha256", "itemId", "entries"}
SETTLEMENT_BROWSE = SETTLEMENT_FIELDS | {"difficulty", "clearRank", "stageCount", "unratedExcluded"}
SETTLEMENT_ROW = {"stageId", "stageLevel", "difficulty", "clearRank", "ruleId", "source",
                  "weight", "quantityMin", "quantityMax"}
HEX = re.compile(r"[0-9a-f]{64}")
TOP = {"schema", "scope", "sources", "staticCatalogSha256", "inventoryTabMapAvailable",
       "dropSourcesVerified", "recipeCount", "recipes"}
ROW = {"product", "productStatus", "shop", "recipeId", "quantity", "gold",
       "level", "tier", "source", "sourceSha256", "inputs"}
INPUT = {"code", "qty", "resolved", "status"}
STATUS = {"CATALOG_NOT_SUPPLIED", "DEFINITION_NOT_FOUND", "TAB_MAP_NOT_AVAILABLE",
          "TAB_NOT_MAPPED", "MULTIPLE_DEFINITIONS", "CATALOG_MAPPED"}
ASSETS = {
    "/zenith/recipes": ("zenith_recipes.html", "text/html; charset=utf-8"),
    "/zenith-recipes.js": ("zenith_recipes.js", "application/javascript; charset=utf-8"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def typed_fields(doc, expected):
    require(type(doc) is dict and set(doc) == expected, "unexpected or missing recipe fields")


def key(value):
    require(type(value) is str and 0 < len(value) <= 192, "invalid source identifier")
    require(value == value.strip() and value.isprintable(), "invalid source identifier")


def positive(value, low, high):
    require(type(value) is int and low <= value <= high, "recipe quantity/range outside supported bounds")


def valid_sha(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def source_map(sources):
    require(type(sources) is dict and 0 < len(sources) <= 64, "invalid source map")
    for path, digest in sources.items():
        require(type(path) is str and 0 < len(path) <= 384 and path.endswith(".xml"), "invalid source name")
        require(path.isprintable() and chr(92) not in path and ":" not in path, "invalid source name")
        require(all(part not in ("", ".", "..") for part in path.split("/")), "invalid source name")
        require(valid_sha(digest), "invalid source digest")


def increasing(bounds):
    require(type(bounds) is list and len(bounds) == 2, "invalid recipe range")
    for value in bounds:
        positive(value, 0, 2147483647)
    require(bounds[0] <= bounds[1], "descending recipe range")


def status(value, has_catalog, has_tabs):
    require(type(value) is str and value in STATUS, "unknown recipe status")
    if not has_catalog:
        require(value == "CATALOG_NOT_SUPPLIED", "unbound static resolution")
    else:
        require(value != "CATALOG_NOT_SUPPLIED", "status does not match source")
    if value in ("CATALOG_MAPPED", "TAB_NOT_MAPPED"):
        require(has_tabs, "required tab map not available")
    if value == "TAB_MAP_NOT_AVAILABLE":
        require(not has_tabs, "unexpected missing tab-map status")


def validate_row(row, sources, has_catalog, has_tabs):
    typed_fields(row, ROW)
    key(row["product"])
    key(row["shop"])
    status(row["productStatus"], has_catalog, has_tabs)
    positive(row["recipeId"], 1, 2147483647)
    positive(row["quantity"], 1, 2147483647)
    positive(row["gold"], 0, 2147483647)
    increasing(row["level"])
    increasing(row["tier"])
    origin = row["source"]
    require(type(origin) is str and origin in sources, "recipe source not pinned")
    require(row["sourceSha256"] == sources[origin], "recipe source digest mismatch")
    inputs = row["inputs"]
    require(type(inputs) is list and 0 < len(inputs) <= 32, "invalid ingredients")
    seen = set()
    for ingredient in inputs:
        typed_fields(ingredient, INPUT)
        item = ingredient["code"]
        key(item)
        require(item not in seen, "ambiguous ingredient count")
        seen.add(item)
        positive(ingredient["qty"], 1, 2147483647)
        reason = ingredient["status"]
        status(reason, has_catalog, has_tabs)
        require(ingredient["resolved"] is (reason == "CATALOG_MAPPED"), "invalid ingredient resolution")


def validate(doc):
    typed_fields(doc, TOP)
    require(doc["schema"] == SCHEMA and doc["scope"] == SCOPE, "not a flat approved recipe export")
    require(doc["dropSourcesVerified"] is False, "workshop has no verified drop sources")
    count = doc["recipeCount"]
    positive(count, 1, MAX_ROWS)
    rows = doc["recipes"]
    require(type(rows) is list and count == len(rows), "wrong recipe count")
    fingerprint = doc["staticCatalogSha256"]
    require(fingerprint is None or valid_sha(fingerprint), "invalid static catalogue digest")
    tabs = doc["inventoryTabMapAvailable"]
    require(type(tabs) is bool and (not tabs or fingerprint is not None), "invalid static tab-map status")
    sources = doc["sources"]
    source_map(sources)
    identities = set()
    for row in rows:
        validate_row(row, sources, fingerprint is not None, tabs)
        identity = row["shop"], row["recipeId"]
        require(identity not in identities, "duplicate shop recipe")
        identities.add(identity)


def unique_fields(entries):
    result = {}
    for name, value in entries:
        require(name not in result, "duplicate JSON field")
        result[name] = value
    return result


def invalid_constant(value):
    raise ValueError("Invalid numeric constant in recipe export: " + value)


def read_local(path, size_limit=MAX_BYTES):
    public = path.absolute()
    require(public == public.resolve(strict=True) and not public.is_symlink(), "choose a regular recipe JSON file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(public, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= size_limit, "invalid guide export size")
        raw = stream.read(size_limit + 1)
    require(len(raw) == info.st_size, "recipe export size changed")
    return raw


def verify_role_static(path):
    regular = path.absolute()
    require(regular == regular.resolve(strict=True) and regular.is_file(), "choose the approved static catalogue")
    require(regular.stat().st_size == ROLE_CATALOG_SIZE, "unexpected static catalogue size")
    with regular.open("rb") as stream:
        require(file_digest(stream, "sha256").hexdigest() == ROLE_CATALOG_SHA, "static catalogue digest mismatch")
    return regular


def role_definitions(path):
    from contextlib import closing

    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as catalog:
        rows = catalog.execute("SELECT Id,count(*),min(InventoryTab) FROM ItemInfo GROUP BY Id")
        return {key: (count, tab) for key, count, tab in rows if key}


def role_status(items, key):
    count, tab = items.get(key, (0, None))
    if count == 0:
        return "DEFINITION_NOT_FOUND"
    if count != 1:
        return "MULTIPLE_DEFINITIONS"
    if tab in REVIEWED_ROLE_CATEGORIES:
        return "REVIEWED_ROLE"
    return "ROLE_TAB_UNVERIFIED"


def annotate_role_catalog(doc, path):
    require(doc["staticCatalogSha256"] == ROLE_CATALOG_SHA, "recipe view and ROLE catalogue must share a source")
    approved = verify_role_static(path)
    definitions = role_definitions(approved)
    verify_role_static(approved)
    for row in doc["recipes"]:
        row["roleTab"] = role_status(definitions, row["product"])
        for ingredient in row["inputs"]:
            ingredient["roleTab"] = role_status(definitions, ingredient["code"])
    response = json.dumps(doc, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    require(len(response) <= MAX_BYTES, "annotated recipe view is too large")
    return response


def arguments_used(args):
    return bool(args.recipe_catalog or args.recipe_catalog_sha256 or args.recipe_role_static)


def configure_workshop(args):
    return configure(args.recipe_catalog, args.recipe_catalog_sha256, args.recipe_role_static)


def configure(path, pinned, role_static=None):
    if path is None and pinned is None and role_static is None:
        return None
    require(path is not None and valid_sha(pinned), "provide a JSON file and its exact SHA-256 together")
    raw = read_local(path)
    require(sha256(raw).hexdigest() == pinned, "recipe export does not match the supplied digest")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields, parse_constant=invalid_constant)
    validate(doc)
    if role_static is not None:
        return annotate_role_catalog(doc, role_static)
    return raw


def validate_settlement(doc):
    browse = isinstance(doc, dict) and doc.get("schema") == "zenith.settlement-drop-search.v2"
    if browse:
        typed_fields(doc, SETTLEMENT_BROWSE)
        key(doc["difficulty"])
        key(doc["clearRank"])
        positive(doc["stageCount"], 0, 1024)
        positive(doc["unratedExcluded"], 0, 1024 - doc["stageCount"])
    else:
        typed_fields(doc, SETTLEMENT_FIELDS)
        require(doc["schema"] == "zenith.settlement-drop-source.v1", "invalid settlement schema")
    require(doc["scope"] == "static-direct-base-settlement-only", "not a direct base settlement source")
    require(doc["catalogSha256"] == SETTLEMENT_CATALOG_SHA, "settlement catalogue version differs")
    key(doc["itemId"])
    entries = doc["entries"]
    maximum = doc["stageCount"] if browse else 1
    require(isinstance(entries, list) and len(entries) <= maximum, "invalid query size")
    if browse:
        require(len(entries) == maximum, "incorrect browse result count")
    names = set()
    for row in entries:
        validate_settlement_row(row)
        if browse:
            pair = row["difficulty"], row["clearRank"]
            require(pair == (doc["difficulty"], doc["clearRank"]), "different source mode")
            require(row["stageId"] not in names, "ambiguous stage result")
            names.add(row["stageId"])


def validate_settlement_row(row):
    typed_fields(row, SETTLEMENT_ROW)
    for field in ("stageId", "difficulty", "clearRank", "ruleId"):
        key(row[field])
    positive(row["stageLevel"], 1, 150)
    positive(row["quantityMin"], 1, 2147483647)
    positive(row["quantityMax"], row["quantityMin"], 2147483647)
    source = row["source"]
    require(isinstance(source, str) and re.fullmatch(r"Item/DropRules/[A-Za-z0-9_]+\.xml", source),
            "expected a relative drop rule source")
    weight = row["weight"]
    require(isinstance(weight, str) and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,32})?", weight),
            "expected a finite decimal source weight")
    require(Decimal(weight) > 0, "weight is not a direct candidate")


def configure_settlement(path, pinned):
    if path is None and pinned is None:
        return None
    require(path is not None and valid_sha(pinned), "provide settlement export and its SHA-256 together")
    raw = read_local(path, 256 * 1024)
    require(sha256(raw).hexdigest() == pinned, "settlement export digest differs")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields, parse_constant=invalid_constant)
    validate_settlement(doc)
    return raw


BOSS_FIELDS = {"schema", "scope", "catalogSha256", "stageId", "difficulty", "rank", "npcId",
               "itemId", "dropSource", "itemSource", "probabilityVerified", "pickupVerified"}
BOSS_CATALOG_SHA = "8190daa3c526925b9b60be9544ca0968419a3b236e8b2c8e43464814108ef56e"


BOSS_ROW = {"stageId", "difficulty", "npcId", "dropSource"}
BOSS_SEARCH = (BOSS_FIELDS - BOSS_ROW - {"rank"}) | {
    "entries", "stagesInspected", "stageFilesUnavailable", "coverageComplete"}


def verify_boss_path(value):
    require(isinstance(value, str) and re.fullmatch(r"Item/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+[.]xml", value),
            "invalid local boss source label")


def verify_boss_row(row):
    for field in ("stageId", "difficulty", "npcId"):
        key(row[field])
    verify_boss_path(row["dropSource"])
    require(row["dropSource"].endswith("_CN.xml"), "not an active CN source label")


def verify_boss_search(doc):
    require(doc["coverageComplete"] is False, "unsupported coverage claim")
    positive(doc["stagesInspected"], 0, 1024)
    positive(doc["stageFilesUnavailable"], 0, 1024)
    rows = doc["entries"]
    require(isinstance(rows, list) and len(rows) <= 4096, "boss source result count")
    seen = set()
    for row in rows:
        typed_fields(row, BOSS_ROW)
        verify_boss_row(row)
        identity = tuple(row[field] for field in ("stageId", "difficulty", "npcId"))
        require(identity not in seen, "duplicate boss source")
        seen.add(identity)


def configure_boss_source(options):
    if options is None:
        return None
    path, pinned, target = options
    require(valid_sha(pinned), "expected owner-pinned boss report SHA-256")
    key(target)
    raw = read_local(Path(path), 1024 * 1024)
    require(sha256(raw).hexdigest() == pinned, "boss source export digest differs")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields, parse_constant=invalid_constant)
    reverse = isinstance(doc, dict) and doc.get("schema") == "zenith.boss-drop-search.v2"
    typed_fields(doc, BOSS_SEARCH if reverse else BOSS_FIELDS)
    require(doc["scope"] == "static-explicit-NPC-item-list-only", "invalid boss source schema")
    require(doc["catalogSha256"] == BOSS_CATALOG_SHA and doc["itemId"] == target, "different boss source target")
    verify_boss_path(doc["itemSource"])
    require(doc["probabilityVerified"] is False and doc["pickupVerified"] is False,
            "unsupported probability or authority claim")
    if reverse:
        verify_boss_search(doc)
    else:
        require(len(raw) <= 4096 and doc["schema"] == "zenith.boss-drop-source.v1" and doc["rank"] == "BOSS",
                "invalid single boss source schema")
        verify_boss_row(doc)
    return raw


def get(handler):
    path = handler.path
    if path in ASSETS:
        name, mime = ASSETS[path]
        handler.reply((ROOT / name).read_bytes(), mime)
        return True
    exports = {"/zenith/recipes-data": handler.server.zenith_recipes,
               "/zenith/settlement-source-data": handler.server.zenith_settlement,
               "/zenith/boss-source-data": getattr(handler.server, "zenith_boss_source", None),
               "/zenith/jewel-preview-data": getattr(handler.server, "zenith_jewel", None)}
    if path not in exports:
        return False
    raw = exports[path]
    if raw is None:
        handler.reply(b'{"error":"no approved guide export"}', "application/json; charset=utf-8", 404)
    else:
        handler.reply(raw, "application/json; charset=utf-8")
    return True
