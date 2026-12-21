"""【模块职责】工坊试听房。每条可选场景实际经过机主核准的独立音频库，提供同一 PCM 的频谱。
【上下游】启动参数固定库和摘要；浏览器只选有限的实验场景，不接受文件、音频上传或外部地址。
【不变量】后端一次一个音频实例；机主播放时默认无马达，网页仅发出自愿选择的标准手柄反馈。
【修改指南】软件能量不等于硬件马达实测；原素材、耳机和真实地图没有到场就标明。
"""

from collections import OrderedDict
import hashlib
import json
from pathlib import Path
from threading import Lock

BASE = "/zenith/acoustics/"
ROOT = Path(__file__).resolve().parent / "p18_acoustic_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}


def options(parser):
    parser.add_argument("--p18-acoustics", nargs=2, metavar=("TRUSTED_AUDIO_LIBRARY", "SHA256"))


class Lab:
    def __init__(self, vals):
        from tools.common.p18_acoustic_lab import Native, teaching

        self.native = Native(Path(vals[0]), vals[1])
        self.input = teaching()
        self.cache = OrderedDict()
        self.lock = Lock()

    def choose(self, case):
        from tools.common.p18_acoustic_lab import wav_bytes

        with self.lock:
            found = self.cache.get(case)
            if found is not None:
                self.cache.move_to_end(case)
                return found
            stereo, stats = self.native.render(self.input, case, 1.0)
            b = wav_bytes(stereo)
            stats["wav_sha256"] = hashlib.sha256(b).hexdigest()
            found = {"wav": b, "json": json.dumps(stats, separators=(",", ":")).encode()}
            self.cache[case] = found
            if len(self.cache) > 4:
                self.cache.popitem(last=False)
            return found


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key in ASSETS:
        file, mime = ASSETS[key]
        handler.reply((ROOT / file).read_bytes(), mime)
        return True
    if not getattr(handler.server, "p18_acoustics", None):
        handler.send_error(404, "No local acoustic library selected")
        return True
    from tools.common.p18_acoustic_lab import CASES

    parts = key.split(".")
    if len(parts) != 2 or parts[0] not in CASES or parts[1] not in ("wav", "json"):
        handler.send_error(404)
        return True
    data = handler.server.p18_acoustics.choose(parts[0])
    mime = "audio/wav" if parts[1] == "wav" else "application/json"
    handler.reply(data[parts[1]], mime)
    return True
