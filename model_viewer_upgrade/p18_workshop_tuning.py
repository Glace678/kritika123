"""【模块职责】让自有回环工坊真的执行受审预算里的动作缓存上限。
【上游入口与下游输出】校验独立计划摘要、档位文件指纹；输出实际 MotionCache 的字节计数。
【线程模型与不变量】一条工坊服务线程，只限制保留数组；不影响原版、不报告 GPU 或系统耗电。
【安全修改指南】旧参数可以再收紧限制，绝不能把计划扩大或把缓存等同整进程 RSS。
"""

import json
from pathlib import Path

from common.p18_device_policy import workshop_budget


def options(parser):
    parser.add_argument("--p18-plan", type=Path, help="仅用于此工坊的已导出 Phase 18 预算文件")
    parser.add_argument("--p18-plan-sha256", help="来自独立导出结果的计划 SHA-256")


def configure(args):
    if args.p18_plan is None and not args.p18_plan_sha256:
        return None
    if args.p18_plan is None or not args.p18_plan_sha256:
        raise ValueError("both --p18-plan and --p18-plan-sha256 are required")
    plan = workshop_budget(args.p18_plan, args.p18_plan_sha256)
    own = plan["owned_motion_cache_kib"]
    args.motion_cache_kib = own if args.motion_cache_kib is None else min(own, args.motion_cache_kib)
    return plan


def get(handler):
    if handler.path != "/zenith/runtime-budget":
        return False
    app = handler.server
    plan = getattr(app, "p18_budget", None)
    cache = getattr(app, "zenith_motion_cache", None)
    payload = {
        "scope": "local workshop retained motion arrays only",
        "tier": plan["id"] if plan else None,
        "plan_loaded": bool(plan),
        "cache_limit_bytes": cache.limit if cache is not None else None,
        "cache_retained_bytes": cache.bytes if cache is not None else None,
        "game_runtime_or_device_measurement": False,
    }
    handler.reply(json.dumps(payload).encode("utf8"), "application/json")
    return True
