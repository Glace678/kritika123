"""【模块职责】把 16 个真实 XML 的移动呈现所需字段同步成浏览器/原生共用的普通脚本。
【上游入口与下游输出】读取已登记的档位文件；构建与 smoke 均对照生成字节，防止各端表分叉。
【线程模型与不变量】纯文本生成，无平台探测、驱动或联网；其输入始终是档位目标而非实测。
【安全修改指南】更新 XML 后同步此静态文件；不得把受热设想当作实际温度。
"""

import json

from . import p18_device_policy as policy

HEADER = (
    "// 【模块职责】由 16 份目标 XML 生成；不是实体机性能表。",
    "// 【上游入口与下游输出】同一份数据给 Android、iOS 与回环网页。",
    "// 【线程模型与不变量】静态只读，不修改游戏、操作系统或驱动。",
    "// 【安全修改指南】修改 XML 后由 p18_mobile_table.render() 重生。",
)


def render():
    names = ("caps", "api", "cache_kib", "scale_lo", "scale_hi", "target_bytes", "host_pct")
    lines = [*HEADER, "window.P18TierData = Object.freeze({"]
    for ident in policy.IDS:
        row = policy.load(ident)
        lines.append("  " + ident + ": {")
        for name in names:
            value = json.dumps(row[name], separators=(", ", ": "))
            lines.append("    " + name + ": " + value + ",")
        lines.append("  },")
    lines.append("});")
    return "\n".join(lines) + "\n"
