"""【职责】本机房码卡只把明确的六位邀请码变成可复制的原命令，不自动登录或尝试启动程序。"""

from pathlib import Path

BASE = "/zenith/room-link/"
ROOT = Path(__file__).resolve().parent / "p18_room_link"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    asset = ASSETS.get(handler.path[len(BASE) :])
    if asset is None:
        handler.send_error(404)
        return True
    name, kind = asset
    handler.reply((ROOT / name).read_bytes(), kind)
    return True
