# 【模块职责】验证两步排版、原样标签数值、字形几何、批次边界与实绘多通道距离场。
# 【上游入口与下游输出】camera_check 传入原生库，输出 10000 组 40 同点标签统计、冷样本和像素误差。
# 【线程模型与不变量】面积按所有无序框对的交叠之和除以所有框面积之和，重叠多次会被多计，不做裁剪。
# 【安全修改指南（供人类与轻量 AI 阅读）】禁止剔除小屏、裁剪高并发帧或事后过滤计时尖峰。
import ctypes as ct
import hashlib
import math
import random
import time

import numpy as np

from camera_fade import B, F, Surface, pipeline
from camera_oracle import require
from measure import timing
from verify import ROOT, invoke, lifetime_controls, sha, write
from zenith_physics_hud import Label, Pair, Sprite, Wide, configure

WIDTH = 352
HEIGHT = 48
BYTES = WIDTH * HEIGHT * 3
VERTEX = """#version 310 es
layout(location=0) out highp vec2 coords;
void main()
{
    coords = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(coords * 2.0 - 1.0, 0.0, 1.0);
}
"""
SCREENS = ((1280, 720), (1920, 1080), (1440, 900), (720, 1280), (2560, 1080))


def create(seed):
    rng = random.Random(seed)
    width, height = SCREENS[seed % len(SCREENS)]
    if seed % 7:
        anchor = Pair(rng.uniform(0., width), rng.uniform(0., height))
    else:
        anchor = Pair(rng.choice((0., width)), rng.choice((0., height)))
    values = (Label * 40)()
    for i in range(40):
        kind = i % 5 + 8 * (i % 4)
        size = Pair(rng.uniform(36., 94.), rng.uniform(19., 30.))
        values[i] = Label(anchor, anchor, size, 0., .8, 1., i + 41 * seed, kind)
    return width, height, values


def cold(native):
    configure(native)
    samples = []
    cpu = []
    trace = hashlib.sha256()
    for seed in range(1, 501):
        width, height, values = create(seed)
        for _ in range(2):
            begin = time.thread_time_ns()
            start = time.perf_counter_ns()
            code = native.kpu_hud_relax(values, 40, width, height)
            elapsed = time.perf_counter_ns() - start
            cpu.append(time.thread_time_ns() - begin)
            samples.append(elapsed)
            require(code == 1, "label frame failed")
            trace.update(bytes(values))
            for item in values:
                item.age += 1. / 60
    digest = trace.hexdigest()
    return dict(**timing(samples), sha256=digest, cpu=dict(**timing(cpu), sha256=digest))


def overlapped(active, width, height):
    data = np.frombuffer(active, dtype=np.float64).reshape((40, 12))
    centers = data[:, 2:4]
    extents = data[:, 4:6] * data[:, 8:9] * .5
    low = centers - extents
    high = centers + extents
    require(np.all(low >= -1.e-7) and np.all(high <= (width + 1.e-7, height + 1.e-7)), "outside screen")
    a, b = np.triu_indices(40, 1)
    intersection = np.maximum(0., np.minimum(high[a], high[b]) - np.maximum(low[a], low[b]))
    areas = intersection[:, 0] * intersection[:, 1]
    total = float((4. * extents[:, 0] * extents[:, 1]).sum())
    return float(areas.sum()) / total


def verify(active, seed, age):
    for index, label in enumerate(active):
        require(label.serial == index + 41 * seed and label.placed == 1, "identity change")
        expected = 1. + .55 * math.exp(-14. * age) * math.cos(28. * age)
        scale = expected if label.style & 16 else 1.
        require(abs(label.scale - scale) < 1.e-12, "unexpected shrink")
        if label.style & 16:
            require(label.outline == 0xFFC44FFF, "lost accent")
        require(label.top != label.bottom, "missing gradient")


