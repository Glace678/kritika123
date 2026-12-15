# 【模块职责】以真实深度缓冲分层绘制测试视口，检验角色消隐不会连带抠除前方标记和背板。
# 【上游入口与下游输出】接收相机 C 桥参数、授权表面和编译后的片元程序；内存读回，外部只记统计与摘要。
# 【线程模型与不变量】单 EGL 上下文，固定前后图层，按两种绘制顺序覆盖每帧；不上传或输出人物图像。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留奇数视口高度、上下原点验证和真实深度测试，不改用贴图模拟。
import ctypes as ct
import math

import numpy as np

from camera_fade import B, F, I, P, U, declare, pipeline, program_link
from camera_oracle import require
from zenith_physics_camera import fade_binding


VERTEX = """#version 310 es
layout(location=0) in highp vec4 point;
layout(location=1) in highp vec4 shade;
layout(location=0) out highp vec4 color;
void main()
{
    gl_Position = point;
    color = shade;
}
"""
SOLID = """#version 310 es
layout(location=0) in highp vec4 color;
layout(location=0) out highp vec4 pixel;
void main()
{
    pixel = color;
}
"""
WIDTH = 160
HEIGHT = 93
ZERO, ALL = 0, (1 << 64) - 1


def extend(gl):
    declare(gl, "glGetIntegerv", None, U, P)
    declare(gl, "glEnable", None, U)
    declare(gl, "glDepthFunc", None, U)
    declare(gl, "glVertexAttribPointer", None, U, I, U, B, I, P)
    declare(gl, "glEnableVertexAttribArray", None, U)
    declare(gl, "glDrawElements", None, U, I, U, P)


def state(gl, attribute):
    value = I()
    gl.glGetIntegerv(attribute, ct.byref(value))
    return value.value


def create_buffer(gl, where, length, data=None):
    result = U()
    gl.glGenBuffers(1, ct.byref(result))
    gl.glBindBuffer(where, result)
    gl.glBufferData(where, length, data, 0x88E8)
    require(gl.glGetError() == 0, "buffer allocation")
    return result.value


def words(gl, binding):
    require(binding["entry"] == "SelfFadeMask" and binding["binding"] == 1, "material slot")
    values = (U * 4)(*binding["words"])
    gl.glBufferSubData(0x8A11, 0, 16, values)


def planes(count):
    positions = np.ones((count + 8, 8), dtype=np.float32)
    quad = ((-1., -1.), (1., -1.), (1., 1.), (-1., 1.))
    positions[:4, :2] = quad
    positions[:4, 2] = .99999
    positions[:4, 4:] = (0., 1., 0., 1.)
    positions[4:8, :2] = np.asarray(quad) * (.0625, .35)
    positions[4:8, 2] = -1.
    positions[4:8, 4:] = (1., 0., 0., 1.)
    positions[8:, 4:] = (0., 0., 1., 1.)
    return positions


def clip_space(row, vertices):
    pose, image = row["pose"], row["image"]
    forward = np.array(image["forward"])
    yaw = pose["yaw"]
    right = np.array((math.cos(yaw), 0., -math.sin(yaw)))
    up = np.cross(forward, right)
    local = vertices - pose["eye"]
    depth = local @ forward
    tan_x = math.tan(.5 * image["fov_x"])
    x = (local @ right) / tan_x
    y = (local @ up) * (WIDTH / HEIGHT) / tan_x
    near, far = .01, 25.
    z = ((far + near) * depth - 2 * near * far) / (far - near)
    return np.column_stack((x, y, z, depth))


