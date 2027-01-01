# 【模块职责】PR #82 兼容重导出薄层：所有实现均已合流至规范主文件 l158_stage_prefetch_scheduler.py，零重复业务逻辑。
# 【上游入口与下游输出】供既有测试或外部调用方按旧模块路径平滑导入，全部符号指向规范主文件单一实现。
# 【线程模型与不变量】无状态纯符号重导出；内存硬锁与分段读盘不变量由规范主文件统一保障。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止在此文件新增业务逻辑；所有变更须在 l158_stage_prefetch_scheduler.py 中完成。

from .l158_stage_prefetch_scheduler import (
    BakePermit,
    DEFAULT_HARD_CAP_BYTES,
    DEFAULT_WINDOW_BYTES,
    MIP_BYTES_PER_PIXEL,
    MemoryResidencyHardLock,
    MipBakeBudgetGuard,
    SegmentedPackReader,
    TIER_COLD,
    TIER_HOT,
    TIER_WARM,
    VALID_TIERS,
)

__all__ = [
    "BakePermit",
    "DEFAULT_HARD_CAP_BYTES",
    "DEFAULT_WINDOW_BYTES",
    "MIP_BYTES_PER_PIXEL",
    "MemoryResidencyHardLock",
    "MipBakeBudgetGuard",
    "SegmentedPackReader",
    "TIER_COLD",
    "TIER_HOT",
    "TIER_WARM",
    "VALID_TIERS",
]
