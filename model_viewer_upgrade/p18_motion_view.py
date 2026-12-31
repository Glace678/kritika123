"""【职责】读本机已固定的外部步态对照，不由浏览器指定文件或库，不修改或重新选取游戏资源。"""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

BASE = "/zenith/motion-room/"
ROOT = Path(__file__).resolve().parent / "p18_motion_room"
ROUTES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
FRAME = re.compile(r"frame/(walk|combat|unknown)/([0-9]{1,6})")


def options(parser):
    parser.add_argument(
        "--p18-motion",
        nargs=6,
        metavar=("LIB", "LIB_SHA", "TRAIN_TRC", "TRAIN_SHA", "OBS_TRC", "OBS_SHA"),
    )


def attach(server, config):
    if config:
        from tools.common.p18_motion_room import Room

        server.p18_motion = Room(config)


def get(handler):
    parts = urlsplit(handler.path)
    if parts.scheme or parts.netloc:
        return False
    path = parts.path
    if path == BASE.rstrip("/"):
        location = f"{BASE}?{parts.query}" if parts.query else BASE
        handler.reply(
            b"",
            "text/plain; charset=utf-8",
            status=301,
            extra_headers=(("Location", location),),
        )
        return True
    if not path.startswith(BASE):
        return False
    key = path[len(BASE) :]
    if key in ROUTES:
        name, mime = ROUTES[key]
        handler.reply((ROOT / name).read_bytes(), mime)
        return True
    room = getattr(handler.server, "p18_motion", None)
    if room is None:
        handler.send_error(404, "no two approved motion sources bound")
        return True
    m = FRAME.fullmatch(key)
    if key == "meta":
        value = room.metadata()
    elif m and int(m[2]) < len(room.observe.frames):
        value = room.at(int(m[2]), m[1])
    else:
        handler.send_error(404)
        return True
    handler.reply(json.dumps(value, allow_nan=False).encode(), "application/json")
    return True
