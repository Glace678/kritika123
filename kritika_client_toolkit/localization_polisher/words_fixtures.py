# 【模块职责】简体中文对照表，键为 XML 明示语言字段原值 UTF-8 的 SHA-256，非原始文本。
# 【上游入口与下游输出】仅由 direct 模块在本机重建直接映射；保持测试道具、活动说明和真实可玩内容分离。
# 【线程模型与不变量】此表不包含原版资源或玩家数据；原测试人员称谓改为组别别名。
# 【安全修改指南（供人类与轻量 AI 阅读）】修订须对照对应 XML 的字段和单位，不能按术语片段盲目替换数字。

from .words_fixture_equipment import WORDS as EQUIPMENT
from .words_fixture_teams import WORDS as QA_TEAMS
from .words_fixture_events import WORDS as EVENTS

# These data-only groups retain the original dictionary's insertion order.
WORDS = {**EQUIPMENT, **QA_TEAMS, **EVENTS}
