# 【模块职责】验证相机 64 位秩图的边界位、浮点临界点、原点翻转和无损跨语言传递。
# 【上游入口与下游输出】使用实际 C 相机与两条 ES 片元入口，返回逐阈值差异及一万组随机位图的差分。
# 【线程模型与不变量】不在同一位置混用两种屏幕原点，不以单精度旧参数伪造新掩码。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留全关、全开、跨字、超双精度尾数、错字序及非法接口对照。
import ctypes as ct
import json
import random
import struct

from camera_fade import B, Surface, VERTEX, pipeline, program_link, render
from camera_oracle import require
from face_gl import ALL, ZERO, create_buffer, extend, state, words
from zenith_physics_camera import Control, Frame, Pose, Triplet, fade_binding, fade_target, geometry


def reject():
    trials = (None, False, {}, dict(height=8), dict(height=8, origin="guess"))
    for item in trials:
        try:
            fade_target(dict(self_fade=item))
        except ValueError:
            continue
        raise AssertionError("bad material accepted")
    negative = (0, -1, True, 2.25, 32769)
    for value in negative:
        try:
            fade_target(dict(self_fade=dict(height=value, origin="top-left")))
        except ValueError:
            continue
        raise AssertionError("invalid raster height")
    for value in (-1, True, 1 << 64, 1., "17"):
        try:
            fade_binding(value, (8, 0))
        except ValueError:
            continue
        raise AssertionError("invalid mask")
    return len(trials) + len(negative) + 5


def swap_rows(bits):
    return int.from_bytes(bits.to_bytes(8, "little"), "big")


def draw(gl, mask, bottom=0):
    # 以 binary64 解码 JSON 的读取方仍应能无损取得每个无符号字。
    payload = fade_binding(mask, (8, bottom))
    decoded = json.loads(json.dumps(payload), parse_int=float)
    payload["words"] = [int(word) for word in decoded["words"]]
    words(gl, payload)
    pixels = (B * 256)()
    gl.glClear(0x4000)
    gl.glDrawArrays(4, 0, 3)
    gl.glReadPixels(0, 0, 8, 8, 0x1908, 0x1401, pixels)
    require(gl.glGetError() == 0, "mask framebuffer")
    return sum(1 << k for k, value in enumerate(pixels[3::4]) if value)


def masks(gl, exact):
    extend(gl)
    program_link(gl, exact, VERTEX)
    name = state(gl, 0x8B8D)
    uniform = create_buffer(gl, 0x8A11, 16)
    gl.glBindBufferBase(0x8A11, 1, uniform)
    values = [ZERO, ALL]
    for bit in range(64):
        values.extend((1 << bit, ALL ^ (1 << bit)))
    for mask in values:
        require(draw(gl, mask) == mask and draw(gl, mask, 1) == swap_rows(mask), "mask edge")
    lost = 0
    for seed in range(10000):
        mask = random.Random(seed).getrandbits(64)
        target = swap_rows(mask) if seed % 2 else mask
        actual = draw(gl, mask, seed % 2)
        require(actual == target, "random binary mask drift")
        changed = draw(gl, mask ^ (1 << (seed % 64)), seed % 2)
        require((actual ^ changed).bit_count() == 1, "single bit not visible")
        lost += int(float(mask)) != mask
    return name, uniform, dict(
        edges=len(values) * 2, bits=[31, 32, 53, 63], seeds=10000, altered=10000, unsplit_loss=lost,
        errors=0, invalid=reject(),
    )


def lens(native, room, bits):
    length = struct.unpack("<d", struct.pack("<Q", bits))[0]
    control = Control(Triplet(), Triplet(), 0., 0., length, .1, 2., 1., 1., 0., 1 / 60, 0.)
    pose, frame = Pose(), Frame()
    require(native.kpu_camera_step(room, control, pose, frame) == 1, "threshold query")
    require(pose.length == length, "threshold was clipped")
    return length, frame.fade_mask


def transition(native, room, counter):
    low = struct.unpack("<Q", struct.pack("<d", .42))[0]
    high = struct.unpack("<Q", struct.pack("<d", 1.15))[0]
    while low + 1 < high:
        middle = (low + high) // 2
        _, bits = lens(native, room, middle)
        if bits.bit_count() <= counter:
            low = middle
        else:
            high = middle
    return lens(native, room, low), lens(native, room, high)


def thresholds(gl, native, scene, old, exact):
    mismatches = []
    for rank in range(64):
        below, above = transition(native, scene, rank)
        require((below[1] ^ above[1]).bit_count() == 1, "rank transition not unique")
        require(below[1].bit_count() == rank, "skipped rank")
        require(ct.c_float(below[0]).value == ct.c_float(above[0]).value, "float separation")
        wrong = 0
        for length, mask in (below, above):
            gl.glUseProgram(old[0])
            gl.glBindBuffer(0x8A11, old[1])
            previous = render(gl, length)
            wrong += (previous ^ mask).bit_count()
            gl.glUseProgram(exact[0])
            gl.glBindBuffer(0x8A11, exact[1])
            require(draw(gl, mask) == mask, "exact mask changed at opacity boundary")
        mismatches.append(dict(rank=rank, low=below[0].hex(), high=above[0].hex(), legacy_pixels=wrong))
    return mismatches


def verify(native, legacy, exact, ranks):
    with Surface() as gl:
        pipeline(gl, legacy, ranks)
        extend(gl)
        old = (state(gl, 0x8B8D), state(gl, 0x8A28))
        shader, uniform, summary = masks(gl, exact)
        scene = native.kpu_camera_create(geometry({}))
        require(scene, "mask scene")
        try:
            limits = thresholds(gl, native, scene, old, (shader, uniform))
        finally:
            native.kpu_camera_release(scene)
    summary.update(limits=limits, legacy_errors=sum(v["legacy_pixels"] for v in limits))
    return summary
