"""【模块职责】在已有回环工坊发布显式固定的压缩缓存地图，只提供真实观察到的位置。
【上游入口与下游输出】调用生产 read_layout 的 CHD/LZ4/CRC、原图 SHA 与 FE126 解析，发布固定数据。
【线程模型与不变量】启动时只读一次；请求不接受文件路径，不重解压缓存或跨网获取资产。
【安全修改指南】默认不开放；坐标标记和区域覆盖不冒充模型、特效播放或安全导航授权。
"""
import json
from pathlib import Path
import struct

from zenith_streamed_map import read_layout


ROOT = Path(__file__).resolve().parent
PAGE = "/zenith/stream-map"
WIRE = "/zenith/stream-map/layout"
ASSETS = {
    PAGE: ("zenith_stream_map.html", "text/html; charset=utf-8"),
    "/zenith-stream-map.js": ("zenith_stream_map.js", "application/javascript; charset=utf-8"),
}


def arguments(parser):
    parser.add_argument("--stream-map-cache", type=Path, help="private local CHD cache for one map")
    parser.add_argument("--stream-map-key", help="explicit canonical .exportedmap resource key")
    parser.add_argument("--stream-map-sha256", help="trusted original map SHA-256")


def options(args):
    return args.stream_map_cache, args.stream_map_key, args.stream_map_sha256


def configure(cache, key, expected):
    parts = cache, key, expected
    if not any(parts):
        return None
    if not all(parts):
        raise ValueError("provide all three --stream-map-* options")
    try:
        result = read_layout(cache, key, expected, spatial=True)
        encoded = json.dumps(result, allow_nan=False, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    except (LookupError, OverflowError, struct.error, RecursionError) as error:
        raise ValueError("cannot read the fixed streamed layout") from error
    if len(encoded) > 4 * 1024 ** 2:
        raise ValueError("layout too large for the local browser")
    return encoded


def get(handler):
    asset = ASSETS.get(handler.path)
    if asset is None and handler.path != WIRE:
        return False
    layout = handler.server.zenith_stream_map
    if layout is None:
        handler.send_error(404)
    elif handler.path == WIRE:
        handler.reply(layout, "application/json; charset=utf-8")
    else:
        name, kind = asset
        handler.reply((ROOT / name).read_bytes(), kind)
    return True
