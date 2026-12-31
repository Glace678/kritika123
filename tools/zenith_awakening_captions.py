"""【模块职责】在本机真实 GLES 上将原跳字图集、材质和排版图元绘成透明画面。
【上游入口与下游输出】离线觉醒 CLI 传入原生两帧排版；新增两张完整 HD PNG 和来源摘要。
【线程模型与不变量】单线程、原图元顺序、RGBA 预乘混合；画面输出前不触及游戏文件。
【安全修改指南】工具必须由用户明确指定，不下载或执行证据内代码；不宣称原版客户端接线。
"""
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image

from zenith_physics_hud import CAPTION_VIEWPORT as SIZE, configure

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zenith.optics.egl32 import Context, FLOAT, INT, POINTER, UINT, require

ATLAS = (352, 48)
VERTEX = """#version 310 es
layout(location=0) out highp vec2 coords;
uniform highp vec4 dest;
uniform highp vec4 spriteUv;
void main()
{
    vec2 q = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    coords = mix(spriteUv.xy, spriteUv.zw, q);
    gl_Position = vec4(mix(dest.xy, dest.zw, q), 0., 1.);
}
"""


def digest(data):
    return sha256(data).hexdigest()


def checked_tool(path):
    result = path.resolve(strict=True)
    if not result.is_file() or not os.access(result, os.X_OK):
        raise ValueError("caption tool is not a local executable")
    return str(result)


def compile_fragment(target, dxc, cross):
    src = ROOT / "native_runtime_bridge/camera_director/caption_msdf.hlsl"
    spv = target / "caption.spv"
    fragment = target / "caption.frag"
    commands = (
        [checked_tool(dxc), "-T", "ps_6_0", "-E", "Caption", "-spirv", "-Fo", spv, src],
        [checked_tool(cross), spv, "--es", "--version", "310", "--output", fragment],
    )
    for command in commands:
        try:
            subprocess.run(command, cwd=target, check=True, capture_output=True, timeout=30)
        except subprocess.SubprocessError as error:
            stderr = getattr(error, "stderr", b"") or b""
            raise ValueError("caption translation failed: " + stderr[:2048].decode(errors="replace")) from error
    source = fragment.read_text(encoding="utf-8")
    hashes = dict(hlsl_sha256=digest(src.read_bytes()), spirv_sha256=digest(spv.read_bytes()),
                  essl_sha256=digest(source.encode("utf-8")))
    return source, hashes


def native_atlas(library):
    configure(library)
    pixels = (ct.c_uint8 * (ATLAS[0] * ATLAS[1] * 3))()
    require(library.kpu_hud_atlas(pixels, len(pixels)) == 1, "native RGB8 atlas unavailable")
    return pixels


def uniform(context, program, name):
    location = context.method("glGetUniformLocation", INT, UINT, ct.c_char_p)(program, name.encode())
    require(location >= 0, "missing draw uniform " + name)
    return location


def color(value):
    return [(value >> shift & 255) / 255. for shift in (24, 16, 8, 0)]


