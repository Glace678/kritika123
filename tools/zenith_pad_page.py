# 【模块职责】从静态职业目录分出 16 槽练习页。末页不满时显式留空，绝不复制别的招式或退化成普通攻击。
# 【上游入口与下游输出】pad 命令给定已固定摘要的独立导出和席位配置，返回本页映射及可复核来源。
# 【线程模型与不变量】单次载入、按职业编号严格有序、每个职业内部的 32 位键唯一且非零。
# 【安全修改指南（供人类与轻量 AI 阅读）】摘要只防取错文件，不能代替独立静态核对、角色学习和实战授权。

from zenith_pad import bindings
from zenith_physics import integer

SCOPE = "local-active-skill-catalog-v1"
PAGE_SIZE = 16
MAX_SLOTS = 128


def keys(row, expected):
    if not isinstance(row, dict) or row.keys() != {"id", "keys"}:
        raise ValueError("invalid class entry")
    if integer(row["id"], 1, 32) != expected:
        raise ValueError("unordered class catalog")
    values = row["keys"]
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_SLOTS:
        raise ValueError("empty or oversized class")
    choices = tuple(integer(k, 1, 0xffffffff) for k in values)
    if len(choices) != len(set(choices)):
        raise ValueError("repeated class binding")
    return choices


def catalog_entries(data):
    if not isinstance(data, dict) or data.keys() != {"scope", "formal_acceptance", "classes"}:
        raise ValueError("invalid static catalog")
    if data["scope"] != SCOPE or data["formal_acceptance"] is not False:
        raise ValueError("unrecognized catalog provenance")
    rows = data["classes"]
    if not isinstance(rows, list) or len(rows) != 32:
        raise ValueError("incomplete class catalog")
    return tuple(keys(row, n) for n, row in enumerate(rows, 1))


def select_page(profile, catalog, digest):
    if profile.keys() != {"uids", "class_type", "page"}:
        raise ValueError("provide only uids, class_type and page with a static catalog")
    role = integer(profile["class_type"], 1, 32)
    choices = catalog_entries(catalog)[role - 1]
    pages = (len(choices) + PAGE_SIZE - 1) // PAGE_SIZE
    page = integer(profile["page"], 1, pages)
    start = (page - 1) * PAGE_SIZE
    active = choices[start:start + PAGE_SIZE]
    slots = active + (None,) * (PAGE_SIZE - len(active))
    metadata = dict(source=SCOPE, class_type=role, page=page, page_count=pages,
                    active_slots=len(active), class_keys=len(choices), sha256=digest)
    return bindings(slots, allow_tail=True), metadata
