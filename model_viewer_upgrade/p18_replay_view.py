"""【模块职责】在已有本机工坊打开一份经摘要核对的匿名 KD2，按五秒片提供观测。
【上下游】固定文件和 SHA-256，前端只收到当前录像的只读元数据、时间轴和指定块。
【不变量】不接用户数据库和网络原包，不因晃动滑条读取其他文件；多线程共享读取器由一把锁保护。
【修改指南】未知场景不能以虚构障碍、原模型或玩家姓名补全，媒体导出走显式 CLI。
"""

import json
from pathlib import Path
import re
from threading import Lock

BASE = "/zenith/replays/"
ROOT = Path(__file__).resolve().parent / "p18_replay_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "style.css": ("style.css", "text/css"),
    "room.js": ("room.js", "application/javascript"),
    "plot.js": ("plot.js", "application/javascript"),
}


def options(p):
    p.add_argument("--p18-replay", nargs=2, metavar=("FILE", "SHA256"))


def configure(option):
    if not option:
        return None
    from common.p18_replay_reader import Replay
    from common.p18_replay_director import analyse

    selected = Replay(Path(option[0]), option[1])
    try:
        stats = analyse(selected)
    except BaseException:
        selected.close()
        raise
    return selected, stats, Lock()


def data(handler, key):
    item = getattr(handler.server, "p18_replay", None)
    if item is None:
        handler.reply(b"no authorized local KD2 selected", "text/plain", 404)
        return
    r, stats, lock = item
    if key == "meta":
        value = r.metadata()
    elif key == "timeline":
        value = stats
    else:
        idx = int(key.split("/")[1])
        if idx >= len(r.entries):
            handler.send_error(404)
            return
        with lock:
            value = r.block(idx)
    handler.reply(json.dumps(value, separators=(",", ":")).encode(), "application/json")


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key in ("meta", "timeline") or re.fullmatch(r"block/[0-9]{1,6}", key):
        data(handler, key)
    elif key in ASSETS:
        filename, mime = ASSETS[key]
        handler.reply((ROOT / filename).read_bytes(), mime)
    else:
        handler.send_error(404)
    return True
