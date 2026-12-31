"""【模块职责】本机独立道具剖面路由：只允许固定自有展板、有限预设角度与深度，不接受用户文件或游戏数据。
【上下游】接收 p9_workshop 路由请求并调用 tools.common.p18_prop_section.exhibition；序列化前强校验网格几何与索引边界。
【线程模型与不变量】校验函数纯只读无副作用；正常载荷原样返回以保持 JSON 字节一致，异常载荷一律 HTTP 422 阻断。
【验证】运行 pytest model_viewer_upgrade/test_l182_prop_view_guards.py 验证正常展板与异常网格对抗用例。
"""

import json
import math
from pathlib import Path
import re

BASE = "/zenith/prop-section/"
ROOT = Path(__file__).resolve().parent / "p18_prop_room"
MAX_COORD_EXTENT = 100_000
ASSETS = {
    "": ("index.html", "text/html; charset=utf-8"),
    "room.js": ("room.js", "application/javascript"),
    "style.css": ("style.css", "text/css"),
}
PAIR = re.compile(r"view/(-?(?:[0-9]|[12][0-9]|3[0-5]))/([123])")


def _is_real_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_aabb_pair(mins, maxs, label, max_extent):
    if not isinstance(mins, (list, tuple)) or not isinstance(maxs, (list, tuple)):
        raise ValueError(f"{label} AABB bounds must be 3-element sequences")
    if len(mins) != 3 or len(maxs) != 3:
        raise ValueError(f"{label} AABB bounds must have length 3")
    for axis in range(3):
        lo, hi = mins[axis], maxs[axis]
        if not (_is_real_number(lo) and _is_real_number(hi)):
            raise ValueError(f"{label} AABB contains non-numeric bound")
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raise ValueError(f"{label} AABB contains non-finite bound")
        if lo > hi:
            raise ValueError(f"{label} AABB has inverted bounds (min > max)")
        if abs(lo) > max_extent or abs(hi) > max_extent:
            raise ValueError(f"{label} AABB exceeds MAX_COORD_EXTENT ({max_extent})")


def _validate_optional_bounds(container, label, max_extent):
    for key in ("aabb", "bounds"):
        if key not in container or container[key] is None:
            continue
        raw = container[key]
        if isinstance(raw, dict):
            _validate_aabb_pair(raw.get("min"), raw.get("max"), label, max_extent)
        elif isinstance(raw, (list, tuple)) and len(raw) == 2:
            _validate_aabb_pair(raw[0], raw[1], label, max_extent)
        else:
            raise ValueError(f"{label} {key} has invalid format")


def _validate_positions(positions, piece_idx, max_extent):
    if not isinstance(positions, list) or len(positions) == 0:
        raise ValueError(f"piece {piece_idx} positions must be a non-empty list")
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]
    for v_idx, pos in enumerate(positions):
        if not isinstance(pos, (list, tuple)) or len(pos) != 3:
            raise ValueError(f"piece {piece_idx} position {v_idx} must be a 3-tuple")
        for axis, coord in enumerate(pos):
            if not _is_real_number(coord) or not math.isfinite(coord):
                raise ValueError(f"piece {piece_idx} position {v_idx} has non-finite coordinate")
            if abs(coord) > max_extent:
                raise ValueError(
                    f"piece {piece_idx} position {v_idx} exceeds MAX_COORD_EXTENT ({max_extent})"
                )
            if coord < mins[axis]:
                mins[axis] = coord
            if coord > maxs[axis]:
                maxs[axis] = coord
    _validate_aabb_pair(mins, maxs, f"piece {piece_idx}", max_extent)


def _validate_triangles(triangles, vertex_count, piece_idx):
    if not isinstance(triangles, list) or len(triangles) == 0:
        raise ValueError(f"piece {piece_idx} triangles must be a non-empty list")
    for t_idx, tri in enumerate(triangles):
        if not isinstance(tri, (list, tuple)) or len(tri) != 3:
            raise ValueError(f"piece {piece_idx} triangle {t_idx} must have 3 indices")
        for idx in tri:
            if not isinstance(idx, int) or isinstance(idx, bool):
                raise ValueError(f"piece {piece_idx} triangle {t_idx} has non-integer index")
            if idx < 0 or idx >= vertex_count:
                raise ValueError(
                    f"piece {piece_idx} triangle {t_idx} index {idx} out of range [0, {vertex_count})"
                )


def validate_prop_payload(payload, max_extent=MAX_COORD_EXTENT):
    if not isinstance(payload, dict):
        raise ValueError("prop payload must be a mapping")
    _validate_optional_bounds(payload, "payload", max_extent)
    pieces = payload.get("pieces")
    if not isinstance(pieces, list) or len(pieces) == 0:
        raise ValueError("prop payload pieces must be a non-empty list")
    for piece_idx, piece in enumerate(pieces):
        if not isinstance(piece, dict):
            raise ValueError(f"piece {piece_idx} must be a mapping")
        _validate_optional_bounds(piece, f"piece {piece_idx}", max_extent)
        positions = piece.get("positions")
        _validate_positions(positions, piece_idx, max_extent)
        _validate_triangles(piece.get("triangles"), len(positions), piece_idx)
    return payload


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
        payload = validate_prop_payload(exhibition(lib, int(match[1]), int(match[2])))
        data = json.dumps(
            payload,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        handler.reply(data, "application/json")
    except ValueError as exc:
        detail = str(exc).strip() or "invalid prop section payload"
        handler.send_error(422, detail)
    return True