class Layers:
    def __init__(self, gl, legacy, exact, ranks, count, triangles):
        self.gl = gl
        extend(gl)
        self.depth_bits = state(gl, 0x0D56)
        require(self.depth_bits >= 24, "depth attachment missing")
        pipeline(gl, legacy, ranks, VERTEX)
        self.old = state(gl, 0x8B8D)
        self.old_buffer = state(gl, 0x8A28)
        program_link(gl, exact, VERTEX)
        self.ordered = state(gl, 0x8B8D)
        self.material = create_buffer(gl, 0x8A11, 16)
        gl.glBindBufferBase(0x8A11, 1, self.material)
        program_link(gl, SOLID, VERTEX)
        self.flat = state(gl, 0x8B8D)
        self.positions = planes(count)
        self.mesh(triangles)
        gl.glViewport(0, 0, WIDTH, HEIGHT)
        gl.glEnable(0x0B71)
        gl.glDepthFunc(0x0201)
        self.clear = self.raster(None)
        require(np.any(self.clear[:, :, 0]) and np.any(self.clear[:, :, 1]), "missing front or back")
        require(not np.any(self.clear[:, :, 2]), "unexpected subject")

    def mesh(self, faces):
        gl = self.gl
        quads = (0, 1, 2, 2, 3, 0, 4, 5, 6, 6, 7, 4)
        require(int(faces.max()) + 8 < 65536 and faces.min() >= 0, "invalid face ID")
        indices = np.concatenate((quads, faces.ravel() + 8)).astype(np.uint16)
        self.total = int(faces.size)
        self.elements = create_buffer(gl, 0x8893, indices.nbytes, indices.ctypes.data_as(P))
        vertices = self.positions
        self.buffer = create_buffer(gl, 0x8892, vertices.nbytes, vertices.ctypes.data_as(P))
        for slot in (0, 1):
            gl.glVertexAttribPointer(slot, 4, 0x1406, 0, 32, P(16 * slot))
            gl.glEnableVertexAttribArray(slot)
        require(gl.glGetError() == 0, "geometry rejected")

    def upload(self, row, points):
        self.positions[8:, :4] = clip_space(row, points)
        self.gl.glBufferSubData(0x8892, 0, self.positions.nbytes, self.positions.ctypes.data_as(P))
        self.gl.glBindBuffer(0x8A11, self.old_buffer)
        self.gl.glBufferSubData(0x8A11, 0, 4, ct.byref(F(row["pose"]["length"])))
        self.gl.glBindBuffer(0x8A11, self.material)
        words(self.gl, row["image"]["self_fade"])

    def raster(self, subject, reverse=False, global_mask=False):
        gl = self.gl
        gl.glClear(0x4100)
        for actor in (reverse, not reverse):
            if actor and subject is not None:
                gl.glUseProgram(subject)
                gl.glDrawElements(4, self.total, 0x1403, P(24))
            if not actor:
                gl.glUseProgram(self.ordered if global_mask else self.flat)
                gl.glDrawElements(4, 12, 0x1403, P(0))
        out = np.empty((HEIGHT, WIDTH, 4), dtype=np.uint8)
        gl.glReadPixels(0, 0, WIDTH, HEIGHT, 0x1908, 0x1401, out.ctypes.data_as(P))
        require(gl.glGetError() == 0, "layer draw error")
        return out


def screen(mask, height=HEIGHT, width=WIDTH, bottom_left=True):
    # 参考阵列按左上原点寻址，GLES 由底部起读回。
    rows = np.unpackbits(np.frombuffer(mask.to_bytes(8, "little"), np.uint8), bitorder="little")
    tile = rows.reshape(8, 8)
    data = tile[np.arange(height)[:, None] % 8, np.arange(width) % 8]
    return data[::-1] if bottom_left else data


def hamming(a, b):
    return int(np.sum(np.any(a != b, axis=2)))


def compare(pipeline, row, vertices, negative):
    pipeline.upload(row, vertices)
    raw = pipeline.raster(pipeline.flat)
    result = pipeline.raster(pipeline.ordered)
    reverse = pipeline.raster(pipeline.ordered, reverse=True)
    legacy = pipeline.raster(pipeline.old)
    mask = row["image"]["fade_mask"]
    expected = np.where(screen(mask)[:, :, None], raw, pipeline.clear)
    old_reference = np.where(screen(mask, bottom_left=False)[:, :, None], raw, pipeline.clear)
    affected = np.count_nonzero(raw[:, :, 2])
    visible = np.count_nonzero(result[:, :, 2])
    errors = dict(
        mask=hamming(expected, result), order=hamming(result, reverse),
        foreground=int(np.count_nonzero(result[:, :, 0] != pipeline.clear[:, :, 0])),
        legacy=hamming(old_reference, legacy), old_origin=hamming(expected, legacy),
        omitted=int(affected - visible), visible=int(visible), silhouette=int(affected),
    )
    if negative:
        wrong = pipeline.raster(pipeline.ordered, global_mask=True)
        errors["wrong_material"] = hamming(expected, wrong)
        words(pipeline.gl, fade_binding(mask, (HEIGHT, 0)))
        wrong = pipeline.raster(pipeline.ordered)
        errors["wrong_origin"] = hamming(expected, wrong)
    return errors
