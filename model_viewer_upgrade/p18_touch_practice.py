"""【模块职责】向仅回环工坊提供内置触控练习室。
【上游入口与下游输出】Handler 先验证 Host/Origin，此处只发送固定名字的自有网页。
【线程模型与不变量】无会话、无外部通信、无任意路径、没有游戏输入注入。
【安全修改指南】扩展脚本须在移动原生宿主和这里的固定列表中分别登记。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "cross_platform_runtimes" / "mobile" / "touch_practice"
PREFIX = "/zenith/touch-practice/"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "index.html": ("index.html", "text/html; charset=utf-8"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
    **{name + ".js": (name + ".js", "application/javascript; charset=utf-8")
       for name in ("layout", "gestures", "paint", "practice", "tier-data", "host")},
}


def get(handler):
    if not handler.path.startswith(PREFIX):
        return False
    match = ASSETS.get(handler.path[len(PREFIX):])
    if match is None:
        handler.send_error(404)
        return True
    filename, mime = match
    handler.reply((ROOT / filename).read_bytes(), mime)
    return True
