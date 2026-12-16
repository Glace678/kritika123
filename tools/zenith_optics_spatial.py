"""【模块职责】在完整3840×2160原创动漫测试帧上验证实际两级空间着色器、PSNR、SSIM及反振铃。
【上游入口与下游输出】独立解析测试图、根本相同的帧坐标与 Keys 双三次；只保留指标，不保存图像。
【线程模型与不变量】逐冷进程只绑定一个CPU。使用真32位全帧附件，不将单机软件时延说成GPU预算。
【安全修改指南（供人类与轻量 AI 阅读）】保持720p和1080p两种完整分辨率，不挑胜例或隐藏失败。
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import sys

import numpy as np
from scipy.ndimage import gaussian_filter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.optics.contracts import BASE, FAMILY_ES, VERTEX_ES, core
from zenith.optics.egl32 import Context

WIDTH = 3840
HEIGHT = 2160
HALO = 5


def arc(t, span):
    return np.clip(.5 + t / span, 0, 1)


def mix(color, opacity, ink):
    return color + opacity[..., None] * (np.asarray(ink, dtype=np.float32) - color)


def draw_band(width, height, first, last):
    y, x=np.ogrid[first:last, 0:width]
    u=(x.astype(np.float32) + .5) / width
    v=(y.astype(np.float32) + .5) / height
    scale=np.float32(1.0 / height)
    color=np.empty((last - first, width, 3), dtype=np.float32)
    color[:, :, 0]=.17 + .20 * v
    color[:, :, 1]=.23 + .31 * v
    color[:, :, 2]=.44 + .36 * v
    d=np.sqrt(((u - .38) * 1.6)**2 + ((v - .46) * 1.1)**2)
    color=mix(color, arc(.255 - d, scale), [.055, .062, .087])
    color=mix(color, arc(.252 - d, scale), [.88, .62, .42])
    color=mix(color, arc(.19 - d, scale), [.94, .71, .53])
    iris=np.sqrt(((u - .34) * 1.8)**2 + ((v - .42) * 1.2)**2)
    color=mix(color, arc(.042 - iris, scale), [.047, .084, .18])
    color=mix(color, arc(.036 - iris, scale), [.24, .65, .61])
    color=mix(color, arc(.008 - iris, scale), [.98, .98, .89])
    for order, theta in enumerate((22.5, 37., 61.5, 82.0)):
        direction=math.radians(theta)
        tx=(u - .62) * math.sin(direction) - (v - .28) * math.cos(direction)
        width_of_ink=(1.25 + .65 * order) / HEIGHT
        opacity=arc(width_of_ink - np.abs(tx - .034 * order), scale) * (u > .5)
        color=mix(color, opacity, [.02, .04, .07])
    fold=np.abs((v - .68) + .06 * np.sin(10 * u))
    color=mix(color, arc(.003 - fold, scale), [.60, .17, .46])
    return color


def rgba(color):
    output=np.ones((*color.shape[:2], 4), dtype="<f4")
    output[:, :, :3]=color
    return output


def shaders(in_width, in_height):
    script = (BASE / "spatial_math.hlsl").read_text(encoding="utf-8")
    head = f"const ivec2 size = ivec2({in_width},{in_height});\n"
    declaration = """uniform highp sampler2D colors;
vec3 scenePixel(int2 point) {return texelFetch(colors, clamp(point,ivec2(0),size-1),0).rgb;}
out vec4 pixel;
"""
    body = "#version 300 es\n" + FAMILY_ES + "#define int2 ivec2\n"
    body += head + declaration + core() + script
    tensor = body + "void main(){pixel=vec4(gatherTensor(ivec2(gl_FragCoord.xy)),1.0);}"
    source = f"const vec2 ratio=vec2({in_width}.0/{WIDTH}.0,{in_height}.0/{HEIGHT}.0);"
    rewrite = """
