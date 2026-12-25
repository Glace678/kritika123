"""【模块职责】现有回环工坊的独立微生命力可视页面。
【上游入口与下游输出】保留已有身份检查；浏览器本地选择已核报告。
【线程模型与不变量】纯固定路由，只读静态资源，不接受任何上传。
【安全修改指南】不开放读取任意本机文件，不影响原动作、装备或快照。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/zenith/life-replay": ("zenith_life_replay.html", "text/html; charset=utf-8"),
    "/zenith-life-replay.js": ("zenith_life_replay.js", "application/javascript"),
    "/zenith-life-renderer.js": ("zenith_life_renderer.js", "application/javascript"),
    "/zenith-trail-surface.js": ("zenith_trail_surface.js", "application/javascript"),
    "/zenith-life-pose.js": ("zenith_life_pose.js", "application/javascript"),
}


def get(handler):
    asset = ASSETS.get(handler.path)
    if not asset:
        return False
    name, kind = asset
    handler.reply((ROOT / name).read_bytes(), kind)
    return True
