"""【职责】读本机已固定的外部步态对照，不由浏览器指定文件或库，不修改或重新选取游戏资源。"""

import json
from pathlib import Path
import re

BASE = "/zenith/motion-room/"
ROOT = Path(__file__).resolve().parent / "p18_motion_room"
ROUTES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
FRAME = re.compile(r"frame/(walk|combat|unknown)/([0-9]{1,6})")
_NOT_FOUND = object()


def _send_json(handler, status, payload):
    body = json.dumps(payload, allow_nan=False).encode("utf-8")
    if status == 200:
        handler.reply(body, "application/json")
        return
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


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
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key in ROUTES:
        name, mime = ROUTES[key]
        handler.reply((ROOT / name).read_bytes(), mime)
        return True
    room = getattr(handler.server, "p18_motion", None)
    if room is None:
        handler.send_error(404, "no two approved motion sources bound")
        return True
    m = FRAME.fullmatch(key)
    try:
        if key == "meta":
            value = room.metadata()
        elif m and int(m[2]) < len(room.observe.frames):
            value = room.at(int(m[2]), m[1])
        else:
            value = _NOT_FOUND
        if value is not _NOT_FOUND:
            _send_json(handler, 200, value)
            return True
    except (ValueError, KeyError, TypeError):
        _send_json(handler, 422, {"error": "invalid motion payload"})
        return True
    except Exception:
        _send_json(handler, 500, {"error": "motion backend failure"})
        return True
    handler.send_error(404)
    return True
