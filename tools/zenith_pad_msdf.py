"""【模块职责】把原生 RGB MSDF 图集和已验证跳字图元合成到本机 SDL。
【上游入口与下游输出】原生 atlas 与 glyph UV/rect；输出仅由当前 SDL 渲染器持有的纹理。
【线程模型与不变量】只在本机渲染线程工作，64 项缓存且每边不超过 64 像素。
【安全修改指南】保持透明混合、字形来源及固定生命周期；不从按键推测命中。
"""
from collections import OrderedDict
import ctypes as ct
from math import floor
import sys

from zenith_pad_sdl import bind

WIDTH, HEIGHT = 352, 48
RGBA32 = 0x16762004 if sys.byteorder == "little" else 0x16462004
CACHE = 64


def unit(value):
    return max(0., min(1., value))


def sample(rgb, u, v):
    x, y = u * WIDTH - .5, v * HEIGHT - .5
    ix, iy = floor(x), floor(y)
    tx, ty = x - ix, y - iy
    pair_x = [max(0, min(WIDTH - 1, ix + step)) for step in (0, 1)]
    pair_y = [max(0, min(HEIGHT - 1, iy + step)) for step in (0, 1)]
    a, b, c, d = (3 * (py * WIDTH + px) for py in pair_y for px in pair_x)
    values = []
    for k in range(3):
        top = rgb[a + k] * (1. - tx) + rgb[b + k] * tx
        bottom = rgb[c + k] * (1. - tx) + rgb[d + k] * tx
        values.append(top * (1. - ty) + bottom * ty)
    return (sorted(values)[1] / 255. - .5) * 8.


def unpack(color):
    return tuple((color >> step) & 255 for step in (24, 16, 8, 0))


def coverage(fill, edge, inside, shape):
    # SDL 混合需要直通 RGB；先按原 shader 的预乘规则合成，再除透明度。
    a = fill[3] * inside
    b = edge[3] * (shape - inside)
    if a + b <= 0.:
        return (0, 0, 0, 0)
    channels = tuple(round((c * a + d * b) / (a + b)) for c, d in zip(fill[:3], edge[:3], strict=True))
    return (*channels, round(a + b))


def raster(rgb, uv, width, height, top, bottom, edge):
    u0, v0, u1, v1 = uv
    su, sv = (u1 - u0) / width, (v1 - v0) / height
    stride = width + 1
    table = tuple(sample(rgb, u0 + (x + .5) * su, v0 + (y + .5) * sv)
                  for y in range(height + 1) for x in range(stride))
    pixels = bytearray()
    for y in range(height):
        v = unit(v0 + (y + .5) * sv)
        fill = tuple(a + (b - a) * v for a, b in zip(top, bottom, strict=True))
        for x in range(width):
            at = y * stride + x
            d = table[at]
            footprint = min(2.5, max(abs(table[at + 1] - d) + abs(table[at + stride] - d), .001))
            inside = unit(.5 + d / footprint)
            shape = unit(.5 + (d + 1.4) / footprint)
            pixels.extend(coverage(fill, edge, inside, shape))
    return bytes(pixels)


def colors(sprite, tint):
    top, bottom, outline = [unpack(sprite[key]) for key in ("top", "bottom", "outline")]
    if tint:
        top, bottom = (tuple(round(channel * level / 255) for channel, level in
                             zip(row[:3], tint, strict=True)) + row[3:] for row in (top, bottom))
    return top, bottom, outline


class CaptionTextures:
    def __init__(self, native, view):
        rgb = (ct.c_uint8 * (3 * WIDTH * HEIGHT))()
        if native.kpu_hud_atlas(rgb, len(rgb)) != 1:
            raise ValueError("Native RGB caption atlas unavailable")
        self.rgb = bytes(rgb)
        self.view = view
        self.cache = OrderedDict()
        ptr, integer = ct.c_void_p, ct.c_int
        lib = view.api
        self.create = bind(lib, "CreateTexture", ptr, ptr, ct.c_uint32, integer, integer, integer)
        self.upload = bind(lib, "UpdateTexture", integer, ptr, ptr, ptr, integer)
        self.blend = bind(lib, "SetTextureBlendMode", integer, ptr, integer)
        self.copy = bind(lib, "RenderCopy", integer, ptr, ptr, ptr, ptr)
        self.destroy = bind(lib, "DestroyTexture", None, ptr)

    def texture(self, key):
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        if len(self.cache) >= CACHE:
            _, oldest = self.cache.popitem(last=False)
            self.destroy(oldest)
        uv, width, height, top, bottom, edge = key
        data = raster(self.rgb, uv, width, height, top, bottom, edge)
        handle = self.create(self.view.renderer, RGBA32, 0, width, height)
        if not handle:
            raise RuntimeError("SDL caption texture unavailable")
        try:
            self.view.check(self.blend(handle, 1))
            self.view.check(self.upload(handle, None, data, width * 4))
        except BaseException:
            self.destroy(handle)
            raise
        self.cache[key] = handle
        return handle

    def draw(self, sprite, tint, rect_type):
        x, y, right, bottom = [round(value) for value in sprite["rect"]]
        width, height = right - x, bottom - y
        if not 1 <= width <= 64 or not 1 <= height <= 64:
            raise ValueError("Caption size outside local SDL bound")
        key = (tuple(sprite["uv"]), width, height, *colors(sprite, tint))
        target = rect_type(x, y, width, height)
        self.view.check(self.copy(self.view.renderer, self.texture(key), None, ct.byref(target)))

    def close(self):
        for handle in self.cache.values():
            self.destroy(handle)
        self.cache.clear()
