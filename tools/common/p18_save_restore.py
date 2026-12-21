"""【职责】局部恢复由保管库验证的单角色物品与余额；预览默认不写，实写要求当前投影摘要。
【上下游】比较已选角色的业务行，不重写库文件。发生并发变更、外键冲突或遗漏字段风险即回滚。
【不变量】BEGIN IMMEDIATE；动玩家库前先在独立保管库保存当前角色的反向时间点。绝不动账户/共享仓。
【修改指南】不能为通过一个还原样例禁用外键、触发器或身份校验；未知副作用直接拒绝实写。
"""

from .p18_save_projection import DOMAINS, capture, decode, digest, encode, scope
from .p18_save_chunks import pack, transaction, unpack


def keyed(doc, name):
    fields = doc["columns"][name]
    spec = DOMAINS[name]
    indices = [fields.index(k) for k in spec.keys]
    return {tuple(row[i] for i in indices): row for row in doc["rows"][name]}


def changes(before, after):
    if before["owner"] != after["owner"] or before["columns"] != after["columns"]:
        raise ValueError(
            "storage domains or selected owner differ from snapshot; no write"
        )
    plan = {}
    for name in DOMAINS:
        if name not in before["columns"]:
            continue
        old, new = keyed(before, name), keyed(after, name)
        plan[name] = {
            "delete": [old[k] for k in old.keys() - new.keys()],
            "insert": [new[k] for k in new.keys() - old.keys()],
            "update": [
                (old[k], new[k]) for k in old.keys() & new.keys() if old[k] != new[k]
            ],
        }
    return plan


def key_where(spec):
    return scope(spec) + " AND " + " AND ".join(k + "=?" for k in spec.keys)


def key_values(spec, fields, row):
    return [row[fields.index(k)] for k in spec.keys]


def side_effects(db, name, part, omitted):
    if not any(part.values()):
        return
    if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=? LIMIT 1",
        (name,),
    ).fetchone():
        raise ValueError("target has a trigger with unreviewed side effects: " + name)
    if (part["delete"] or part["insert"]) and omitted:
        raise ValueError("cannot recreate rows with untracked fields: " + name)
    if not part["delete"]:
        return
    # Metadata only, not contents: reject potential cascaded changes in any unrelated table.
    q = """SELECT 1 FROM sqlite_schema s JOIN pragma_foreign_key_list(s.name) fk
         WHERE s.type='table' AND lower(fk."table")=lower(?)
         AND fk.on_delete NOT IN ('RESTRICT','NO ACTION') LIMIT 1"""
    if db.execute(q, (name,)).fetchone():
        raise ValueError("potential cascading delete: " + name)


def update_rows(db, name, fields, rows, owner):
    spec = DOMAINS[name]
    for old, new in rows:
        delta = [(k, b) for k, a, b in zip(fields, old, new, strict=True) if a != b]
        if any(k in spec.keys or k == spec.owner for k, _ in delta):
            raise ValueError("cannot reassign a save row's identity")
        sql = (
            "UPDATE "
            + name
            + " SET "
            + ",".join(k + "=?" for k, _ in delta)
            + " WHERE "
            + key_where(spec)
        )
        params = [v for _, v in delta] + [owner, *key_values(spec, fields, old)]
        if db.execute(sql, params).rowcount != 1:
            raise ValueError("role row changed during restore")


def apply_plan(db, target, plan, omitted):
    cols = target["columns"]
    owner = target["owner"]
    for name, part in plan.items():
        side_effects(db, name, part, omitted[name])
    for name in reversed(list(plan)):
        spec = DOMAINS[name]
        for row in plan[name]["delete"]:
            params = [owner, *key_values(spec, cols[name], row)]
            if (
                db.execute(
                    "DELETE FROM " + name + " WHERE " + key_where(spec), params
                ).rowcount
                != 1
            ):
                raise ValueError("role deletion no longer matches")
    for name, part in plan.items():
        fields = cols[name]
        marks = ",".join("?" for _ in fields)
        if part["insert"]:
            db.executemany(
                "INSERT INTO "
                + name
                + "("
                + ",".join(fields)
                + ") VALUES("
                + marks
                + ")",
                part["insert"],
            )
        update_rows(db, name, fields, part["update"], owner)


def restore(game, vault, owner, snapshot, expected=None, apply=False):
    raw, want = unpack(vault, owner, snapshot)
    target = decode(raw.splitlines(keepends=True))
    with transaction(game, apply):
        current, omitted = capture(game, owner)
        old = encode(current)
        have = digest(old)
        plan = changes(current, target)
        report = {name: {k: len(v) for k, v in p.items()} for name, p in plan.items()}
        if not apply:
            return dict(
                write=False, current_sha256=have, snapshot_sha256=want, changes=report
            )
        if expected != have:
            raise ValueError("current selected-role SHA-256 changed; no gameplay write")
        safety = pack(vault, owner, old)
        apply_plan(game, target, plan, omitted)
        after, _ = capture(game, owner)
        if digest(encode(after)) != want:
            raise ValueError("restored projection differs; rollback")
    return dict(
        write=True,
        snapshot_sha256=want,
        previous_sha256=have,
        safety_snapshot=safety["snapshot"],
        changes=report,
    )
