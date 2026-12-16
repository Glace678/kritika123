# 【模块职责】按门表扇区与实际读取的资源域分别钉住需求和供给，禁止只按数量对账。
# 【上游入口与下游输出】静态盘点与计时回放都输出同一格式的逐关需求摘要、缓存域摘要。
# 【线程模型与不变量】仅在后台任务之前或之后读取不可变采样；不改变门口判定、预测输入或计时区间。
# 【安全修改指南（供人类与轻量 AI 阅读）】测试同键数下替换图、替换演员、交换未绑定原因与换包等反例。

from hashlib import sha256
import json


def digest(rows):
    total = sha256()
    for item in rows:
        block = json.dumps(item, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        total.update(block.encode("ascii"))
        total.update(b"\n")
    return total.hexdigest()


def sector_rows(book, stage):
    for sector in sorted(book.routes[stage]):
        need = book.requirements[stage, sector]
        yield sector, need.terrain, sorted(need.keys), need.unbound, sorted(need.causes)


def bindings(book):
    return {name: digest(sector_rows(book, name)) for name in sorted(book.requested)}


def resources(catalog):
    rows = [[key, row.size, row.digest] for key, row in sorted(catalog.items())]
    block = json.dumps(rows, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return sha256(block.encode("ascii")).hexdigest()
