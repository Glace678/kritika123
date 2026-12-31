"""【模块职责】本机独立道具剖面路由与 GPU 贴图 Mip 链显存预算强审计，仅允许固定自有展板与合法预设。
【上游入口与下游输出】供 p9_workshop.py 注册 /zenith/prop-section/ 路由，调用 p18_prop_section.exhibition 并审计贴图预算后返回 JSON 或 HTTP 422。
【线程模型与不变量】无状态纯函数审计，不修改传入负载；无贴图负载 0 B 静默透传，超限/畸形元数据绝不返回 HTTP 200。
【验证方法】运行 pytest model_viewer_upgrade/test_l182_texture_budget.py 核对 16K 拒载、Mip 链字节一致与无贴图兼容。
"""

import json
from pathlib import Path
import re

BASE = "/zenith/prop-section/"
ROOT = Path(__file__).resolve().parent / "p18_prop_room"
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "texture_budget.js": ("texture_budget.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
PAIR = re.compile(r"view/(-?(?:[0-9]|[12][0-9]|3[0-5]))/([123])")

DEFAULT_MAX_DIM = 4096
DEFAULT_BUDGET_BYTES = 16 * 1024 * 1024
MIN_DOWNSAMPLE_DIM = 4

_BLOCK_FORMATS = {
    "dxt1": 8,
    "bc1": 8,
    "ati1": 8,
    "bc4u": 8,
    "bc4s": 8,
    "dxt2": 16,
    "dxt3": 16,
    "dxt4": 16,
    "dxt5": 16,
    "bc2": 16,
    "bc3": 16,
    "ati2": 16,
    "bc5u": 16,
    "bc5s": 16,
    "bc7": 16,
}
_UNCOMPRESSED_FORMATS = {
    "rgba": (4, 1),
    "rgba8": (4, 1),
    "raw": (4, 1),
    "rgb": (3, 1),
    "rgb8": (3, 1),
    "rg8": (2, 1),
    "r8": (1, 1),
    "l16": (1, 2),
    "dds_l16": (1, 2),
    "r16": (1, 2),
    "rgba16f": (4, 2),
    "rgba32f": (4, 4),
}


def _require_pos_int(value, name, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"invalid {name}: expected integer >= {minimum}")
    return value


def _parse_texture_spec(entry):
    if not isinstance(entry, dict):
        raise ValueError("texture entry must be a dict")
    width = _require_pos_int(entry.get("width"), "width")
    height = _require_pos_int(entry.get("height"), "height")
    raw_fmt = entry.get("format", "rgba8")
    if not isinstance(raw_fmt, str) or not raw_fmt.strip():
        raise ValueError("invalid texture format")
    fmt = raw_fmt.strip().lower()
    raw_mips = entry.get("mip_levels", entry.get("mipLevels", 1))
    mip_levels = _require_pos_int(raw_mips, "mip_levels")
    max_mips = max(width, height).bit_length()
    if mip_levels > max_mips:
        raise ValueError(f"mip_levels {mip_levels} exceeds max chain depth {max_mips}")
    if "channels" in entry and entry["channels"] is not None:
        channels = _require_pos_int(entry["channels"], "channels")
        if channels > 4:
            raise ValueError("channels must be between 1 and 4")
    else:
        channels = None
    if fmt in _BLOCK_FORMATS:
        return width, height, mip_levels, fmt, _BLOCK_FORMATS[fmt], 0, 0
    if fmt not in _UNCOMPRESSED_FORMATS:
        raise ValueError(f"unsupported texture format: {fmt}")
    def_channels, def_bpc = _UNCOMPRESSED_FORMATS[fmt]
    eff_channels = def_channels if channels is None else channels
    raw_bpc = entry.get("bytes_per_channel", entry.get("bytesPerChannel", def_bpc))
    bpc = _require_pos_int(raw_bpc, "bytes_per_channel")
    if bpc not in (1, 2, 4):
        raise ValueError("bytes_per_channel must be 1, 2, or 4")
    return width, height, mip_levels, fmt, 0, eff_channels, bpc


def _mip_level_bytes(width, height, block_bytes, channels, bpc):
    if block_bytes:
        return ((width + 3) // 4) * ((height + 3) // 4) * block_bytes
    return width * height * channels * bpc


def _mip_chain(width, height, mip_levels, block_bytes, channels, bpc):
    levels = []
    for level in range(mip_levels):
        mw = max(1, width >> level)
        mh = max(1, height >> level)
        size = _mip_level_bytes(mw, mh, block_bytes, channels, bpc)
        levels.append((level, mw, mh, size))
    return levels


def _select_downsampled(levels, max_dim, remaining, block_bytes, channels, bpc):
    total = sum(item[3] for item in levels)
    for idx, (level, mw, mh, size) in enumerate(levels):
        aligned = (not block_bytes) or (mw % 4 == 0 and mh % 4 == 0)
        if aligned and mw <= max_dim and mh <= max_dim and total <= remaining:
            return level, mw, mh, len(levels) - idx, total
        total -= size
    if block_bytes or len(levels) > 1:
        raise ValueError("texture cannot fit within budget or max_dim after mip trim")
    _, width, height, _ = levels[0]
    for shift in range(1, max(width, height).bit_length()):
        mw, mh = max(1, width >> shift), max(1, height >> shift)
        if mw < MIN_DOWNSAMPLE_DIM and mh < MIN_DOWNSAMPLE_DIM:
            break
        size = _mip_level_bytes(mw, mh, 0, channels, bpc)
        if mw <= max_dim and mh <= max_dim and size <= remaining:
            return shift, mw, mh, 1, size
    raise ValueError("texture cannot fit within budget or max_dim after downsample")


def _audit_one_texture(index, raw, max_dim, remaining, allow_downsample):
    w, h, mips, fmt, block_bytes, ch, bpc = _parse_texture_spec(raw)
    chain = _mip_chain(w, h, mips, block_bytes, ch, bpc)
    chain_bytes = sum(item[3] for item in chain)
    over_dim = w > max_dim or h > max_dim
    over_budget = chain_bytes > remaining
    if not over_dim and not over_budget:
        first, ew, eh, emips, used, downsampled = 0, w, h, mips, chain_bytes, False
    elif allow_downsample:
        first, ew, eh, emips, used = _select_downsampled(
            chain, max_dim, remaining, block_bytes, ch, bpc
        )
        downsampled = True
    elif over_dim:
        raise ValueError(f"texture[{index}] {w}x{h} exceeds max_dim {max_dim}")
    else:
        raise ValueError(
            f"texture[{index}] budget exceeded: {chain_bytes} > remaining {remaining}"
        )
    return {
        "index": index,
        "format": fmt,
        "width": ew,
        "height": eh,
        "first_level": first,
        "mip_levels": emips,
        "bytes": used,
        "original_bytes": chain_bytes,
        "downsampled": downsampled,
    }


def audit_texture_budget(
    textures,
    max_dim=DEFAULT_MAX_DIM,
    budget_bytes=DEFAULT_BUDGET_BYTES,
    *,
    allow_downsample=False,
):
    """审计贴图元数据与 Mip 链显存字节预算，超限时拒绝或按需输出安全降采样计划。"""
    _require_pos_int(max_dim, "max_dim")
    _require_pos_int(budget_bytes, "budget_bytes", minimum=0)
    if textures is None:
        textures = []
    if not isinstance(textures, (list, tuple)):
        raise ValueError("textures must be a sequence")
    total_bytes = 0
    entries = []
    any_downsampled = False
    for index, raw in enumerate(textures):
        item = _audit_one_texture(
            index, raw, max_dim, budget_bytes - total_bytes, allow_downsample
        )
        total_bytes += item["bytes"]
        any_downsampled = any_downsampled or item["downsampled"]
        entries.append(item)
    return {
        "ok": True,
        "total_bytes": total_bytes,
        "budget_bytes": budget_bytes,
        "max_dim": max_dim,
        "downsampled": any_downsampled,
        "entries": entries,
    }


def _extract_textures(payload):
    if not isinstance(payload, dict):
        return []
    found = []
    top = payload.get("textures")
    if top is not None:
        if not isinstance(top, (list, tuple)):
            raise ValueError("payload textures must be a list")
        found.extend(top)
    for piece in payload.get("pieces", ()):
        if not isinstance(piece, dict):
            continue
        single = piece.get("texture")
        if single is not None:
            found.append(single)
        multi = piece.get("textures")
        if multi is not None:
            if not isinstance(multi, (list, tuple)):
                raise ValueError("piece textures must be a list")
            found.extend(multi)
    return found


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
        payload = exhibition(lib, int(match[1]), int(match[2]))
        audit_texture_budget(_extract_textures(payload))
        data = json.dumps(
            payload,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        handler.reply(data, "application/json")
    except ValueError as exc:
        handler.send_error(422, f"prop section or texture budget rejected: {exc}")
    return True
