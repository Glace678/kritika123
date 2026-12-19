"""【模块职责】在回环工坊展示操作者预先固定的一两份压缩地图。
【上游入口与下游输出】槽位交给生产 read_layout 验 CHD/LZ4/CRC、原图 SHA 和 FE126。
【线程模型与不变量】原工坊顺序处理请求；每次只解码一个地图，服务端不留布局快照。
【安全修改指南】默认关闭；不接收客户端路径、不回源、不赋予通行权。失配不显示旧图。
"""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct

from kritika_client_toolkit.fast_streaming.chd_hash import canonical
from zenith_streamed_map import read_layout


ROOT = Path(__file__).resolve().parent
PAGE = "/zenith/stream-map"
WIRE = PAGE + "/layout"
MANIFEST = PAGE + "/maps"
LAYOUT_ROUTES = {WIRE: 0, WIRE + "/0": 0, WIRE + "/1": 1}
ASSETS = {
    PAGE: ("zenith_stream_map.html", "text/html; charset=utf-8"),
    "/zenith-stream-map.js": ("zenith_stream_map.js", "application/javascript; charset=utf-8"),
}
JSON = "application/json; charset=utf-8"
LOAD_ERRORS = (ValueError, OSError, LookupError, RuntimeError, OverflowError, struct.error, RecursionError)


@dataclass(frozen=True)
class Selection:
    cache: Path
    maps: tuple

    def load(self, slot):
        key, expected = self.maps[slot]
        result = read_layout(self.cache, key, expected, spatial=True)
        encoded = json_bytes(result)
        if len(encoded) > 4 * 1024 ** 2:
            raise ValueError("layout too large for the local browser")
        return encoded


def json_bytes(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def arguments(parser):
    parser.add_argument("--stream-map-cache", type=Path, help="private local CHD cache")
    parser.add_argument("--stream-map-key", help="explicit canonical .exportedmap resource key")
    parser.add_argument("--stream-map-sha256", help="trusted original map SHA-256")
    parser.add_argument("--stream-map-extra", nargs=2, metavar=("KEY", "SHA256"),
                        help="optional second fixed map from the same cache")


def options(args):
    return args.stream_map_cache, args.stream_map_key, args.stream_map_sha256, args.stream_map_extra


def validate_map(key, expected):
    if not 0 < len(key) <= 512 or key != canonical(key) or not key.endswith(".exportedmap"):
        raise ValueError("select a canonical .exportedmap resource key")
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError("provide the trusted original map SHA-256")
    return key, expected


def configure(cache, key, expected, extra=None):
    parts = cache, key, expected
    if not any(parts) and extra is None:
        return None
    if not all(parts):
        raise ValueError("provide all three --stream-map-* options")
    maps = (validate_map(key, expected),)
    if extra is not None:
        second = validate_map(*extra)
        if second[0] == key:
            raise ValueError("the second map must have a distinct resource key")
        maps += (second,)
    return Selection(cache, maps)


def reply_map(handler, selection, slot):
    if slot >= len(selection.maps):
        return handler.send_error(404)
    try:
        payload = selection.load(slot)
    except LOAD_ERRORS:
        return handler.reply(b'{"error":"layout unavailable"}', JSON, status=422)
    return handler.reply(payload, JSON)


def get(handler):
    asset = ASSETS.get(handler.path)
    slot = LAYOUT_ROUTES.get(handler.path)
    listing = handler.path == MANIFEST
    if asset is None and slot is None and not listing:
        return False
    selection = handler.server.zenith_stream_map
    if selection is None:
        handler.send_error(404)
    elif slot is not None:
        reply_map(handler, selection, slot)
    elif listing:
        handler.reply(json_bytes(selection.maps), JSON)
    else:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
    return True
