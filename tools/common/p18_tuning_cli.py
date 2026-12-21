"""【模块职责】把 16 档选择器接到两个既有硬件 CLI，保留旧参数和旧输出字段。
【上游入口与下游输出】本机只读探测或用户显式提供能力文件，输出来源与可选新预算文件。
【线程模型与不变量】不会改驱动、全局电源选项或启动原版客户端。
【安全修改指南】没有图形接口证据时后端留空，不用选择档位冒充某款硬件实测。
"""

from pathlib import Path

from . import p18_device_facts as device
from . import p18_device_policy as policy


def options(parser):
    parser.add_argument("--phase18-facts", type=Path, help="可选的独立能力 JSON；不是本机实测")
    parser.add_argument("--phase18-tier", choices=policy.IDS, help="只指定目标，不声称识别出该硬件")
    parser.add_argument("--emit-phase18-plan", type=Path, help="产出新的只读工坊预算 JSON；不安装或应用")


def append(result, host, options):
    input_file = options.phase18_facts
    if input_file is None:
        facts = device.from_host(host)
        origin = "local hardware probe; graphics APIs not probed"
    else:
        facts = device.from_file(input_file)
        origin = "explicit caller-supplied capability description, not a benchmark"
    plan = policy.resolve(facts, manual=options.phase18_tier, origin=origin)
    result["phase18"] = plan
    if options.emit_phase18_plan:
        result["phase18_plan_sha256"] = policy.emit(options.emit_phase18_plan, plan)
    return result