def controls(native):
    lifetime_controls(native)
    width, height, active = create(1)
    saved = bytes(active)
    require(native.kpu_hud_relax(active, 40, 90., 35.) == -2, "impossible viewport accepted")
    require(bytes(active) == saved, "partial placement")
    active[39].serial = active[0].serial
    require(native.kpu_hud_relax(active, 40, width, height) == -1, "duplicate serial accepted")
    active[39].serial = 500
    active[39].style = 30
    require(native.kpu_hud_relax(active, 40, width, height) == -1, "invalid palette accepted")
    active[39].style = 24
    require(native.kpu_hud_relax(active, 40, width, height) == 1, "valid labels refused")
    output = (Sprite * 840)()
    values = (Wide * 40)(*(i ** 5 for i in range(40)))
    values[39] = 2**64 - 1
    require(native.kpu_hud_batch(active, values, 40, output, 1) == -2, "insufficient space")
    require(not any(bytes(output)), "partial batch on failure")
    count = native.kpu_hud_batch(active, values, 40, output, 840)
    cursor = 0
    for item, amount in zip(active, values, strict=True):
        digits = [int(c) for c in str(amount)]
        if item.style & 8:
            digits.insert(0, 10)
        for digit in digits:
            glyph = output[cursor]
            require(glyph.glyph == digit and glyph.serial == item.serial, "wrong glyph")
            require(glyph.uv[0] == (digit * 32 + .5) / WIDTH
                    and glyph.uv[2] == ((digit + 1) * 32 - .5) / WIDTH, "bad atlas coords")
            cursor += 1
    require(count == cursor, "batch overflow")
    return dict(negative_controls=4, glyphs=count, min_value=0, max_value=2**64 - 1)


def series(native, output, count=10000):
    configure(native)
    rows = []
    trace = hashlib.sha256()
    require(ct.sizeof(Label) == 96, "unexpected label stride")
    for seed in range(1, count + 1):
        width, height, active = create(seed)
        rates = []
        for tick in range(2):
            code = native.kpu_hud_relax(active, len(active), width, height)
            require(code == 1, "dropped label set")
            verify(active, seed, tick / 60.)
            rates.append(overlapped(active, width, height))
            trace.update(bytes(active))
            for label in active:
                label.age += 1. / 60.
        rows.append(dict(seed=seed, viewport=(width, height), first=rates[0], second=rates[1]))
    if output:
        write(output / "hud.json", rows)
    return dict(
        seeds=count, labels=count * 40, steps=2, sha256=trace.hexdigest(), controls=controls(native),
        worst_first=max(r["first"] for r in rows), worst_second=max(r["second"] for r in rows),
        failures=sum(r["second"] >= .03 for r in rows), same_point=True, overlap_metric="pair area / label area",
    )


def geometry_reference(atlas):
    # 以切平面不等式重算每个数字的中心覆盖，不读 C++ 轮廓点或掩码。
    digits = ("012345", "12", "01346", "01236", "1256", "02356", "023456", "012", "0123456", "012356", "789")
    endpoints = (
        (6, 5, 26, 5), (26, 6, 26, 23), (26, 25, 26, 42), (6, 43, 26, 43),
        (6, 25, 6, 42), (6, 6, 6, 23), (6, 24, 26, 24),
        (23, 4, 8, 24), (7, 24, 25, 24), (24, 24, 9, 44),
    )
    y, x = np.mgrid[0:48, 0:32] + .5
    shapes = []
    for a, b, c, d in endpoints:
        length = math.hypot(c - a, d - b)
        u = ((x - a) * (c - a) + (y - b) * (d - b)) / length
        v = ((y - b) * (c - a) - (x - a) * (d - b)) / length
        shapes.append(np.minimum(np.minimum(u, length - u), 2.2) - np.abs(v))
    tiles = [np.maximum.reduce(tuple(shapes[int(n)] for n in indices)) for indices in digits]
    coverage = np.concatenate(tiles, axis=1)
    binary = np.median(atlas, axis=2) >= 128.
    exact = np.sign(coverage) > 0
    stable = np.abs(coverage) > 1.e-7
    require(np.array_equal(binary[stable], exact[stable]), "wrong glyph interiors")
    colors = np.count_nonzero((atlas[:, :, 0] != atlas[:, :, 1]) | (atlas[:, :, 1] != atlas[:, :, 2]))
    require(colors > 0, "single channel texture")
    return dict(
        stable=int(stable.sum()), edge=int((~stable).sum()), interiors=int(exact.sum()), colored=int(colors),
    )


