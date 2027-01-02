"""【职责】从本机全量明文 XML 和无玩家静态库核查任务图、物品引用与前置。
【输入输出】实际只读 Database、静态 SQLite 和生产导出的图 → 可审计的分级逐项清单。
【不变量】不修写原表，不把翻译、路径登记或大小写候选当确切物品，不把未知判作不存在。
【复核】用独立任务 XML 解析与 JVM 逐行比对；明确区分 ItemList 登记、Item 目录和静态库。
"""

import argparse
from pathlib import Path
from common.p18_quest_item_truth import audit


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("database", "static", "graph", "output"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    print(audit(a.database, a.static, a.graph, a.output))
