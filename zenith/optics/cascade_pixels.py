"""【模块职责】两级正交光图先逐帧生成深度，再供同一 HLSL PCSS 核心采样。
【上游入口与下游输出】仅渲染拥有版权的诊断形状与固定地面像素，不读取游戏资产。
【线程模型与不变量】每帧上传摄像机平移、重新生成深度图，并在同一个 GLES 上下文读回可见度。
【安全修改指南】快门固定接受点方便比较阴影漂移；此工具不代表 D3D9 或游戏相机集成。
"""
import ctypes as ct
import re
import numpy as np

from zenith.optics.egl32 import GL_FBO, INT, UINT, FLOAT
from zenith.optics.gles_pixels import BASE, FAMILY_ES, VERTEX_ES, core


MAP = 64
EDGE_WIDTH = 48
EDGE_HEIGHT = 5

COMMON = """
uniform vec2 cameraCenter;
vec2 snapCascade(vec2 lightCenter, float cascadeRadius, float textureWidth);
float texelFor(int lane) { return 0.125 * (1.0 + float(lane % 2)); }
vec2 centerFor(int lane) {
  float texel = texelFor(lane);
  return lane < 2 ? snapCascade(cameraCenter, 32.0 * texel, 64.0) : cameraCenter;
}
"""

BLOCKER = """
out vec4 shade;
void main() {
  int lane = int(gl_FragCoord.y) / 64;
  vec2 at = vec2(gl_FragCoord.x, mod(gl_FragCoord.y,64.0));
  vec2 world = centerFor(lane) + (at - vec2(32.0)) * texelFor(lane);
  // Closed-form orthographic intersection with an owned static blocker plane.
  vec2 shifted = world - vec2(0.018, -0.061);
  float depth = dot(shifted, shifted) <= 1.42 * 1.42 ? 2.0 : 10.0;
  shade = vec4(depth, 0.0, 0.0, 1.0);
}
"""

RECEIVER = """
uniform highp sampler2D rawDepth;
out vec4 shade;
int lane;
void main() {
  lane = int(gl_FragCoord.y) / 5;
  vec2 receiver = vec2((gl_FragCoord.x-24.0) * 0.125, (mod(gl_FragCoord.y,5.0)-2.5)*0.125);
  vec2 coordinate = vec2(32.0) + (receiver - centerFor(lane)) / texelFor(lane);
  float depth = lane % 2 == 0 ? 4.0 : 6.0;
  shade = contactShadow(coordinate, depth, 0.50, texelFor(lane), 0.001, 8.0, 0.356);
}
"""

SAMPLE = """
int lane;
float sampleLightDepth(vec2 coord) {
    ivec2 pos = clamp(ivec2(floor(coord)), ivec2(0), ivec2(63));
    return texelFetch(rawDepth, pos + ivec2(0,64*lane), 0).r;
}
"""


def extract_hlsl_function(source, name):
    pattern = re.compile(rf"(?m)^[ \t]*\w+[ \t]+{re.escape(name)}\s*\([^;{{}}]*\)\s*\{{")
    match = pattern.search(source)
    if match is None:
        raise ValueError(f"missing HLSL function: {name}")
    depth = 0
    for index in range(match.end() - 1, len(source)):
        char = source[index]
        depth += (char == "{") - (char == "}")
        if depth == 0:
            return source[match.start():index + 1] + "\n"
    raise ValueError(f"unterminated HLSL function: {name}")


def shaders():
    math_source = (BASE / "shadow_math.hlsl").read_text(encoding="utf8")
    header = "#version 300 es\n" + FAMILY_ES + core() + COMMON
    snap_only = extract_hlsl_function(math_source, "snapCascade")
    sampler = "uniform highp sampler2D rawDepth;\n"
    receiver_body = RECEIVER.replace(sampler, "").replace("int lane;\n", "")
    return header + snap_only + BLOCKER, header + sampler + SAMPLE + math_source + receiver_body


class Draw:
    def __init__(self, gl, fragment, width, height, out_unit):
        self.gl = gl
        self.program = gl.program(VERTEX_ES, fragment)
        try:
            self.camera = self.uniform("cameraCenter")
            self.buffer, self.textures = gl.targets(1, width, height, out_unit)
        except Exception:
            gl.method("glDeleteProgram", None, UINT)(self.program)
            raise
        self.width, self.height = width, height
        self.use = gl.method("glUseProgram", None, UINT)
        self.attach = gl.method("glBindFramebuffer", None, UINT, UINT)
        self.viewport = gl.method("glViewport", None, INT, INT, INT, INT)
        self.center = gl.method("glUniform2f", None, INT, FLOAT, FLOAT)
        self.triangles = gl.method("glDrawArrays", None, UINT, INT, INT)

    def uniform(self, name):
        location = self.gl.method("glGetUniformLocation", INT, UINT, ct.c_char_p)(self.program, name.encode())
        if location < 0:
            raise ValueError("inactive cascade shader uniform")
        return location

    def sample_from(self, texture, unit):
        self.use(self.program)
        self.gl.method("glActiveTexture", None, UINT)(0x84C0 + unit)
        self.gl.method("glBindTexture", None, UINT, UINT)(0x0DE1, texture)
        self.gl.method("glUniform1i", None, INT, INT)(self.uniform("rawDepth"), unit)

    def draw(self, location):
        self.use(self.program)
        self.attach(GL_FBO, self.buffer)
        self.viewport(0, 0, self.width, self.height)
        self.center(self.camera, *location)
        self.triangles(4, 0, 3)

    def read(self):
        return self.gl.read_color(0, self.width, self.height)

    def close(self):
        self.gl.retire(self.program, self.buffer, self.textures)


def path():
    ticks = np.arange(1000, dtype=np.float64)
    x = -.71 + 1.49 * ticks / 999
    y = .37 * np.sin(ticks * .013) - .06
    return np.column_stack((x, y)).astype("<f4")


def _read_depth_witness(shadow):
    depth_frame = shadow.read()[..., 0]
    if not np.isfinite(depth_frame).all():
        raise ValueError("non-finite cascade depth")
    return np.clip(depth_frame, 0.0, 255.0).reshape(4, MAP, MAP).astype("u1")


def _read_visibility_frame(shade):
    rgba = shade.read()
    if not np.isfinite(rgba).all():
        raise ValueError("non-finite cascade shade")
    values = rgba[..., 0].reshape(4, EDGE_HEIGHT, EDGE_WIDTH) * 32
    if not np.array_equal(values, np.rint(values)):
        raise ValueError("non-integer visibility")
    return values.astype("u1")


def render(gl, motion):
    blocker, receiver = shaders()
    shadow = None
    shade = None
    frames = []
    depth_witness = []
    try:
        shadow = Draw(gl, blocker, MAP, MAP * 4, 0)
        shade = Draw(gl, receiver, EDGE_WIDTH, EDGE_HEIGHT * 4, 1)
        shade.sample_from(shadow.textures[0], 0)
        for index, xy in enumerate(motion):
            shadow.draw(xy)
            if index in (0, 499, 999):
                depth_witness.append(_read_depth_witness(shadow))
            shade.draw(xy)
            frames.append(_read_visibility_frame(shade))
    finally:
        if shade is not None:
            shade.close()
        if shadow is not None:
            shadow.close()
    return np.asarray(frames), np.asarray(depth_witness)
