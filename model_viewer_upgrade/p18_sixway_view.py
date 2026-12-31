"""【模块职责】向本机工坊提供真实三维烟计算产生的固定格式六向光图，只读。
【上下游】操作者给出烘焙图和独立散列；网页仅能请求固定名称和已核准的内存字节。
【不变量】现有回环与同源检查不变；不开游戏进程，不读取原版贴图或任意网址。
【修改指南】新增资产须固定在 ASSETS，未提供光图就显示缺少输入，不造假数据。
"""

import hashlib
from pathlib import Path
import struct
import tempfile

BASE = "/zenith/volumetric/"
ROOT = Path(__file__).resolve().parent / "p18_volumetric"
MAX_ATLAS_BYTES = 12 + 128 * 128 * 9
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "viewer.js": ("viewer.js", "application/javascript"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
}


def options(parser):
    parser.add_argument(
        "--p18-sixway-atlas", nargs=2, metavar=("PATH", "SHA256"), help="自有体积烟烘焙光图及独立摘要"
    )


def _ancestor_stop_root(candidate, allowed_root):
    if allowed_root is not None:
        root_raw = Path(allowed_root)
        try:
            root = root_raw.resolve(strict=True)
        except OSError as exc:
            raise ValueError("invalid bounded six-way atlas") from exc
        if not root.is_dir():
            raise ValueError("invalid bounded six-way atlas")
        if not candidate.is_absolute():
            return root / candidate, root, root
        if candidate.is_relative_to(root):
            return candidate, root, root
        if candidate.is_relative_to(root_raw):
            return candidate, root_raw, root
        raise ValueError("invalid bounded six-way atlas")
    if not candidate.is_absolute():
        return candidate, None, None
    cwd, tmp = Path.cwd(), Path(tempfile.gettempdir())
    roots = (cwd, cwd.resolve(), tmp, tmp.resolve())
    bases = [base for base in roots if candidate.is_relative_to(base)]
    stop_at = max(bases, key=lambda base: len(base.parts)) if bases else None
    return candidate, stop_at, None


def _has_symlink_component(candidate, stop_at):
    for node in (candidate, *candidate.parents):
        if stop_at is not None and node == stop_at:
            break
        if node.is_symlink():
            return True
    return False


def _resolve_atlas_path(path, allowed_root=None):
    if not path or not str(path):
        raise ValueError("invalid bounded six-way atlas")
    raw_path = Path(path)
    if ".." in raw_path.parts:
        raise ValueError("invalid bounded six-way atlas")
    candidate, stop_at, enforced_root = _ancestor_stop_root(raw_path, allowed_root)
    if _has_symlink_component(candidate, stop_at):
        raise ValueError("invalid bounded six-way atlas")
    try:
        resolved = candidate.resolve(strict=True)
        size = resolved.stat().st_size
    except OSError as exc:
        raise ValueError("invalid bounded six-way atlas") from exc
    if enforced_root is not None and not resolved.is_relative_to(enforced_root):
        raise ValueError("invalid bounded six-way atlas")
    if not resolved.is_file() or size > MAX_ATLAS_BYTES:
        raise ValueError("invalid bounded six-way atlas")
    return resolved


def configure(option, allowed_root=None):
    if not option:
        return None
    path, digest = option
    p = _resolve_atlas_path(path, allowed_root=allowed_root)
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
