"""【模块职责】从逐包校验的 16 份原生物品名 SQLite 查 ID 是否出现在命名字典。
【上游入口与下游输出】只打开指定语言 ZIP 的一份小型命名字典，返回所查 ID 交集与桶数。
【线程模型与不变量】每次一个内存数据库，只查询数字命名的 ID 桶，不保留或打印翻译正文。
【安全修改指南】字典能显示一个 ID 不代表它具有真实数值、能生成或应该被奖励。
"""

from contextlib import closing
import hashlib
import re
import sqlite3
import zipfile

from . import p18_language


def validated(pack, expected):
    with zipfile.ZipFile(pack) as archive:
        names = [entry for entry in archive.infolist() if entry.filename == expected["name"]]
        if len(names) != 1:
            raise ValueError("expected one original item dictionary in " + pack.name)
        meta = names[0]
        if meta.file_size != expected["bytes"] or not 0 < meta.file_size < 16 * 1024**2:
            raise ValueError("unexpected original item-name database size")
        raw = archive.read(meta)
    if hashlib.sha256(raw).hexdigest() != expected["sha256"]:
        raise ValueError("native item-name database differs from the pinned locale catalog")
    return raw


def matches(raw, needed):
    found = set()
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(raw)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        names.remove("tblCategory")
        for name in sorted(names):
            if not re.fullmatch("[0-9]+", name):
                raise ValueError("unexpected dictionary ID bucket")
            query = 'SELECT DISTINCT id FROM "' + name + '"'
            found.update(key for (key,) in db.execute(query) if key in needed)
    return found, len(names)


def all_languages(folder, needed):
    result = {}
    counts = {}
    for locale, fields in sorted(p18_language.manifest().items()):
        archive = folder / ("kritika_l10n_" + locale + ".zip")
        keys, buckets = matches(validated(archive, fields["items"]), needed)
        result[locale] = keys
        counts[locale] = {"id_buckets": buckets, "required_ids_named": len(keys)}
    return result, counts
