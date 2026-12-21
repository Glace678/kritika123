"""【模块职责】向本机工坊提供真实三维烟计算产生的固定格式六向光图，只读。
【上下游】操作者给出烘焙图和独立散列；网页仅能请求固定名称和已核准的内存字节。
【不变量】现有回环与同源检查不变；不开游戏进程，不读取原版贴图或任意网址。
【修改指南】新增资产须固定在 ASSETS，未提供光图就显示缺少输入，不造假数据。
"""

import hashlib
from pathlib import Path
import struct

BASE = "/zenith/volumetric/"
ROOT = Path(__file__).resolve().parent / "p18_volumetric"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "viewer.js": ("viewer.js", "application/javascript"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
}


def options(parser):
    parser.add_argument(
        "--p18-sixway-atlas", nargs=2, metavar=("PATH", "SHA256"), help="自有体积烟烘焙光图及独立摘要"
    )


def configure(option):
    if not option:
        return None
    path, digest = option
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 12 + 128 * 128 * 9:
        raise ValueError("invalid bounded six-way atlas")
    data = p.read_bytes()
    if len(data) < 12 or data[:8] != b"P18SWAY1" or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("six-way atlas format or independent SHA-256 differs")
    w, h = struct.unpack("<HH", data[8:12])
    if not (1 <= w <= 128 and 1 <= h <= 128 and len(data) == 12 + w * h * 9):
        raise ValueError("invalid six-way plane layout")
    return data


def get(handler):
    if not handler.path.startswith(BASE):
        return False
    key = handler.path[len(BASE) :]
    if key == "atlas":
        atlas = getattr(handler.server, "p18_sixway", None)
        if atlas is None:
            handler.reply("未提供已核实的光图".encode(), "text/plain; charset=utf-8", 404)
            return True
        handler.reply(atlas, "application/octet-stream")
        return True
    pair = ASSETS.get(key)
    if not pair:
        handler.send_error(404)
        return True
    name, mime = pair
    handler.reply((ROOT / name).read_bytes(), mime)
    return True
