"""【模块职责】只在既有工坊新增独立道场回放静态页，不接触竞技会话。
【上游入口与下游输出】沿用 p9_workshop 回环守卫，在浏览器内显式选择报告。
【线程模型与不变量】仅写响应；不接收文件路径、上传数据或改动原画布。
【安全修改指南】静态白名单不扩展到任意路径，也不得引入主界面或快照副作用。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/zenith/dojo-debug": ("zenith_dojo.html", "text/html; charset=utf-8"),
    "/zenith-dojo.js": ("zenith_dojo.js", "application/javascript"),
    "/zenith-dojo-wire.js": ("zenith_dojo_wire.js", "application/javascript"),
}


def get(handler):
    asset = ASSETS.get(handler.path)
    if asset is None:
        return False
    name, mime = asset
    handler.reply((ROOT / name).read_bytes(), mime)
    return True
