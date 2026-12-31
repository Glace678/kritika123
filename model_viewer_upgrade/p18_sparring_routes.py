"""【模块职责】为回环工坊提供固定教学房网页和简洁的同源输入接口。
【上下游】Handler 先核 Host/Origin，本模块只允许定型的开课、移动、闪避、格挡、打断。
【线程模型与不变量】JVM 独有房间状态；HTTP 不推进时钟、不能提交文件、坐标或校验值。
【修改指南】维持同源 JSON、固定动作和小消息界限；请求不能变成系统命令。
"""

import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "p18_sparring"
BASE = "/zenith/sparring/"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
    "arena.js": ("arena.js", "application/javascript"),
    "paint.js": ("paint.js", "application/javascript"),
    "perf_hud.js": ("perf_hud.js", "application/javascript"),
    "perf_meter.js": ("perf_meter.js", "application/javascript"),
    "held_delivery.js": ("held_delivery.js", "application/javascript"),
    "held_input.js": ("held_input.js", "application/javascript"),
}
LEVELS = {10, 40, 70}
MODES = {"stock-observe", "authored-practice"}
GROUPS = {"solo", "squad"}


def answer(handler, value, status=200):
    handler.reply(json.dumps(value, ensure_ascii=False, allow_nan=False).encode(), "application/json", status)


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    probe = re.fullmatch(r"perf-probe/([1-9][0-9]{0,8})", key)
    if probe:
        received = time.monotonic_ns() / 1e6
        answer(handler, {"sequence": int(probe[1]), "received_ms": received,
                         "sending_ms": time.monotonic_ns() / 1e6})
        return True
    if key == "owner-perf":
        owner_performance(handler)
        return True
    if key == "state":
        state(handler)
        return True
    if key not in ASSETS:
        handler.send_error(404)
        return True
    name, mime = ASSETS[key]
    handler.reply((ROOT / name).read_bytes(), mime)
    return True


def owner_performance(handler):
    host = getattr(handler.server, "p18_sparring", None)
    if host is None:
        return answer(handler, {"source": "unavailable"})
    try:
        answer(handler, host.call("perf"))
    except (ValueError, RuntimeError, OSError):
        answer(handler, {"source": "unavailable"}, 503)


def state(handler):
    host = getattr(handler.server, "p18_sparring", None)
    if host is None:
        return answer(handler, {"enabled": False, "armed": False})
    try:
        answer(handler, host.call("view"))
    except (ValueError, RuntimeError, OSError):
        answer(handler, {"error": "local practice host unavailable"}, 503)


def command(obj):
    if not isinstance(obj, dict):
        raise ValueError("expected a practice event")
    op = obj.get("op")
    if op == "lesson":
        level, mode, group = obj.get("level"), obj.get("mode"), obj.get("group")
        if type(level) is not int or level not in LEVELS or mode not in MODES or group not in GROUPS:
            raise ValueError("unknown practice lesson")
        return f"lesson {level} {mode} {group}"
    if op == "walk":
        x, z = obj.get("x"), obj.get("z")
        if not all(type(v) is int and -1 <= v <= 1 for v in (x, z)):
            raise ValueError("unknown practice direction")
        return f"walk {4 * x} {4 * z}"
    if op in ("wall", "guard") and type(obj.get("on")) is bool:
        return op + " " + ("on" if obj["on"] else "off")
    if op == "dodge" and obj.get("side") in ("left", "right"):
        return "dodge " + obj["side"]
    if op == "counter" and type(obj.get("serial")) is int and 1 <= obj["serial"] <= 12:
        return "counter " + str(obj["serial"])
    raise ValueError("unknown practice control")


def post(handler):
    if handler.path != BASE + "control":
        return False
    origin = "http://127.0.0.1:" + str(handler.server.server_port)
    if handler.headers.get("Origin") != origin:
        answer(handler, {"error": "same workshop origin required"}, 403)
        return True
    if handler.headers.get_content_type() != "application/json":
        answer(handler, {"error": "JSON practice event required"}, 415)
        return True
    host = getattr(handler.server, "p18_sparring", None)
    if host is None:
        answer(handler, {"error": "local practice not enabled"}, 409)
        return True
    try:
        n = int(handler.headers.get("Content-Length", "0"))
        if not 2 <= n <= 512:
            raise ValueError("small event required")
        line = command(json.loads(handler.rfile.read(n)))
        accepted = host.call(line)
        answer(handler, {"accepted": accepted})
    except (ValueError, TypeError, KeyError):
        answer(handler, {"error": "invalid or currently unavailable practice control"}, 422)
    except (RuntimeError, OSError):
        answer(handler, {"error": "local practice host unavailable"}, 503)
    return True
