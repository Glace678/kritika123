"""【模块职责】由同一 HLSL 光学算术源生成 GLES 3.0 像素路径；不依赖 NumPy 或显示设备。
【上游入口与下游输出】数值基准直接导入，空目录重编用命令行输出同一份 GLSL 顶点或片段源码。
【线程模型与不变量】只读相邻源码；落盘仅允许新文件，禁止用 ES 3.1 计算着色器代替 ES 3.0 片段。
【安全修改指南（供人类与轻量 AI 阅读）】改动后同时重跑驱动像素对照、ES 链接及原型跨平台核验。
"""
import argparse
from pathlib import Path

BASE = Path(__file__).resolve().parent
VERTEX_ES = """#version 300 es
void main() {
  vec2 corners[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
  gl_Position = vec4(corners[gl_VertexID], 0.0, 1.0);
}
"""
FAMILY_ES = """precision highp float;
precision highp int;
#define float2 vec2
#define float3 vec3
#define float4 vec4
#define int2 ivec2
#define uint2 uvec2
#define saturate(x) clamp((x), 0.0, 1.0)
#define lerp mix
#define frac fract
#define rsqrt inversesqrt
"""
PROBE_ES = """
uniform highp sampler2D centerInput;
uniform highp sampler2D historyInput;
uniform highp sampler2D extentInput;
uniform highp sampler2D tensorInput;
layout (location = 0) out vec4 limited;
layout (location = 1) out vec4 tangent;
void main() {
    ivec2 at = ivec2(gl_FragCoord.xy);
    vec3 center = texelFetch(centerInput, at, 0).xyz;
    vec3 history = texelFetch(historyInput, at, 0).xyz;
    vec3 bound = texelFetch(extentInput, at, 0).xyz;
    vec3 moments = texelFetch(tensorInput, at, 0).xyz;
    limited = centerRay(center, history, bound);
    tangent = tangentFrame(moments);
}
"""


def core():
    return (BASE / "optics_math.hlsl").read_text(encoding="utf8")


def fragment_es():
    return "#version 300 es\n" + FAMILY_ES + core() + PROBE_ES


def generate(stage):
    if stage == "vert":
        return VERTEX_ES
    if stage == "frag":
        return fragment_es()
    raise ValueError("stage must be vert or frag")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("vert", "frag"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    text = generate(args.stage)
    with args.output.open("x", encoding="utf-8", newline="\n") as target:
        target.write(text)


if __name__ == "__main__":
    main()
