"""【模块职责】用本机真实 EGL / GLES 3 浮点帧缓存执行着色器并读取所有像素。
【上游入口与下游输出】输入完全内存的32位候选帧和着色器字符串；回传浮点读回与CPU墙钟样本。
【线程模型与不变量】单线程在当前 Context 中同步执行；退出统一销毁 Context，不接受半精度替代。
【安全修改指南（供人类与轻量 AI 阅读）】若设备不是软件 GLES，不能将所得记录混作本测试产品环境。
"""

import ctypes as ct
import time

import numpy as np

POINTER = ct.c_void_p
INT = ct.c_int32
UINT = ct.c_uint32
FLOAT = ct.c_float

EGL_NONE = 0x3038
EGL_PBUFFER = 1
EGL_ES3 = 0x40
EGL_SURFACELESS = 0x31DD
GL_TEX = 0x0DE1
GL_TEX0 = 0x84C0
GL_RGBA32F = 0x8814
GL_RGBA = 0x1908
GL_FLOAT = 0x1406
GL_FBO = 0x8D40
GL_COLOR0 = 0x8CE0


def bind(library, name, result, kinds):
    action = getattr(library, name)
    action.argtypes = kinds
    action.restype = result
    return action


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


class Context:
    def __init__(self):
        egl = ct.CDLL("libEGL.so.1")
        self.egl = egl
        self.gl = ct.CDLL("libGLESv2.so.2")
        display_at = bind(egl, "eglGetPlatformDisplay", POINTER, [UINT, POINTER, POINTER])
        self.display = display_at(EGL_SURFACELESS, None, None)
        init = bind(egl, "eglInitialize", UINT, [POINTER, POINTER, POINTER])
        major, minor = INT(), INT()
        require(self.display and init(self.display, ct.byref(major), ct.byref(minor)), "No surfaceless EGL")
        api = bind(egl, "eglBindAPI", UINT, [UINT])
        require(api(0x30A0), "Cannot bind OpenGL ES")
        self.surface, self.context = self.open_context()

    def open_context(self):
        choose = bind(self.egl, "eglChooseConfig", UINT, [POINTER, POINTER, POINTER, INT, POINTER])
        req = (INT * 7)(0x3033, EGL_PBUFFER, 0x3040, EGL_ES3, 0x3024, 8, EGL_NONE)
        config, count = POINTER(), INT()
        require(choose(self.display, req, ct.byref(config), 1, ct.byref(count)) and count.value, "No GLES3 config")
        pbuffer = bind(self.egl, "eglCreatePbufferSurface", POINTER, [POINTER, POINTER, POINTER])
        surf = pbuffer(self.display, config, (INT * 5)(0x3057, 1, 0x3056, 1, EGL_NONE))
        make_context = bind(self.egl, "eglCreateContext", POINTER, [POINTER, POINTER, POINTER, POINTER])
        ctx = make_context(self.display, config, None, (INT * 3)(0x3098, 3, EGL_NONE))
        current = bind(self.egl, "eglMakeCurrent", UINT, [POINTER, POINTER, POINTER, POINTER])
        require(surf and ctx and current(self.display, surf, surf, ctx), "Failed to enter GLES context")
        get_info = bind(self.gl, "glGetString", ct.c_char_p, [UINT])
        self.renderer = get_info(0x1F01).decode()
        self.version = get_info(0x1F02).decode()
        extensions = get_info(0x1F03).decode().split()
        require("GL_EXT_color_buffer_float" in extensions, "RGBA32F render target unsupported")
        return surf, ctx

    def __enter__(self):
        return self

    def __exit__(self, *_):
        current = bind(self.egl, "eglMakeCurrent", UINT, [POINTER, POINTER, POINTER, POINTER])
        current(self.display, None, None, None)
        for func, value in (("eglDestroySurface", self.surface), ("eglDestroyContext", self.context)):
            bind(self.egl, func, UINT, [POINTER, POINTER])(self.display, value)
        bind(self.egl, "eglTerminate", UINT, [POINTER])(self.display)

    def method(self, name, result=None, *parameters):
        return bind(self.gl, name, result, list(parameters))

    def shader(self, kind, source):
        number = self.method("glCreateShader", UINT, UINT)(kind)
        raw = source.encode()
        blob = (ct.c_char_p * 1)(raw)
        self.method("glShaderSource", None, UINT, INT, POINTER, POINTER)(number, 1, blob, None)
        self.method("glCompileShader", None, UINT)(number)
        self.compile_check("Shader", number, 0x8B81)
        return number

    def compile_check(self, kind, number, property_code):
        result = INT()
        self.method("glGet" + kind + "iv", None, UINT, UINT, POINTER)(number, property_code, ct.byref(result))
        if not result.value:
            log = ct.create_string_buffer(8192)
            read_log = self.method("glGet" + kind + "InfoLog", None, UINT, INT, POINTER, POINTER)
            read_log(number, len(log), None, log)
            raise ValueError(log.value.decode(errors="replace"))

    def program(self, vertex, fragment):
        number = self.method("glCreateProgram", UINT)()
        attach = self.method("glAttachShader", None, UINT, UINT)
        for kind, source in ((0x8B31, vertex), (0x8B30, fragment)):
            shader = self.shader(kind, source)
            attach(number, shader)
            self.method("glDeleteShader", None, UINT)(shader)
        self.method("glLinkProgram", None, UINT)(number)
        self.compile_check("Program", number, 0x8B82)
        self.method("glUseProgram", None, UINT)(number)
        return number

    def texture(self, data, width, height, unit):
        number = UINT()
        self.method("glGenTextures", None, INT, POINTER)(1, ct.byref(number))
        self.method("glActiveTexture", None, UINT)(GL_TEX0 + unit)
        self.method("glBindTexture", None, UINT, UINT)(GL_TEX, number)
        tex_parameter = self.method("glTexParameteri", None, UINT, UINT, INT)
        for key in (0x2800, 0x2801):
            tex_parameter(GL_TEX, key, 0x2600)
        for key in (0x2802, 0x2803):
            tex_parameter(GL_TEX, key, 0x812F)
        pixels = None if data is None else data.ctypes.data
        put = self.method("glTexImage2D", None, UINT, INT, INT, INT, INT, INT, UINT, UINT, POINTER)
        put(GL_TEX, 0, GL_RGBA32F, width, height, 0, GL_RGBA, GL_FLOAT, pixels)
        return number.value

    def targets(self, count, width, height, first_unit):
        fbo = UINT()
        self.method("glGenFramebuffers", None, INT, POINTER)(1, ct.byref(fbo))
        self.method("glBindFramebuffer", None, UINT, UINT)(GL_FBO, fbo)
        attach = self.method("glFramebufferTexture2D", None, UINT, UINT, UINT, UINT, INT)
        textures = []
        for index in range(count):
            texture = self.texture(None, width, height, first_unit + index)
            textures.append(texture)
            attach(GL_FBO, GL_COLOR0 + index, GL_TEX, texture, 0)
        points = (UINT * count)(*[GL_COLOR0 + index for index in range(count)])
        self.method("glDrawBuffers", None, INT, POINTER)(count, points)
        status = self.method("glCheckFramebufferStatus", UINT, UINT)(GL_FBO)
        require(status == 0x8CD5, "Unusable full float framebuffer " + hex(status))
        return fbo, textures

    def read_color(self, attachment, width, height):
        result = np.zeros((height, width, 4), dtype="<f4")
        self.method("glReadBuffer", None, UINT)(GL_COLOR0 + attachment)
        read = self.method("glReadPixels", None, INT, INT, INT, INT, UINT, UINT, POINTER)
        read(0, 0, width, height, GL_RGBA, GL_FLOAT, result.ctypes.data)
        require(self.method("glGetError", UINT)() == 0, "GLES readback failed")
        return result

    def draw(self, vertex, fragment, textures, width, height, outputs, runs):
        program = self.program(vertex, fragment)
        uploads = []
        for unit, (name, data) in enumerate(textures.items()):
            source = np.ascontiguousarray(data, dtype="<f4")
            texture_id = self.texture(source, source.shape[1], source.shape[0], unit)
            uploads.append(texture_id)
            location = self.method("glGetUniformLocation", INT, UINT, ct.c_char_p)(program, name.encode())
            require(location >= 0, "Shader sampler not active: " + name)
            self.method("glUniform1i", None, INT, INT)(location, unit)
        fbo, targets = self.targets(outputs, width, height, len(textures))
        self.method("glViewport", None, INT, INT, INT, INT)(0, 0, width, height)
        triangles = self.method("glDrawArrays", None, UINT, INT, INT)
        finish = self.method("glFinish")
        timings = []
        for _ in range(runs):
            begin = time.perf_counter_ns()
            triangles(4, 0, 3)
            finish()
            timings.append(time.perf_counter_ns() - begin)
        layers = [self.read_color(index, width, height) for index in range(outputs)]
        self.retire(program, fbo, uploads + targets)
        return np.stack(layers, axis=2), timings

    def retire(self, program, fbo, textures):
        self.method("glUseProgram", None, UINT)(0)
        self.method("glBindFramebuffer", None, UINT, UINT)(GL_FBO, 0)
        self.method("glDeleteFramebuffers", None, INT, POINTER)(1, ct.byref(fbo))
        values = (UINT * len(textures))(*textures)
        self.method("glDeleteTextures", None, INT, POINTER)(len(textures), values)
        self.method("glDeleteProgram", None, UINT)(program)
