// 【模块职责】定义预览顶点与片元程序及固定 uniform 清单。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {DAYLIGHT_SHADER, DAYLIGHT_UNIFORMS} from '/zenith-daylight.js';
import {OKLAB_SHADER} from '/zenith-optics.js';
import {STUDIO_NEAR, STUDIO_ORBIT} from '/zenith-view-session.js';

const STUDIO_UNIFORMS = ['useStudio', 'studioOffset', 'studioFocal'];

const PREVIEW_UNIFORMS = ['rotation', 'meshShift', 'aspect', 'shell', 'applyDye',
  'dyes[0]', 'dyeSlot', 'dyeSlotTarget', 'authorTextureOn', 'authorTexture',
  ...STUDIO_UNIFORMS,
  ...DAYLIGHT_UNIFORMS];

const DUAL_SKIN_SHADER = `
layout(location=5) in vec3 restPoint;
layout(location=6) in vec3 restNormal;
layout(location=7) in vec4 skinWeight;
layout(location=8) in vec4 skinSlot;
uniform vec4 dqReal[16];
uniform vec4 dqDual[16];
out vec3 authoredSkinPoint;
vec3 dqRotate(vec3 point, vec4 orientation) {
  vec3 crossTwice = 2.0 * cross(orientation.xyz, point);
  return point + orientation.w * crossTwice + cross(orientation.xyz, crossTwice);
}
vec3 dqTranslation(vec4 orientation, vec4 shift) {
  return 2.0 * (orientation.w * shift.xyz - shift.w * orientation.xyz -
                cross(shift.xyz, orientation.xyz));
}
void authorSkin(out vec3 vertex, out vec3 normal) {
  vec4 strongest = dqReal[int(skinSlot.x)];
  vec4 real = vec4(0.0);
  vec4 dual = vec4(0.0);
  for (int i = 0; i < 4; ++i) {
    int slot = int(skinSlot[i]);
    vec4 bone = dqReal[slot];
    float coefficient = skinWeight[i];
    if (dot(strongest, bone) < 0.0) {
      coefficient = -coefficient;
    }
    real += coefficient * bone;
    dual += coefficient * dqDual[slot];
  }
  float inverse = inversesqrt(dot(real, real));
  real *= inverse;
  dual *= inverse;
  dual -= real * dot(real, dual);
  vertex = dqRotate(restPoint, real) + dqTranslation(real, dual);
  normal = normalize(dqRotate(restNormal, real));
  authoredSkinPoint = vertex;
}
`;

const GLSL_VERTEX = `#version 300 es
/* author gpu defines */
layout(location=0) in vec3 point;
layout(location=1) in vec3 shadeNormal;
layout(location=2) in vec2 outlineCode;
layout(location=3) in vec2 textureUV;
uniform vec3 rotation;
uniform float meshShift;
uniform bool useStudio;
uniform vec3 studioOffset;
uniform float studioFocal;
uniform float aspect;
uniform float shell;
out vec3 normalView;
out vec2 uvPreview;
vec3 octDirection(vec2 code) {
  float h = 1.0 - abs(code.x) - abs(code.y);
  vec2 signs = mix(vec2(-1.0), vec2(1.0), greaterThanEqual(code, vec2(0.0)));
  return normalize(vec3(code - max(-h, 0.0) * signs, h));
}
vec3 rotate(vec3 x) {
  float cs = cos(rotation.x);
  float sn = sin(rotation.x);
  vec3 yaw = vec3(cs*x.x+sn*x.z, x.y, cs*x.z-sn*x.x);
  cs = cos(rotation.y);
  sn = sin(rotation.y);
  vec3 pitch = vec3(yaw.x, cs*yaw.y-sn*yaw.z, cs*yaw.z+sn*yaw.y);
  cs = cos(rotation.z);
  sn = sin(rotation.z);
  return vec3(cs*pitch.x-sn*pitch.y, sn*pitch.x+cs*pitch.y, pitch.z);
}
vec4 perspectivePreview(vec3 vertex) {
  const float near = ${STUDIO_NEAR};
  const float far = 12.0;
  const float orbitRadius = ${STUDIO_ORBIT};
  float depth = orbitRadius - vertex.z;
  float focalScale = studioFocal / 18.0;
  float clipZ = (far + near) / (far - near) * depth - 2.0 * far * near / (far - near);
  return vec4(vertex.x * focalScale, vertex.y * focalScale * aspect, clipZ, depth);
}
#ifdef AUTHOR_GPU_DQS
${DUAL_SKIN_SHADER}
#endif
void main() {
  vec3 vertexPoint = point;
  vec3 vertexNormal = shadeNormal;
#ifdef AUTHOR_GPU_DQS
  authorSkin(vertexPoint, vertexNormal);
#endif
  vec3 pointWithShell = vertexPoint + shell * octDirection(outlineCode);
  normalView = rotate(vertexNormal);
  uvPreview = textureUV;
  if (useStudio) {
    gl_Position = perspectivePreview(rotate(pointWithShell - studioOffset));
  } else {
    vec3 vertex = rotate(pointWithShell);
    vertex.x += meshShift;
    gl_Position = vec4(vertex.x * 2.02 / aspect, vertex.y * 2.02, -vertex.z, 1.0);
  }
}
`;

const GLSL_FRAGMENT = `#version 300 es
precision highp float;
in vec3 normalView;
in vec2 uvPreview;
uniform float shell;
uniform bool authorTextureOn;
uniform sampler2D authorTexture;
out vec4 color;
${OKLAB_SHADER}
${DAYLIGHT_SHADER}
void main() {
  if (shell > 0.0) {
    color = vec4(0.029, 0.058, 0.078, 1.0);
    return;
  }
  vec3 normal = normalize(normalView);
  if (!gl_FrontFacing) {
    normal = -normal;
  }
  vec3 light = daylightLight(normalize(vec3(0.44, 0.69, 0.6)));
  float diffuse = clamp(dot(normal, light), 0.0, 1.0);
  float stepped = 0.20 + 0.37 * smoothstep(0.23, 0.27, diffuse);
  stepped += 0.33 * smoothstep(0.71, 0.75, diffuse);
  float rim = pow(1.0 - abs(normal.z), 4.0) * 0.12;
  vec3 neutral = vec3(0.37, 0.76, 0.82) * (stepped + rim);
  if (authorTextureOn) {
    neutral = texture(authorTexture, uvPreview).rgb * (stepped + rim);
  } else if (applyDye) {
    neutral = dyed(uvPreview.x, .53 + .47 * stepped + rim);
  }
  vec3 surface = daylightSurface(neutral, normal);
  if (dyeSlot) {
    surface = materialDye(surface, true);
  }
  color = vec4(surface, 1.0);
}
`;

export {GLSL_FRAGMENT, GLSL_VERTEX, PREVIEW_UNIFORMS};
