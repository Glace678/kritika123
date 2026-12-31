"""【职责】无动画的本机无障碍预览。所有静态图来自已绑定的自有着色器，浏览器不选文件或程序。"""

from collections import OrderedDict
import io
from pathlib import Path
import re, tempfile
from threading import Lock
from urllib.parse import urlsplit

BASE = "/zenith/accessibility/"
ROOT = Path(__file__).resolve().parent / "p18_accessible_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "prefs.js": ("prefs.js", "application/javascript; charset=utf-8"),
    "room.js": ("room.js", "application/javascript; charset=utf-8"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
}
FRAME = re.compile(
    r"sample/(standard|protan|deutan|tritan)/(0|[1-9][0-9]?|100)/(soft|ordinary)\.png"
)


def options(p):
    p.add_argument(
        "--p18-display",
        nargs=8,
        metavar=("RUN", "SHA1", "VERT", "SHA2", "FRAG", "SHA3", "ICD", "SHA4"),
    )


class Lab:
    def __init__(self, values):
        from tools.common.p18_accessible_render import checked
        from tools.common.p18_accessible_diagram import source

        names = ("runner", "vertex", "fragment", "icd")
        self.files = {
            k: checked(values[2 * i], values[2 * i + 1], 8 * 1024**2)
            for i, k in enumerate(names)
        }
        self.scene, self.tag, _ = source()
        self.cache = OrderedDict()
        self.lock = Lock()

    def picture(self, mode, level, shield):
        from PIL import Image
        from tools.common.p18_accessible_colour import VISION, corrected
        from tools.common.p18_accessible_render import pass_frame, pixels

        key = (mode, level, shield)
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            previous = self.scene.copy()
            if shield:
                before = corrected(
                    self.scene[..., :3], self.tag, VISION.index(mode), level / 100
                )
                previous[..., :3] = 0.8 * before + 0.02
            with tempfile.TemporaryDirectory(prefix="p18-static-display-") as tmp:
                im, _ = pass_frame(
                    self.files,
                    self.scene,
                    self.tag,
                    previous,
                    VISION.index(mode),
                    level / 100,
                    shield,
                    1 / 60,
                    0.36,
                    Path(tmp),
                    "single",
                )
            b = io.BytesIO()
            Image.fromarray(pixels(im)).save(b, format="PNG")
            data = b.getvalue()
            self.cache[key] = data
            if len(self.cache) > 12:
                self.cache.popitem(last=False)
            return data


def get(h):
    parsed = urlsplit(h.path)
    path = parsed.path
    if path == BASE.rstrip("/"):
        location = BASE + (f"?{parsed.query}" if parsed.query else "")
        h.send_response(301)
        h.send_header("Location", location)
        h.send_header("Content-Length", "0")
        h.end_headers()
        return True
    if not path.startswith(BASE):
        return False
    key = path[len(BASE) :]
    if key in ASSETS:
        n, m = ASSETS[key]
        h.reply((ROOT / n).read_bytes(), m)
        return True
    match = FRAME.fullmatch(key)
    lab = getattr(h.server, "p18_display", None)
    if not match or lab is None:
        h.send_error(404, "no trusted static display study")
        return True
    h.reply(lab.picture(match[1], int(match[2]), match[3] == "soft"), "image/png")
    return True
