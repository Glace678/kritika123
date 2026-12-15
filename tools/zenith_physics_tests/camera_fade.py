# 【模块职责】把实际 HLSL 经 SPIR-V 转到 ES 3.1，并以无窗口软件 GLES 逐位比对 8×8 屏幕网。
# 【上游入口与下游输出】camera_check 调用。采集编译记录、运行设备与各档位真实帧缓冲 Alpha。
# 【线程模型与不变量】单进程仅一个 EGL 上下文；关闭缓存；字节序与 CPU 位图逐像素比较。
# 【安全修改指南（供人类与轻量 AI 阅读）】这是软件光栅器实验，不能替代真 GPU、主角遮挡、SM2/3 或实机跑图。
import ctypes as ct
import os

import numpy as np

from camera_oracle import require
from verify import ROOT, invoke, sha, write
from zenith_physics_camera import Control, Frame, Pose, Triplet, geometry


P = ct.c_void_p
S = ct.c_char_p
I = ct.c_int
U = ct.c_uint
B = ct.c_uint8
F = ct.c_float
VERTEX = """#version 310 es
layout(location=0) out highp vec4 color;
void main()
{
    vec2 point = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(point * 2.0 - 1.0, 0.0, 1.0);
    color = vec4(1.0);
}
"""


def declare(lib, name, result, *arguments):
    symbol = getattr(lib, name)
    symbol.argtypes = arguments
    symbol.restype = result
    return symbol


def attrs(*args):
    return (I * (len(args) + 1))(*args, 0x3038)


class Surface:
    def __init__(self, width=8, height=8, depth=0):
        self.depth = depth
        self.width = width
        self.height = height

    def __enter__(self):
        os.environ.update(LIBGL_ALWAYS_SOFTWARE="1", EGL_PLATFORM="surfaceless", MESA_SHADER_CACHE_DISABLE="true")
        egl = ct.CDLL("libEGL.so.1")
        self.egl = egl
        display = declare(egl, "eglGetDisplay", P, P)(None)
        self.display = display
        require(display and declare(egl, "eglInitialize", U, P, P, P)(display, None, None), "EGL unavailable")
        require(declare(egl, "eglBindAPI", U, U)(0x30A0), "GLES unavailable")
        channels = (0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8, 0x3025, self.depth)
        options = attrs(0x3040, 0x40, 0x3033, 1, *channels)
        choose = declare(egl, "eglChooseConfig", U, P, P, P, I, P)
        config = P()
        count = I()
        ok = choose(display, options, ct.byref(config), 1, ct.byref(count))
        require(ok and count.value == 1, "RGBA8 not found")
        create = declare(egl, "eglCreatePbufferSurface", P, P, P, P)
        self.surface = create(display, config, attrs(0x3057, self.width, 0x3056, self.height))
        context = declare(egl, "eglCreateContext", P, P, P, P, P)
        self.context = context(display, config, None, attrs(0x3098, 3))
        require(self.surface and self.context, "EGL construction failed")
        switch = declare(egl, "eglMakeCurrent", U, P, P, P, P)
        require(switch(display, self.surface, self.surface, self.context), "EGL context rejected")
        return bindings()

    def __exit__(self, *_):
        self.egl.eglMakeCurrent(self.display, None, None, None)
        declare(self.egl, "eglDestroyContext", U, P, P)(self.display, self.context)
        declare(self.egl, "eglDestroySurface", U, P, P)(self.display, self.surface)
        declare(self.egl, "eglTerminate", U, P)(self.display)


def bindings():
    gl = ct.CDLL("libGLESv2.so.2")
    declare(gl, "glGetString", S, U)
    declare(gl, "glGetError", U)
    declare(gl, "glCreateShader", U, U)
    declare(gl, "glShaderSource", None, U, I, P, P)
    declare(gl, "glCompileShader", None, U)
    declare(gl, "glGetShaderiv", None, U, U, P)
    declare(gl, "glGetShaderInfoLog", None, U, I, P, P)
    declare(gl, "glCreateProgram", U)
    declare(gl, "glAttachShader", None, U, U)
    declare(gl, "glLinkProgram", None, U)
    declare(gl, "glGetProgramiv", None, U, U, P)
    declare(gl, "glGetProgramInfoLog", None, U, I, P, P)
    declare(gl, "glUseProgram", None, U)
    declare(gl, "glGenTextures", None, I, P)
    declare(gl, "glBindTexture", None, U, U)
    declare(gl, "glTexImage2D", None, U, I, I, I, I, I, U, U, P)
    declare(gl, "glTexParameteri", None, U, U, I)
    declare(gl, "glGenBuffers", None, I, P)
    declare(gl, "glBindBuffer", None, U, U)
    declare(gl, "glBufferData", None, U, ct.c_ssize_t, P, U)
    declare(gl, "glBufferSubData", None, U, ct.c_ssize_t, ct.c_ssize_t, P)
    declare(gl, "glBindBufferBase", None, U, U, U)
    declare(gl, "glViewport", None, I, I, I, I)
    declare(gl, "glClearColor", None, F, F, F, F)
    declare(gl, "glClear", None, U)
    declare(gl, "glDrawArrays", None, U, I, I)
    declare(gl, "glReadPixels", None, I, I, I, I, U, U, P)
    return gl