def expected(atlas):
    middle = np.median(atlas, axis=2)
    distance = (middle / 255. - .5) * 8.
    dx = np.abs(distance[:, 1::2] - distance[:, ::2])
    dy = np.abs(distance[1::2, :] - distance[::2, :])
    footprint = np.clip(np.repeat(dx, 2, axis=1) + np.repeat(dy, 2, axis=0), .001, 2.5)
    body = np.clip(.5 + distance / footprint, 0., 1.)
    shape = np.clip(.5 + (distance + 1.4) / footprint, 0., 1.)
    weight = ((np.arange(HEIGHT) + .5) / HEIGHT)[:, None]
    outline = shape - body
    red = (1. - .8 * weight) * body + outline
    green = (1. - .4 * weight) * body + .5 * outline
    output = np.stack((red, green, body, shape), axis=-1)
    return np.rint(output * 255.)


def paint(gl, texture, fragment):
    pipeline(gl, fragment, texture, VERTEX, (WIDTH, HEIGHT), True)
    colors = (F * 12)(1, 1, 1, 1, .2, .6, 1, 1, 1, .5, 0, 1)
    gl.glBufferSubData(0x8A11, 0, 48, colors)
    gl.glClear(0x4000)
    gl.glDrawArrays(4, 0, 3)
    pixels = (B * (WIDTH * HEIGHT * 4))()
    gl.glReadPixels(0, 0, WIDTH, HEIGHT, 0x1908, 0x1401, pixels)
    require(gl.glGetError() == 0, "caption render failed")
    return np.frombuffer(bytes(pixels), np.uint8).reshape((HEIGHT, WIDTH, 4))


def raster(native, fragment):
    configure(native)
    texture = (B * BYTES)()
    require(native.kpu_hud_atlas(texture, BYTES - 1) == 0, "short texture accepted")
    require(native.kpu_hud_atlas(texture, BYTES) == 1, "atlas rejected")
    data = np.frombuffer(texture, np.uint8).reshape((HEIGHT, WIDTH, 3))
    shapes = geometry_reference(data)
    with Surface(WIDTH, HEIGHT) as gl:
        renderer = gl.glGetString(0x1F01).decode("utf-8")
        result = paint(gl, texture, fragment)
    difference = np.abs(result - expected(data))
    return dict(
        renderer=renderer, atlas_sha256=hashlib.sha256(bytes(texture)).hexdigest(),
        rendered_sha256=hashlib.sha256(result.tobytes()).hexdigest(), pixel_count=WIDTH * HEIGHT,
        max_channel_error=int(difference.max()), above_two=int((difference > 2).any(axis=2).sum()),
        geometry=shapes, hardware_tested=False, external_font=False,
    )


def shader(native, output):
    source = ROOT / "native_runtime_bridge/camera_director/caption_msdf.hlsl"
    command = ["dxc", "-T", "ps_6_0", "-E", "Caption", source]
    invoke(output, [*command, "-Fo", "hud.dxil"], "hud-dxil")
    invoke(output, [*command, "-spirv", "-Fo", "hud.spv"], "hud-spirv")
    cross = ["spirv-cross", "hud.spv", "--es", "--version", "310", "--output", "hud.frag"]
    invoke(output, cross, "hud-essl")
    invoke(output, ["glslangValidator", "-S", "frag", "hud.frag"], "hud-validation")
    result = raster(native, (output / "hud.frag").read_text(encoding="utf-8"))
    result.update(dxil_sha256=sha(output / "hud.dxil"), essl_sha256=sha(output / "hud.frag"))
    return result
