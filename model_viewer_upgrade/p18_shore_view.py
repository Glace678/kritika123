"""滨水展厅只处理自有动作；主服务器已有回环 Host/Origin 校验，写操作另要求同源 JSON。"""

import json
from pathlib import Path

BASE = "/zenith/shore/"
ROOT = Path(__file__).resolve().parent / "p18_shore"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}


def options(p):
    p.add_argument("--p18-shore", nargs=2, metavar=("LIB", "SHA256"))


def attach(app, cfg):
    if cfg:
        from tools.common.p18_shore_room import Room

        app.p18_shore = Room(*cfg)


def send(h, value, status=200):
    h.reply(json.dumps(value, allow_nan=False).encode(), "application/json", status)


def get(h):
    if not h.path.startswith(BASE):
        return False
    key = h.path[len(BASE) :]
    if key in ASSETS:
        name, mime = ASSETS[key]
        h.reply((ROOT / name).read_bytes(), mime)
    elif key == "frame" and getattr(h.server, "p18_shore", None):
        try:
            send(h, h.server.p18_shore.view(True))
        except (ValueError, OSError) as exc:
            send(h, {"error": str(exc)}, 422)
    else:
        h.send_error(404, "independent shore world not bound")
    return True


def post(h):
    if h.path != BASE + "move":
        return False
    if (
        h.headers.get("Origin") != "http://" + h.headers["Host"]
        or h.headers.get_content_type() != "application/json"
    ):
        send(h, {"error": "same-origin JSON required"}, 403)
        return True
    room = getattr(h.server, "p18_shore", None)
    if not room:
        send(h, {"error": "independent world not configured"}, 409)
        return True
    try:
        n = int(h.headers.get("Content-Length", 0))
        if not 2 <= n <= 80:
            raise ValueError("short local action required")
        data = json.loads(h.rfile.read(n))
        if (
            not isinstance(data, dict)
            or set(data) != {"action", "frames"}
            or not isinstance(data["action"], str)
        ):
            raise ValueError("select an action and number of frames")
        send(h, room.act(data["action"], data["frames"], True))
    except (ValueError, OSError) as exc:
        send(h, {"error": str(exc)}, 422)
    return True