uniform highp sampler2D moments;
void main() {
    vec2 at = gl_FragCoord.xy * ratio - 0.5;
    ivec2 neighbor = clamp(ivec2(floor(at+0.5)),ivec2(0),size-1);
    vec4 frame = tangentFrame(texelFetch(moments,neighbor,0).xyz);
    pixel = vec4(spatialResolve(at,frame),1.0);
}
"""
    return tensor, body + source + rewrite


def render(low, repeat):
    height, width=low.shape[:2]
    tensor_src, spatial_src=shaders(width, height)
    source=rgba(low)
    with Context() as context:
        moments, tensor_ns=context.draw(VERTEX_ES, tensor_src, {"colors":source}, width, height, 1, repeat)
        stage={"colors":source, "moments":moments[:, :, 0, :]}
        resolved, spatial_ns=context.draw(VERTEX_ES, spatial_src, stage, WIDTH, HEIGHT, 1, repeat)
        device=context.renderer
    return resolved[:, :, 0, :3], {"driver":device, "tensorWallNs":tensor_ns, "spatialWallNs":spatial_ns}


def keys(x):
    a=np.abs(x)
    return np.where(a<=1, 1.5 * a**3 - 2.5 * a * a + 1, np.where(a<2, -.5 * a**3 + 2.5 * a * a - 4 * a + 2, 0))


def axes(input_dimension, output_dimension):
    points=(np.arange(output_dimension) + .5) * input_dimension / output_dimension - .5
    first=np.floor(points).astype(int)
    coordinates=first[:, None] + np.arange(-1, 3)[None]
    weights=keys(points[:, None] - coordinates).astype(np.float32)
    indices=np.clip(coordinates, 0, input_dimension - 1)
    return first, indices, weights


def bicubic(low, y_tables, x_tables, first, last):
    _, rows, y_weights=y_tables
    _, cols, x_weights=x_tables
    target=np.zeros((last - first, WIDTH, 3), dtype=np.float32)
    for row in range(4):
        band=low[rows[first:last, row]]
        mass=y_weights[first:last, row, None, None]
        for col in range(4):
            target+=band[:, cols[:, col]] * mass * x_weights[None, :, col, None]
    return target


def limits(low, y, x, first, last):
    anchor_y=y[0][first:last]
    anchor_x=x[0]
    shape=(last - first, WIDTH, 3)
    lower=np.full(shape, np.inf, dtype=np.float32)
    upper=np.full(shape, -np.inf, dtype=np.float32)
    for row in range(-1, 3):
        for col in range(-1, 3):
            if row in (-1, 2) and col in (-1, 2):
                continue
            yy=np.clip(anchor_y + row, 0, len(low) - 1)
            xx=np.clip(anchor_x + col, 0, low.shape[1] - 1)
            values=low[yy[:, None], xx[None, :]]
            np.minimum(lower, values, out=lower)
            np.maximum(upper, values, out=upper)
    return lower, upper


def ssim_map(actual, expected):
    coeff=np.asarray([.2126, .7152, .0722], dtype=np.float32)
    left, right=actual @ coeff, expected @ coeff
    config={"sigma":1.5, "radius":HALO, "mode":"reflect"}
    a, b=gaussian_filter(left, **config), gaussian_filter(right, **config)
    av=gaussian_filter(left * left, **config) - a * a
    bv=gaussian_filter(right * right, **config) - b * b
    cross=gaussian_filter(left * right, **config) - a * b
    return ((2 * a * b + .0001) * (2 * cross + .0009)) / ((a * a + b * b + .0001) * (av + bv + .0009))


def assess(low, image):
    x=axes(low.shape[1], WIDTH)
    y=axes(low.shape[0], HEIGHT)
    collected={"actual":[0.0, 0.0], "bicubic":[0.0, 0.0], "limitError":0.0}
    for top in range(0, HEIGHT, 96):
        bottom=min(top + 96, HEIGHT)
        start=max(0, top - HALO)
        stop=min(HEIGHT, bottom + HALO)
        truth=draw_band(WIDTH, HEIGHT, start, stop)
        border=slice(top - start, bottom - start)
        candidate=bicubic(low, y, x, start, stop)
        for name, value in (("actual", image[start:stop]), ("bicubic", candidate)):
            error=value[border] - truth[border]
            collected[name][0]+=float(np.sum(error * error, dtype=np.float64))
            collected[name][1]+=float(np.sum(ssim_map(value, truth)[border], dtype=np.float64))
        lower, upper=limits(low, y, x, top, bottom)
        span=np.maximum(lower - image[top:bottom], image[top:bottom] - upper)
        collected["limitError"]=max(collected["limitError"], float(np.max(span)))
    count=WIDTH * HEIGHT
    final={"independentPixels":count, "antiRingingMaxViolation":collected["limitError"]}
    for name in ("actual", "bicubic"):
        squared_sum, ssim_sum=collected[name]
        mse=squared_sum / (3 * count)
        final[name]={"psnrDb":-10 * math.log10(mse), "ssimLuma":ssim_sum / count}
    return final


def study(width, height, repeats=2):
    source=draw_band(width, height, 0, height)
    image, runtime=render(source, repeats)
    if not np.isfinite(image).all():
        raise ValueError("Spatial stage produced nonfinite pixels")
    quality=assess(source, image)
    if quality["antiRingingMaxViolation"] > 3e-6:
        raise ValueError("GPU output exceeded the twelve-texel minmax envelope")
    # 只保存 RGB 字节摘要。纹理输入与读回结果分开绑定，不能用一次图像冒充多次着色。
    before = hashlib.sha256(source.astype("<f4", copy=False).tobytes(order="C")).hexdigest()
    after = hashlib.sha256(image.astype("<f4", copy=False).tobytes(order="C")).hexdigest()
    return {"input": [width, height], "output": [WIDTH, HEIGHT], "quality": quality, "software": runtime,
            "inputSha256": before, "outputSha256": after}


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--output", required=True, type=Path)
    args.add_argument("--repeats", type=int, choices=range(2, 17), default=2)
    args.add_argument("--temporal-plates", action="store_true")
    options=args.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"]="1"
    os.environ["LP_NUM_THREADS"]="1"
    results=[]
    for width, height in [(1280, 720), (1920, 1080)]:
        result=study(width, height, options.repeats)
        print(width, height, result["quality"], flush=True)
        results.append(result)
    time_probe = None
    if options.temporal_plates:
        from zenith_optics_temporal import run_plates
        time_probe = run_plates()
    resident=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    if resident>=1288490188:
        raise ValueError("Process peak exceeded memory budget")
    answer={"pid":os.getpid(), "actual":results, "rssPeakBytes":resident,
            "scope":"full 4K analytic frames, 12 taps only; no learned weights or native game"}
    if time_probe is not None:
        answer["timeProbe"] = time_probe
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(answer, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__=="__main__":
    main()
