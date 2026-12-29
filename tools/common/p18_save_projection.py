"""【职责】仅投影单一角色的钱包、个人物品/佩戴、0 类个人仓，不扫描账户、聊天或其他玩家内容。
【上下游】机主明确指定本机 SQLite 与角色编号；生成稳定 JSON 行流供分块，游戏表名、列名全是固定白名单。
【不变量】绝不读取或修改共享仓；角色表只投影货币，角色名称、身份、登录、任务和私信都不会入库。
【修改指南】普通业务表新增字段须经来源审核，报告列出所有未包括的列数量，不能把本投影叫整服备份。
"""

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import sqlite3

LIMIT = 32 * 1024**2
MAX_ROWS = 60000


@dataclass(frozen=True)
class Domain:
    owner: str
    keys: tuple
    required: tuple
    allowed: tuple
    personal_bank: bool = False


def words(value):
    return tuple(value.split())


DOMAINS = {
    "game_character": Domain("id", ("id",), ("id", "gold"), words("id gold dia")),
    "p8_bank_account": Domain(
        "owner_id",
        ("owner_id", "category"),
        words("owner_id category gold capacity"),
        words("owner_id category gold capacity"),
        True,
    ),
    "character_inventory": Domain(
        "character_id",
        ("id",),
        words("id character_id item_id stack_count"),
        words(
            "id character_id slot_key tab slot_index item_serial item_serial_hi item_id "
            "item_row_id grade durability stack_count equipped enhance_level created_at "
            "bind_type option_choice expire_time"
        ),
    ),
    "character_equipment": Domain(
        "character_id",
        ("character_id", "slot"),
        words("character_id slot equip_id"),
        words("character_id slot equip_id instance_id"),
    ),
    "p8_bank_item": Domain(
        "owner_id",
        ("id",),
        words("id owner_id category page slot item_id stack_count"),
        words(
            "id owner_id category page slot item_row_id item_id stack_count "
            "enhance_level grade durability option_choice"
        ),
        True,
    ),
}


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def scope(spec):
    where = spec.owner + "=?"
    if spec.personal_bank:
        where += " AND category=0"
    return where


def connect(path, write=False):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("explicit regular existing source database required")
    suffix = "?mode=rw" if write else "?mode=ro"
    db = sqlite3.connect(
        path.resolve().as_uri() + suffix, uri=True, timeout=2, isolation_level=None
    )
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    if not write:
        db.execute("PRAGMA query_only=ON")
    return db


def schema(db):
    columns = {}
    omitted = {}
    for name, spec in DOMAINS.items():
        kind = db.execute(
            "SELECT type FROM sqlite_schema WHERE name=?", (name,)
        ).fetchone()
        if not kind:
            continue
        if kind != ("table",):
            raise ValueError("save domain is not an ordinary table: " + name)
        present = [
            r[1] for r in db.execute("PRAGMA table_xinfo(" + name + ")") if r[6] == 0
        ]
        if not set(spec.required) <= set(present):
            raise ValueError("unsupported save schema: " + name)
        columns[name] = [x for x in spec.allowed if x in present]
        omitted[name] = len(set(present) - set(columns[name]))
    if "game_character" not in columns:
        raise ValueError("no registered wallet")
    return columns, omitted


def valid_cell(value):
    if isinstance(value, str):
        return len(value.encode("utf-8")) <= 8192
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, int)


def validate_row(name, columns, row, owner):
    spec = DOMAINS[name]
    if len(columns) != len(row) or not all(valid_cell(v) for v in row):
        raise ValueError("unsupported or oversized game-state row")
    v = dict(zip(columns, row, strict=True))
    if type(v[spec.owner]) != int or v[spec.owner] != owner:
        raise ValueError("out-of-scope role")
    if spec.personal_bank and (type(v["category"]) is not int or v["category"] != 0):
        raise ValueError("shared bank is never a character save")
    if any(type(v[k]) != int or v[k] < 0 for k in ("gold", "dia") if k in v):
        raise ValueError("invalid wallet or bank balance")
    if "stack_count" in v and (
        type(v["stack_count"]) != int or v["stack_count"] <= 0 or not v["item_id"]
    ):
        raise ValueError("invalid item or stack")
    if "capacity" in v and (type(v["capacity"]) is not int or not 48 <= v["capacity"] <= 288):
        raise ValueError("unexpected personal bank capacity")
    if name == "p8_bank_item" and any(type(v[field]) is not int for field in ("page", "slot")):
        raise ValueError("personal bank page and slot must be integers")