def program_link(gl, fragment, vertex):
    program = gl.glCreateProgram()
    for kind, source in ((0x8B31, vertex), (0x8B30, fragment)):
        shader = gl.glCreateShader(kind)
        code = S(source.encode("utf-8"))
        gl.glShaderSource(shader, 1, ct.byref(code), None)
        gl.glCompileShader(shader)
        status = I()
        gl.glGetShaderiv(shader, 0x8B81, ct.byref(status))
        if not status.value:
            log = ct.create_string_buffer(8192)
            gl.glGetShaderInfoLog(shader, len(log), None, log)
            raise ValueError(log.value)
        gl.glAttachShader(program, shader)
    gl.glLinkProgram(program)
    gl.glGetProgramiv(program, 0x8B82, ct.byref(status))
    if not status.value:
        log = ct.create_string_buffer(8192)
        gl.glGetProgramInfoLog(program, len(log), None, log)
        raise ValueError(log.value)
    gl.glUseProgram(program)


def pipeline(gl, fragment, ranks, vertex=VERTEX, dimensions=(8, 8), caption=False):
    program_link(gl, fragment, vertex)
    width, height = dimensions
    texture = U()
    gl.glGenTextures(1, ct.byref(texture))
    gl.glBindTexture(0x0DE1, texture)
    layout = 0x8051 if caption else 0x8229
    channels = 0x1907 if caption else 0x1903
    gl.glTexImage2D(0x0DE1, 0, layout, width, height, 0, channels, 0x1401, ranks)
    for wrap in (0x2802, 0x2803):
        gl.glTexParameteri(0x0DE1, wrap, 0x812F)
    for option in (0x2800, 0x2801):
        gl.glTexParameteri(0x0DE1, option, 0x2601 if caption else 0x2600)
    buffer = U()
    gl.glGenBuffers(1, ct.byref(buffer))
    gl.glBindBuffer(0x8A11, buffer)
    gl.glBufferData(0x8A11, 48 if caption else 16, None, 0x88E8)
    gl.glBindBufferBase(0x8A11, 0, buffer)
    gl.glViewport(0, 0, width, height)
    gl.glClearColor(0, 0, 0, 0)
    require(gl.glGetError() == 0, "GLES invalid setup")


def render(gl, length):
    pixels = (B * 256)()
    gl.glClear(0x4000)
    gl.glBufferSubData(0x8A11, 0, 4, ct.byref(F(length)))
    gl.glDrawArrays(4, 0, 3)
    gl.glReadPixels(0, 0, 8, 8, 0x1908, 0x1401, pixels)
    require(gl.glGetError() == 0, "GLES rendering error")
    require(all(a in (0, 255) for a in pixels), "nonbinary dither")
    return sum(1 << i for i, alpha in enumerate(pixels[3::4]) if alpha)


def spectral(ranks):
    tile = np.array(ranks).reshape((8, 8))
    frequency = np.fft.fftfreq(8) * 8
    squared = np.add.outer(frequency ** 2, frequency ** 2)
    result = []
    for count in range(8, 64, 8):
        energy = np.abs(np.fft.fft2(tile < count)) ** 2
        energy[0, 0] = 0
        result.append(float(energy[squared <= 4].sum() / energy.sum()))
    return result


def sweep(gl, native, scene):
    rows = []
    prior = 0
    for index in range(129):
        length = .2 + 1.2 * index / 128
        command = Control(Triplet(), Triplet(), 0, 0, length, .1, 5, 1.4, 1.7, 0, 1 / 60, 0)
        pose = Pose()
        frame = Frame()
        require(native.kpu_camera_step(scene, command, pose, frame) == 1, "empty camera failed")
        actual = render(gl, pose.length)
        require(actual & prior == prior, "regressed coverage")
        prior = actual
        fraction = max(0., min(1., (length - .42) / .73))
        alpha = (3. - 2. * fraction) * fraction ** 2
        require(abs(alpha - frame.opacity) < 1.e-14, "wrong smoothstep")
        rows.append(dict(length=length, alpha=alpha, cpu=frame.fade_mask, rendered=actual))
    return rows


def compile_shader(output):
    source = ROOT / "native_runtime_bridge/camera_director/self_fade.hlsl"
    command = ["dxc", "-T", "ps_6_0", "-E", "SelfFade", source]
    invoke(output, [*command, "-Fo", "fade.dxil"], "fade-dxil")
    invoke(output, [*command, "-spirv", "-Fo", "fade.spv"], "fade-spirv")
    cross = ["spirv-cross", "fade.spv", "--es", "--version", "310", "--output", "fade.frag"]
    invoke(output, cross, "fade-essl")
    invoke(output, ["glslangValidator", "-S", "frag", "fade.frag"], "fade-validation")
    return (output / "fade.frag").read_text(encoding="utf-8")


def run(native, output):
    fragment = compile_shader(output)
    ranks = (B * 64)()
    require(not native.kpu_camera_noise(ranks, 63), "short texture accepted")
    require(native.kpu_camera_noise(ranks, 64), "missing rank texture")
    require(sorted(ranks) == list(range(64)), "rank omission or duplicate")
    with Surface() as gl:
        version = gl.glGetString(0x1F02).decode("utf-8")
        renderer = gl.glGetString(0x1F01).decode("utf-8")
        pipeline(gl, fragment, ranks)
        room = native.kpu_camera_create(geometry({}))
        require(room, "empty camera unavailable")
        try:
            rows = sweep(gl, native, room)
        finally:
            native.kpu_camera_release(room)
    write(output / "fade.json", rows)
    return dict(
        renderer=renderer, api=version, frames=len(rows), comparisons=64 * len(rows),
        mismatches=sum((r["cpu"] ^ r["rendered"]).bit_count() for r in rows), low_band=spectral(ranks),
        essl_sha256=sha(output / "fade.frag"), dxil_sha256=sha(output / "fade.dxil"),
        source_sha256=sha(ROOT / "native_runtime_bridge/camera_director/self_fade.hlsl"),
        character_visibility=False, real_device=False,
    )
