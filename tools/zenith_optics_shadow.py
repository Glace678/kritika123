"""【模块职责】在真实 RGBA32F GLES 遍历封闭深度场，验证 PCSS 接触硬化与纹素防游动。
【上游入口与下游输出】原创圆盘 blocker 与程序化接收点；只保存数值和原始性能样本。
【线程模型与不变量】手算无遮挡/近接触/远接触、阴影中心稳定和位移阈值，不用实机标签。
【安全修改指南（供人类与轻量 AI 阅读）】要另验真实光源、实机关卡级联及GPU耗时。
"""

import argparse
import json
import math
import os
from pathlib import Path
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zenith.optics.contracts import BASE, FAMILY_ES, VERTEX_ES, core
from zenith.optics.egl32 import Context
from zenith.optics.temporal_reference import rgba

SIZE = 128
TEXEL = 2 * 8 / SIZE
SOURCE = 1.0
BIAS = .001
SEARCH = 8.0
ANGLE = .356


def shader():
    text = """
#define int2 ivec2
uniform highp sampler2D rawDepth;
uniform highp sampler2D receivers;
layout(location=0) out vec4 physical;
layout(location=1) out vec4 lattice;
ivec2 depthSize() {return textureSize(rawDepth,0);}
float sampleLightDepth(vec2 coord) {
    ivec2 at=clamp(ivec2(floor(coord)),ivec2(0),depthSize()-1);
    return texelFetch(rawDepth,at,0).r;
}
"""
    font = """void main(){
        vec4 marker=texelFetch(receivers,ivec2(gl_FragCoord.xy),0);
        physical=contactShadow(marker.xy,marker.z,1.0,0.125,.001,8.0,.356);
        vec2 center = (marker.xy - vec2(64.0))*0.125;
        vec2 exact = snapCascade(center,8.0,128.0);
        vec2 delta = vec2(.49,-.49)*0.125;
        vec2 comparison = snapCascade(exact+delta,8.0,128.0);
        lattice=vec4(exact,length(exact-comparison),length(delta));
    }"""
    return "#version 300 es\n" + FAMILY_ES + text + core() + (BASE / "shadow_math.hlsl").read_text() + font


def samples():
    yi, xi=np.indices((SIZE, SIZE))
    blocked=(xi - 63.5)**2 + (yi - 63.5)**2<=12.0**2
    depths=np.where(blocked, 2.0, 10.0).astype("<f4")
    rows, cols=np.indices((8, 40))
    coords=np.stack((48.25 + .8 * cols, 62.5 + .18 * rows, 2. + .30 * rows, np.ones_like(rows)), axis=2)
    return depths, coords.astype("<f4")


def depth_at(z, x, y):
    col=max(0, min(SIZE - 1, math.floor(x)))
    row=max(0, min(SIZE - 1, math.floor(y)))
    return float(z[row, col])


def expected(depths, positions):
    output=[]
    circles=[(math.sqrt((i + .5) / 32) * math.cos(2.399963229728653 * i + ANGLE),
              math.sqrt((i + .5) / 32) * math.sin(2.399963229728653 * i + ANGLE)) for i in range(32)]
    for row in positions:
        facts=[]
        for x, y, receiver, _ in row:
            found=[depth_at(depths, x + SEARCH * a, y + SEARCH * b) for a, b in circles]
            blockers=[value for value in found if 0<value<receiver - BIAS]
            if not blockers:
                facts.append((1., 0., 0., 0.))
                continue
            block=sum(blockers) / len(blockers)
            radius=SOURCE * (receiver - block) / block
            scale=radius / TEXEL
            filter_z=[depth_at(depths, x + scale * a, y + scale * b) for a, b in circles]
            visible=sum(not 0<z<receiver - BIAS for z in filter_z) / 32
            facts.append((visible, radius, block, len(blockers)))
        output.append(facts)
    return np.asarray(output, dtype=float)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    options=cli.parse_args()
    os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    os.environ["LIBGL_ALWAYS_SOFTWARE"]="1"
    depths, markers=samples()
    with Context() as gl:
        actual, times=gl.draw(VERTEX_ES, shader(), {"rawDepth":rgba(depths), "receivers":markers}, 40, 8, 2, 40)
        device=gl.renderer
    results=actual[:, :, 0, :]
    anchored = np.floor((markers[:, :, :2] - 64) + .5) * TEXEL
    snap_error = float(np.max(np.abs(actual[:, :, 1, :2] - anchored)))
    swim = float(np.max(actual[:, :, 1, 2]))
    if snap_error != 0 or swim != 0 or not np.all(actual[:, :, 1, 3] > 0):
        raise ValueError("Subtexel camera drift did not respect the snapped light lattice")
    control=expected(depths, markers)
    maximum=float(np.max(np.abs(results - control)))
    if maximum > 1e-6:
        raise ValueError(f"PCSS CPU oracle mismatch {maximum}")
    if not np.all(results[0, :, 0]==1.0) or not np.any((results[:, :, 0] > 0) & (results[:, :, 0] < 1)):
        raise ValueError("Contact and penumbra fixtures did not discriminate")
    if not np.all(np.diff(results[1:, 20, 1])>0):
        raise ValueError("A farther receiver did not broaden the observed penumbra")
    proof={"pid":os.getpid(), "driver":device, "testedPixels":int(len(results.ravel()) // 4),
           "maxAbsoluteError":maximum, "receiverPenumbraMeters":results[:, 20, 1].tolist(),
           "snapMaxErrorWorldUnits":snap_error, "snappedSubTexelDrift":swim,
           "unsnappedSubTexelNegativeControl":float(np.max(actual[:, :, 1, 3])),
           "fractionalCoveragePixels":int(np.count_nonzero((results[:, :, 0]>0) & (results[:, :, 0]<1))),
           "rawEglWallNs":times, "scope":"software depth test; no game CSM or hardware"}
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(proof, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(proof["pid"], proof["maxAbsoluteError"], proof["receiverPenumbraMeters"])


if __name__=="__main__":
    main()
