"""【模块职责】为真实任务道具要求撰写证据分层，不自动改写道具或任务规则。
【上游入口与下游输出】已有真实任务索引 + DBList/ItemList 明文资源 + 已校验的 16 个名字库。
【线程模型与不变量】逐表/逐语种同步计算，完整明细只写用户选的新文件，输入只读。
【安全修改指南】精确注册、大小写候选、仅字典或未证实不能合并成“已实装”。
"""

from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from .p18_quest_codex import fingerprint, open_graph
from .p18_quest_item_words import all_languages


def classify(key, ids, languages):
    if key in ids["exact"]:
        return "exact_registered_xml"
    if key in ids["case_only"]:
        return "case_only_registered_xml"
    if any(key in values for values in languages.values()):
        return "dictionary_only"
    return "not_proven"


def publish(out, report, *, newline=True):
    if out.exists() or out.is_symlink():
        raise ValueError("choose a new private report path")
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp = Path(folder) / "report"
        suffix = "\n" if newline else ""
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + suffix, encoding="utf8")
        os.link(temp, out)


def audit(args):
    if args.database_dir is not None:
        from .p18_quest_item_truth import audit as loose_items

        if args.static_db is None or args.expect_archive_sha256 or args.locale_dir:
            raise ValueError("--database-dir requires --static-db; archive and dictionary arguments do not apply")
        return loose_items(args.database_dir, args.static_db, args.index, args.output)
    if not args.expect_archive_sha256 or args.locale_dir is None or args.static_db is not None:
        raise ValueError("--archive requires --expect-archive-sha256 and --locale-dir, without --static-db")
    from .p18_quest_item_sources import registered

    with closing(open_graph(args.index)) as db:
        source = fingerprint(db)
        rows = dict(db.execute("SELECT item,count(*) FROM item_need GROUP BY item"))
    required = set(rows)
    ids, registered_files = registered(args.archive, args.expect_archive_sha256, required)
    languages, locales = all_languages(args.locale_dir, required)
    evidence = {}
    counts = {}
    totals = {}
    for key in sorted(rows):
        tier = classify(key, ids, languages)
        counts[tier] = counts.get(tier, 0) + 1
        totals[tier] = totals.get(tier, 0) + rows[key]
        evidence[key] = {
            "tier": tier,
            "required_rows": rows[key],
            "named_in": [locale for locale, keys in languages.items() if key in keys],
        }
    summary = {
        "scope": "registered loose XML or separately verified dictionary IDs, not item behavior",
        "quest_xml_fingerprint": source,
        "quest_requirement_rows": sum(rows.values()),
        "distinct_required_ids": len(rows),
        "distinct_ids_by_tier": counts,
        "required_rows_by_tier": totals,
        "listed_item_files": registered_files["registered_entries"],
        "loose_item_files_by_name": registered_files["name_matches"],
        "missing_loose_item_files": len(registered_files["not_in_loose_archive"]),
        "dictionary_locales": len(locales),
        "required_ids_named_in_all_locales": len(set.intersection(*languages.values())),
        "required_ids_named_in_any_locale": len(set.union(*languages.values())),
        "inputs_modified": False,
    }
    publish(
        args.output,
        {
            "summary": summary,
            "registered_sources": registered_files,
            "locales": locales,
            "required_ids": evidence,
        },
    )
    return summary


def register(sub):
    cmd = sub.add_parser("codex-items", help="用原版注册物品明表及16份名字库给任务道具逐 ID 分级，不发物品")
    cmd.add_argument("--index", type=Path, required=True)
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path)
    source.add_argument("--database-dir", type=Path, help="完整松散 Common/Database，核实名册与全部 Item 文件")
    cmd.add_argument("--static-db", type=Path, help="目录模式使用的只读静态 SQLite 库")
    cmd.add_argument("--expect-archive-sha256")
    cmd.add_argument("--locale-dir", type=Path)
    cmd.add_argument("--output", type=Path, required=True)
    cmd.set_defaults(run=audit)
