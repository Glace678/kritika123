# 【模块职责】为两个显示工坊命令注册轻量参数；只有执行计算才载入对应渲染/统计依赖。
# 【上下游】统一 CLI 传入解析器，正常命令仍使用原来的 SDR 渲染和离线亮度计。
# 【不变量】正常参数、选择、返回值及错误阈值不变；列出帮助不依赖 GPU、图像或科学计算包。
# 【验证】无可选包时检查两个真实 --help；原生展示道具不应加载色彩渲染器。
from pathlib import Path

VISION = ("standard", "protan", "deutan", "tritan")


def render_frame(args):
    from .p18_accessible_render import run

    return run(args)


def audit_samples(args):
    from .p18_flash_meter import run

    return run(args)


def frame_options(commands):
    p = commands.add_parser(
        "accessible-frame",
        help="对一幅已批准的 SDR 图应用色觉与温和变化限制；不播放闪烁",
    )
    for key in ("runner", "vertex", "fragment", "icd", "output"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--source", required=True, nargs=2, metavar=("PNG", "SHA256"))
    p.add_argument("--roles", nargs=2, metavar=("LABEL_PNG", "SHA256"))
    p.add_argument("--history", nargs=2, metavar=("F32", "SHA256"))
    p.add_argument("--next-history", type=Path)
    p.add_argument("--vision", choices=VISION, default=VISION[0])
    p.add_argument("--strength", type=float, default=100)
    p.add_argument("--dt", type=float, default=1 / 60)
    p.add_argument("--reduce-flashes", action="store_true")
    p.set_defaults(run=render_frame)


def audit_options(commands):
    p = commands.add_parser(
        "display-audit", help="不显示内容，只测已选定的线性 SDR 亮度采样流"
    )
    p.add_argument("--linear-rgb-u8", required=True, nargs=2, metavar=("RAW", "SHA256"))
    p.add_argument("--fps", required=True, type=float)
    p.set_defaults(run=audit_samples)
