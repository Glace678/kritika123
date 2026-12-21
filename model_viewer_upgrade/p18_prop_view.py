"""本机独立道具剖面：只允许固定自有展板、有限预设角度与深度，不接受用户文件或游戏数据。"""

import json
from pathlib import Path
import re

BASE = "/zenith/prop-section/"
ROOT = Path(__file__).resolve().parent / "p18_prop_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
PAIR = re.compile(r"view/(-?(?:[0-9]|[12][0-9]|3[0-5]))/([123])")


def options(p):
    p.add_argument("--p18-prop", nargs=2, metavar=("LIB", "SHA256"))


def attach(server, inputs):
    if inputs:
        from tools.common.p18_prop_section import bind

        server.p18_prop = bind(*inputs)


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key in ASSETS:
        name, mime = ASSETS[key]
        handler.reply((ROOT / name).read_bytes(), mime)
        return True
    match = PAIR.fullmatch(key)
    lib = getattr(handler.server, "p18_prop", None)
    if not match or lib is None:
        handler.send_error(404, "no bound authored prop or unknown setting")
        return True
    from tools.common.p18_prop_section import exhibition

    try:
        data = json.dumps(
            exhibition(lib, int(match[1]), int(match[2])),
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        handler.reply(data, "application/json")
    except ValueError:
        handler.send_error(422, "no pair of closed props for this section")
    return True