def capture(db, owner):
    if type(owner) != int or not 0 < owner <= 2**31 - 1:
        raise ValueError("one positive character id required")
    columns, omitted = schema(db)
    rows = {}
    count = 0
    for name, cols in columns.items():
        s = DOMAINS[name]
        q = (
            "SELECT "
            + ",".join(cols)
            + " FROM "
            + name
            + " WHERE "
            + scope(s)
            + " ORDER BY "
            + ",".join(s.keys)
            + " LIMIT ?"
        )
        selected = [list(x) for x in db.execute(q, (owner, MAX_ROWS + 1))]
        count += len(selected)
        if count > MAX_ROWS:
            raise ValueError("owner projection exceeds row budget")
        for row in selected:
            validate_row(name, cols, row, owner)
        rows[name] = selected
    if len(rows["game_character"]) != 1:
        raise ValueError("selected role is absent")
    bundle = {"format": "P18SV1", "owner": owner, "columns": columns, "rows": rows}
    validate_unique_keys(bundle)
    validate_links(bundle)
    return bundle, omitted


def mapped(doc, name):
    cols = doc["columns"].get(name, [])
    return [dict(zip(cols, row, strict=True)) for row in doc["rows"].get(name, [])]


def validate_unique_keys(doc):
    for name, columns in doc["columns"].items():
        indices = [columns.index(key) for key in DOMAINS[name].keys]
        seen = set()
        for row in doc["rows"][name]:
            key = tuple(row[index] for index in indices)
            if key in seen:
                raise ValueError("duplicate save keys")
            seen.add(key)


def validate_links(doc):
    ids = {r["id"] for r in mapped(doc, "character_inventory")}
    for r in mapped(doc, "character_equipment"):
        if r.get("instance_id") not in (None, 0) and r["instance_id"] not in ids:
            raise ValueError("equipped instance is not owned by this role")
    bank = mapped(doc, "p8_bank_account")
    limit = bank[0]["capacity"] if bank else 0
    for r in mapped(doc, "p8_bank_item"):
        if (
            not 0 <= r["page"] < 6
            or not 0 <= r["slot"] < 48
            or 48 * r["page"] + r["slot"] >= limit
        ):
            raise ValueError("personal bank item lies outside its owned capacity")


def encode(doc):
    header = {k: doc[k] for k in ("format", "owner", "columns")}
    lines = [canonical(header) + b"\n"]
    for name in DOMAINS:
        for row in doc["rows"].get(name, []):
            lines.append(canonical([name, row]) + b"\n")
    if sum(map(len, lines)) > LIMIT:
        raise ValueError("owner projection exceeds byte budget")
    return lines


def decode(lines):
    if not lines:
        raise ValueError("save has no header")
    if len(lines) - 1 > MAX_ROWS:
        raise ValueError("owner projection exceeds row budget")
    h = json.loads(lines[0])
    cols = h["columns"]
    owner = h["owner"]
    if (
        h.get("format") != "P18SV1"
        or type(owner) != int
        or not 0 < owner <= 2**31 - 1
        or set(cols) - set(DOMAINS)
    ):
        raise ValueError("unexpected save scope")
    for name, fields in cols.items():
        spec = DOMAINS[name]
        if fields != [f for f in spec.allowed if f in fields] or not set(
            spec.required
        ) <= set(fields):
            raise ValueError("unexpected order or set of saved columns")
    rows = {name: [] for name in cols}
    for line in lines[1:]:
        name, row = json.loads(line)
        validate_row(name, cols[name], row, owner)
        rows[name].append(row)
    if len(rows.get("game_character", [])) != 1:
        raise ValueError("save has no unique owner")
    doc = dict(h, rows=rows)
    validate_unique_keys(doc)
    validate_links(doc)
    return doc


def digest(lines):
    h = hashlib.sha256()
    for line in lines:
        h.update(line)
    return h.hexdigest()