class CaptionSurface:
    def __init__(self, context, fragment, pixels):
        self.ctx = context
        self.ctx.targets(1, *SIZE, 1)
        self.program = context.program(VERTEX, fragment)
        self.destination = uniform(context, self.program, "dest")
        self.atlas_uv = uniform(context, self.program, "spriteUv")
        self.atlas(pixels)
        self.buffer()
        context.method("glViewport", None, INT, INT, INT, INT)(0, 0, *SIZE)
        context.method("glClearColor", None, FLOAT, FLOAT, FLOAT, FLOAT)(0, 0, 0, 0)
        context.method("glEnable", None, UINT)(0x0BE2)
        context.method("glBlendFunc", None, UINT, UINT)(1, 0x0303)
        self.vec4 = context.method("glUniform4f", None, INT, FLOAT, FLOAT, FLOAT, FLOAT)
        self.put = context.method("glBufferSubData", None, UINT, ct.c_ssize_t, ct.c_ssize_t, POINTER)
        self.triangles = context.method("glDrawArrays", None, UINT, INT, INT)
        self.ready()

    def atlas(self, pixels):
        active = self.ctx.method("glGetUniformLocation", INT, UINT, ct.c_char_p)
        length = INT()
        count = INT()
        self.ctx.method("glGetProgramiv", None, UINT, UINT, POINTER)(self.program, 0x8B86, ct.byref(count))
        samplers = 0
        for index in range(count.value):
            kind = UINT()
            size = INT()
            name = ct.create_string_buffer(256)
            info = self.ctx.method("glGetActiveUniform", None, UINT, UINT, INT, POINTER, POINTER, POINTER, POINTER)
            info(self.program, index, len(name), ct.byref(length), ct.byref(size), ct.byref(kind), name)
            if kind.value == 0x8B5E:
                samplers += 1
                slot = active(self.program, name.value)
                self.ctx.method("glUniform1i", None, INT, INT)(slot, 0)
        require(samplers == 1, "caption requires exactly one combined digits sampler")
        texture = UINT()
        self.ctx.method("glGenTextures", None, INT, POINTER)(1, ct.byref(texture))
        self.ctx.method("glActiveTexture", None, UINT)(0x84C0)
        self.ctx.method("glBindTexture", None, UINT, UINT)(0x0DE1, texture)
        upload = self.ctx.method("glTexImage2D", None, UINT, INT, INT, INT, INT, INT, UINT, UINT, POINTER)
        upload(0x0DE1, 0, 0x8051, *ATLAS, 0, 0x1907, 0x1401, pixels)
        params = self.ctx.method("glTexParameteri", None, UINT, UINT, INT)
        for option in (0x2800, 0x2801):
            params(0x0DE1, option, 0x2601)
        for option in (0x2802, 0x2803):
            params(0x0DE1, option, 0x812F)

    def buffer(self):
        block = UINT()
        self.ctx.method("glGenBuffers", None, INT, POINTER)(1, ct.byref(block))
        self.ctx.method("glBindBuffer", None, UINT, UINT)(0x8A11, block)
        self.ctx.method("glBufferData", None, UINT, ct.c_ssize_t, POINTER, UINT)(0x8A11, 48, None, 0x88E8)
        self.ctx.method("glBindBufferBase", None, UINT, UINT, UINT)(0x8A11, 0, block)
        blocks = INT()
        query = self.ctx.method("glGetProgramiv", None, UINT, UINT, POINTER)
        query(self.program, 0x8A36, ct.byref(blocks))
        require(blocks.value == 1, "caption requires a single color block")
        query = self.ctx.method("glGetActiveUniformBlockiv", None, UINT, UINT, UINT, POINTER)
        query(self.program, 0, 0x8A40, ct.byref(blocks))
        require(blocks.value == 48, "caption color block must hold three float4 values")
        self.ctx.method("glUniformBlockBinding", None, UINT, UINT, UINT)(self.program, 0, 0)

    def ready(self):
        require(self.ctx.method("glGetError", UINT)() == 0, "caption GLES operation failed")

    def glyph(self, sprite):
        x0, y0, x1, y1 = sprite["rect"]
        width, height = SIZE
        self.vec4(self.destination, 2 * x0 / width - 1, 1 - 2 * y0 / height,
                  2 * x1 / width - 1, 1 - 2 * y1 / height)
        self.vec4(self.atlas_uv, *sprite["uv"])
        rgba = color(sprite["top"]) + color(sprite["bottom"]) + color(sprite["outline"])
        self.put(0x8A11, 0, 48, (FLOAT * 12)(*rgba))
        self.triangles(5, 0, 4)

    def draw(self, sprites):
        self.ctx.method("glClear", None, UINT)(0x4000)
        for sprite in sprites:
            self.glyph(sprite)
        raw = self.ctx.read_color(0, *SIZE)[::-1]
        self.ready()
        require(np.isfinite(raw).all(), "caption returned nonfinite target")
        require(raw.min() >= -1.e-6 and raw.max() <= 1.000001, "caption beyond normalized display range")
        rgba = raw.copy()
        alpha = rgba[:, :, 3:4]
        np.divide(rgba[:, :, :3], alpha, out=rgba[:, :, :3], where=alpha > 0)
        return np.rint(np.clip(rgba, 0, 1) * 255).astype(np.uint8)


def render_caption(library, hud, output, dxc, cross):
    require(tuple(hud["viewport"]) == SIZE, "caption export requires authored 1920×1080 viewport")
    target = output.resolve()
    target.mkdir()
    fragment, pins = compile_fragment(target, dxc, cross)
    atlas = native_atlas(library)
    os.environ.update(LIBGL_ALWAYS_SOFTWARE="1", MESA_SHADER_CACHE_DISABLE="true")
    with Context() as context:
        require("llvmpipe" in context.renderer, "expected Linux software GLES")
        painter = CaptionSurface(context, fragment, atlas)
        renders = []
        for frame in hud["frames"]:
            pixels = painter.draw(frame["sprites"])
            name = f"caption-{frame['tick']}.png"
            with (target / name).open("xb") as stream:
                Image.fromarray(pixels, "RGBA").save(stream, format="PNG")
            renders.append(dict(tick=frame["tick"], file=name, glyphs=len(frame["sprites"]),
                                rgba_sha256=digest(pixels.tobytes())))
        return dict(**pins, scope="authored-offline-software-gles", renderer=context.renderer,
                    format="RGBA8 straight alpha / top-left / lossless PNG", viewport=list(SIZE),
                    atlas_sha256=digest(bytes(atlas)), frames=renders)
