"""【模块职责】向回环练习室返回时间轴和可选的足底姿势样本。
【数据约定】原始 TRC 只由机主本地参数绑定；不接收目录、账户、DLL、录像或快照上传。"""

import json, os, re
from pathlib import Path
import p18_sparring_host as host

BASE = "/zenith/time-room/"
ROOT = Path(__file__).resolve().parent / "p18_time_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
RIG = re.compile(r"rig/(flat|ramp|steps)/(0|[1-9][0-9]{0,4})")
NAME = re.compile(r"[\w-]{1,32}", re.UNICODE)


def options(p):
    p.add_argument(
        "--p18-timebox",
        nargs=5,
        metavar=("JAVA", "JAR", "JAR_SHA", "LIB_DIR", "GHOST_DIR"),
    )
    p.add_argument("--p18-foot", nargs=4, metavar=("LIB", "LIB_SHA", "TRC", "TRC_SHA"))


def attach(app, args, foot):
    if foot:
        from tools.common.p18_foot_lab import FootLab

        app.p18_foot = FootLab(*foot)
    if args:
        java, jar, sha, libs, folder = args
        j = Path(java).resolve()
        g = Path(folder).resolve()
        if (
            j.name not in ("java", "java.exe")
            or not os.access(j, os.X_OK)
            or not g.is_dir()
        ):
            raise ValueError("select a local Java and dedicated ghost directory")
        jars = [
            host.checked(Path(libs) / n, h, 32 * host.LIMIT)
            for n, h in host.LIBRARIES.items()
        ]
        cp = os.pathsep.join(map(str, [host.checked(jar, sha, 64 * host.LIMIT), *jars]))
        app.p18_timebox = host.Host(
            [str(j), "-cp", cp, "org.jfzr.feature.dojo.PracticeTimeConsole", str(g)],
            "utf-8",
        )


def answer(h, data, status=200):
    h.reply(
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode(),
        "application/json",
        status,
    )


def get(h):
    if not h.path.startswith(BASE):
        return False
    key = h.path[len(BASE) :]
    clock = getattr(h.server, "p18_timebox", None)
    rig = getattr(h.server, "p18_foot", None)
    if key in ASSETS:
        n, m = ASSETS[key]
        h.reply((ROOT / n).read_bytes(), m)
        return True
    try:
        if key == "state" and clock:
            answer(h, clock.call("view"))
            return True
        if key == "rig-meta" and rig:
            answer(h, rig.metadata())
            return True
        match = RIG.fullmatch(key) if rig else None
        if match:
            answer(h, rig.sample(int(match[2]), match[1]))
            return True
        h.send_error(404, "unbound feature or unknown route")
    except (OSError, RuntimeError, ValueError):
        answer(h, {"error": "requested practice sample unavailable"}, 422)
    return True


def line(obj):
    if not isinstance(obj, dict):
        raise ValueError("a practice event is required")
    op = obj.get("op")
    if op == "move":
        a, b = obj.get("x"), obj.get("z")
        if any(type(n) is not int or not -1 <= n <= 1 for n in (a, b)):
            raise ValueError("invalid direction")
        return f"move {a} {b}"
    if op == "action" and obj.get("kind") in ("guard", "practice", "dodge"):
        return "action " + obj["kind"]
    if op == "command" and isinstance(obj.get("text"), str):
        w = obj["text"].strip().split()
        if w == ["/dojo"]:
            return "dojo"
        if len(w) == 2 and w[0] == "/rewind" and w[1] in {str(i) for i in range(1, 11)}:
            return "rewind " + w[1]
        if (
            len(w) == 3
            and w[0] == "/ghost"
            and w[1] in ("save", "play")
            and NAME.fullmatch(w[2])
        ):
            return "ghost " + w[1] + " " + w[2]
    raise ValueError("unknown local practice action")


def post(h):
    if h.path != BASE + "control":
        return False
    origin = "http://127.0.0.1:" + str(h.server.server_port)
    if (
        h.headers.get_all("Origin", []) != [origin]
        or h.headers.get_content_type() != "application/json"
    ):
        answer(h, {"error": "same-origin JSON required"}, 403)
        return True
    svc = getattr(h.server, "p18_timebox", None)
    if not svc:
        answer(h, {"error": "offline timebox not enabled"}, 409)
        return True
    try:
        size = int(h.headers.get("Content-Length", 0))
        if not 2 <= size <= 384:
            raise ValueError("short local command required")
        answer(h, {"result": svc.call(line(json.loads(h.rfile.read(size))))})
    except (ValueError, OSError, RuntimeError) as exc:
        answer(h, {"error": str(exc)}, 422)
    return True
