/* 【模块职责】在 WebGL 重建 Oct16 外扩方向并显示真实网格，独立 2D 显示方向 SDF。
 * 【上游入口与下游输出】zenith.html 连接本地预览路由，只在本页内存持有源网格及加载结果。
 * 【线程模型与不变量】无外链、无资产写盘，旧异步响应不能覆盖新文件；内外边界以精确距离定义。
 * 【安全修改指南（供人类与轻量 AI 阅读）】修改顶点布局或光源插值后，跑离线浏览器真实上传及像素测试。
 */
'use strict';

import {compileProgram, linearColor, OKLAB_SHADER, previewPalette, ThinLens} from '/zenith-optics.js';
import {geometryLighting, OpticsLayer, readOpticsSources} from '/zenith-render.js';
import {PreviewFrameLoop, PreviewSparks} from '/zenith-frame-mpc.js';

import {projectedLodPixels, lodWithHysteresis} from '/zenith-lod-camera.js';
import {DemoMeshlets} from '/zenith-meshlet.js';
import {bindShadow} from '/zenith-shadow.js';
import {FacePass, prepareFace} from '/zenith-face-style.js';
import {daylight, DAYLIGHT_SHADER, DAYLIGHT_UNIFORMS} from '/zenith-daylight.js';

const byId = id => document.getElementById(id);
const STUDIO_ORBIT = 1.6;
const STUDIO_NEAR = .08;
const STUDIO_UNIFORMS = ['useStudio', 'studioOffset', 'studioFocal'];
const PREVIEW_UNIFORMS = ['rotation', 'meshShift', 'aspect', 'shell', 'applyDye',
  'dyes[0]', 'dyeSlot', 'dyeSlotTarget', 'authorTextureOn', 'authorTexture',
  ...STUDIO_UNIFORMS,
  ...DAYLIGHT_UNIFORMS];
const status = byId('status');
const metrics = byId('metrics');
const scope = byId('scope');
const state = {file: null, view: null, atlas: null, motion: null, generation: 0, scene: 'mesh',
  material: null, materialStatus: '未加载有机主许可的脸部材质。', dyeSlots: null};
let painter;
let dyeSelection = 0;
let clipPlayback = null;
let lodPlayback = null;
let demoMesh;
let shadows;
const photoMotions = new Map();
let photoEntries = [];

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

class AuthorGpuDqs {
  constructor(gl) {
    this.gl = gl;
    const vertex = GLSL_VERTEX.replace('/* author gpu defines */', '#define AUTHOR_GPU_DQS');
    this.program = compileProgram(gl, vertex, GLSL_FRAGMENT);
    const names = [...PREVIEW_UNIFORMS, 'dqReal[0]', 'dqDual[0]'];
    this.uniform = Object.fromEntries(names.map(name => [name, gl.getUniformLocation(this.program, name)]));
    this.buffers = Array.from({length: 4}, () => gl.createBuffer());
    this.mesh = null;
  }

  use(mesh) {
    const gl = this.gl;
    const skin = mesh.gpuAuthorSkin;
    if (this.mesh !== mesh) {
      this.upload(skin);
      this.mesh = mesh;
    }
    gl.useProgram(this.program);
    gl.uniform4fv(this.uniform['dqReal[0]'], new Float32Array(skin.real));
    gl.uniform4fv(this.uniform['dqDual[0]'], new Float32Array(skin.dual));
    return this.uniform;
  }

  upload(skin) {
    const gl = this.gl;
    const values = [skin.rest, skin.normals, skin.weights, skin.slots];
    for (let i = 0; i < values.length; i++) {
      const slot = 5 + i;
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buffers[i]);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(values[i]), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(slot);
      gl.vertexAttribPointer(slot, i < 2 ? 3 : 4, gl.FLOAT, false, 0, 0);
    }
  }

  release() {
    for (const [index, buffer] of this.buffers.entries()) {
      this.gl.disableVertexAttribArray(index + 5);
      this.gl.deleteBuffer(buffer);
    }
    this.gl.deleteProgram(this.program);
  }
}

class GeometryViewport {
  constructor(canvas, detached = false) {
    this.canvas = canvas;
    this.detached = detached;
    this.gl = canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
    if (!this.gl) {
      throw Error('此电脑的本机浏览器没有 WebGL2。距离场视图仍可用。');
    }
    const gl = this.gl;
    this.program = compileProgram(gl, GLSL_VERTEX, GLSL_FRAGMENT);
    this.lens = new ThinLens(gl, canvas.width, canvas.height);
    gl.useProgram(this.program);
    const locations = PREVIEW_UNIFORMS.map(name => [name, gl.getUniformLocation(this.program, name)]);
    this.uniform = Object.fromEntries(locations);
    this.authorTexture = null;
    this.pageSuspended = false;
    this.facePass = null;
    this.faceError = '';
    this.authorGpu = null;
    this.vao = gl.createVertexArray();
    this.buffers = Array.from({length: 5}, () => gl.createBuffer());
    this.count = 0;
    this.meshletBuffer = gl.createBuffer();
    this.meshlets = null;
    this.frameLoop = null;
    this.sparks = null;
    this.frameParticles = null;
    gl.bindVertexArray(this.vao);
    gl.enable(gl.DEPTH_TEST);
    gl.clearColor(.037, .073, .105, 1);
  }

  attribute(slot, values, size, kind, normalized) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffers[slot]);
    gl.bufferData(gl.ARRAY_BUFFER, values, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, size, kind, normalized, 0, 0);
  }

  upload(mesh) {
    const gl = this.gl;
    const positions = new Float32Array(mesh.positions);
    const indices = new Uint16Array(mesh.indices);
    this.optics?.resetHistory();
    this.renderedMesh = mesh;
    this.meshlets = mesh === demoMesh ? new DemoMeshlets(positions, indices) : null;
    if (!this.detached) {
      byId('meshlet').disabled = !this.meshlets || byId('studio-camera').checked;
    }
    this.attribute(0, positions, 3, gl.FLOAT, false);
    this.attribute(1, new Float32Array(mesh.normals), 3, gl.FLOAT, false);
    this.attribute(2, new Int16Array(mesh.oct), 2, gl.SHORT, true);
    this.attribute(3, new Float32Array(mesh.uv), 2, gl.FLOAT, false);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[4]);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
    this.count = mesh.indices.length;
    this.draw();
    this.frameLoop?.sync();
  }

  authorGpuRequested() {
    return !this.detached && Boolean(state.motion && this.renderedMesh?.gpuAuthorSkin) &&
      this.renderedMesh === state.view?.source && byId('author-gpu-dqs').checked;
  }

  authorGpuUniform() {
    this.canvas.dataset.authorSkin = 'cpu';
    if (!this.authorGpuRequested()) {
      this.authorGpu?.release();
      this.authorGpu = null;
      return null;
    }
    this.authorGpu ??= new AuthorGpuDqs(this.gl);
    const uniform = this.authorGpu.use(this.renderedMesh);
    this.canvas.dataset.authorSkin = 'gpu-dqs';
    return uniform;
  }

  legacyProgram(studio) {
    const gl = this.gl;
    gl.disableVertexAttribArray(4);
    this.canvas.dataset.faceLayer = 'off';
    try {
      const gpu = this.authorGpuUniform();
      if (gpu) {
        return gpu;
      }
    } catch (error) {
      byId('author-gpu-dqs').checked = false;
      this.authorGpuUniform();
      status.textContent = '本机 GPU 蒙皮无法启用；已恢复 CPU 姿势。';
    }
    const style = !studio && selectedFaceStyle(this.renderedMesh);
    if (style && !this.faceError) {
      try {
        if (!this.facePass) {
          this.facePass = new FacePass(gl, GLSL_VERTEX, GLSL_FRAGMENT, PREVIEW_UNIFORMS, style.binding.assets);
        }
        this.facePass.use(style.binding, style.layer);
        this.canvas.dataset.faceLayer = String(style.layer);
        return this.facePass.uniform;
      } catch (error) {
        if (this.detached) {
          throw error;
        }
        this.faceError = '本机可选脸部着色器无法建立。';
        byId('mesh-face').checked = false;
        updateFaceControls(this.renderedMesh, this.faceError);
      }
    }
    gl.useProgram(this.program);
    return this.uniform;
  }

  setAuthorTexture(bitmap) {
    const gl = this.gl;
    if (this.authorTexture) {
      gl.deleteTexture(this.authorTexture);
      this.authorTexture = null;
    }
    if (!bitmap) {
      return;
    }
    const image = gl.createTexture();
    gl.activeTexture(gl.TEXTURE5);
    gl.bindTexture(gl.TEXTURE_2D, image);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bitmap);
    gl.activeTexture(gl.TEXTURE0);
    if (gl.getError() !== gl.NO_ERROR) {
      gl.deleteTexture(image);
      throw Error('无法上传作者 LOD 纹理。');
    }
    this.authorTexture = image;
  }

  applyAuthorTexture(uniform) {
    const gl = this.gl;
    gl.uniform1i(uniform.authorTextureOn, Number(this.authorTexture !== null));
    gl.uniform1i(uniform.authorTexture, 5);
    if (this.authorTexture) {
      gl.activeTexture(gl.TEXTURE5);
      gl.bindTexture(gl.TEXTURE_2D, this.authorTexture);
      gl.activeTexture(gl.TEXTURE0);
    }
  }

  reclaimIdleOptics() {
    if (this.detached || !byId('optic-idle-reclaim').checked) {
      return false;
    }
    if (!this.pageSuspended && !document.hidden && state.scene === 'mesh') {
      return false;
    }
    if (this.optics) {
      this.optics.resetHistory();
      this.optics.releaseScene();
    }
    this.canvas.dataset.temporalHistory = 'off';
    byId('optic-report').value = '闲置光学附件已释放；回到三维视图时重建。';
    return true;
  }

  draw() {
    if (this.reclaimIdleOptics()) {
      return;
    }
    const profile = byId('optic-profile');
    const gpuSkin = this.authorGpuRequested();
    const studio = byId('studio-camera').checked;
    if (!this.detached) {
      profile.disabled = gpuSkin || studio || !this.opticSources || Boolean(this.authorTexture);
      byId('meshlet').disabled = studio || !this.meshlets;
      updateFaceControls(this.renderedMesh, this.faceError);
    }
    if (!gpuSkin && !this.authorTexture && !studio && profile.value !== 'legacy' && this.opticSources) {
      this.authorGpuUniform();
      this.canvas.dataset.faceLayer = 'off';
      this.drawOptics(profile.value);
      return;
    }
    if (!this.detached) {
      byId('optic-report').value = '关闭';
      if (this.authorTexture) {
        byId('optic-report').value = '作者纹理使用基础光照；未改变原光学预设。';
      }
      byId('dof').disabled = studio;
    }
    this.optics?.resetHistory();
    if (this.optics?.cap) {
      this.optics.releaseScene();
    }
    this.canvas.dataset.temporalHistory = 'off';
    this.canvas.dataset.opticsMode = 'legacy';
    const gl = this.gl;
    const width = this.canvas.width;
    const height = this.canvas.height;
    const depthOn = !studio && byId('dof').checked;
    this.lens.use(depthOn);
    const uniform = this.legacyProgram(studio);
    this.applyAuthorTexture(uniform);
    this.applyDye(uniform);
    this.applyDaylight(uniform);
    gl.viewport(0, 0, width, height);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniform1f(uniform.aspect, width / height);
    this.applyRotation(uniform);
    gl.uniform1f(uniform.meshShift, 0);
    this.applyStudio(uniform, studio);
    if (byId('outline').checked) {
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[4]);
      gl.enable(gl.CULL_FACE);
      gl.cullFace(gl.FRONT);
      gl.uniform1f(uniform.shell, .0055);
      gl.drawElements(gl.TRIANGLES, this.count, gl.UNSIGNED_SHORT, 0);
      gl.disable(gl.CULL_FACE);
    }
    gl.uniform1f(uniform.shell, 0);
    this.drawBody(uniform);
    if (depthOn) {
      this.lens.render(Number(byId('focus').value));
    }
  }

  drawOptics(profile) {
    try {
      this.renderOptics(profile);
    } catch (error) {
      byId('optic-profile').value = 'legacy';
      this.draw();
      byId('optic-report').value = error.message;
    }
  }

  configureOptics() {
    if (this.optics) {
      return;
    }
    const gl = this.gl;
    this.optics = new OpticsLayer(gl, this.opticSources);
    this.lightProgram = compileProgram(gl, GLSL_VERTEX, geometryLighting(this.opticSources));
    const names = PREVIEW_UNIFORMS;
    this.lightUniform = Object.fromEntries(names.map(name =>
      [name, gl.getUniformLocation(this.lightProgram, name)]));
  }

  renderOptics(profile) {
    this.configureOptics();
    const gl = this.gl;
    const width = this.canvas.width;
    const height = this.canvas.height;
    const lighting = profile === 'cel' || profile === 'combined';
    const spatial = profile === 'spatial' || profile === 'combined';
    let scale = spatial ? Number(byId('optic-scale').value) : 1;
    const plan = this.adaptivePlan(spatial);
    if (plan) {
      scale = Math.min(scale, plan.scale);
    }
    const limit = this.detached ? 0 : Number(byId('optic-target-budget').value) * 1048576;
    const dimensions = this.optics.begin(width, height, scale, limit);
    scale = Math.min(scale, dimensions[0] / width, dimensions[1] / height);
    this.drawToBuffer(lighting, width / height);
    this.frameParticles = null;
    if (plan) {
      if (plan.sparks) {
        this.frameParticles = this.drawSparks(plan, scale);
      } else {
        this.frameParticles = {near: 0, far: 0};
      }
      this.frameParticles.actualScale = scale;
    }
    const history = this.historyKey(profile, width, height, spatial && (!plan || !plan.sparks));
    const horizon = !this.detached && byId('optic-horizon').checked &&
      this.renderedMesh?.sourceSha256 && !this.renderedMesh.skinnedSource && !state.motion &&
      !byId('outline').checked && !(plan && plan.sparks);
    this.canvas.dataset.temporalHistory = this.optics.display(width, height, spatial, lighting, history, horizon);
    byId('dof').disabled = true;
    const text = dimensions.join('×') + ' → ' + width + '×' + height + ' · ' + this.optics.sceneFormat;
    const status = limit ? ' · ' + this.optics.nominalBytes() + ' / ' + limit + ' B 名义附件' : '';
    byId('optic-report').value = text + status;
    this.canvas.dataset.opticsMode = profile;
  }

  previewShift() {
    if (this.detached || !byId('optic-shift-mode').checked || !this.renderedMesh?.sourceSha256 ||
        this.renderedMesh.skinnedSource || state.motion || byId('outline').checked || state.dyeSlots ||
        byId('frame-mpc').checked && !this.sharedHistory()) {
      return 0;
    }
    return Math.fround(Number(byId('optic-shift').value));
  }

  sharedHistory() {
    return byId('frame-history-combine').checked && byId('optic-temporal').checked;
  }

  historyKey(profile, width, height, stable) {
    if (this.detached || !stable || state.motion || !byId('optic-temporal').checked ||
        byId('frame-mpc').checked && !this.sharedHistory()) {
      return null;
    }
    if (byId('frame-mpc').checked && (!this.renderedMesh?.sourceSha256 || this.renderedMesh.skinnedSource ||
        state.motion || byId('outline').checked)) {
      return null;
    }
    const angles = ['rotation', 'tilt', 'roll'];
    const inputs = ['outline', 'meshlet', 'dye', 'dye1', 'dye2', 'dye3',
      'dye-transport', 'target1', 'target2', 'target3', 'daylight', 'day-minute',
      'photo-key', 'photo-rim', 'photo-catch'];
    const translation = byId('optic-shift-mode').checked;
    const orbit = byId('optic-orbit').checked || translation;
    inputs.push('optic-shift-mode');
    if (orbit && state.dyeSlots) {
      return null;
    }
    if (!orbit) {
      inputs.unshift(...angles);
    }
    const values = inputs.map(id => [byId(id).value, byId(id).checked]);
    const slots = state.dyeSlots;
    let dye = null;
    if (slotsMatchMesh(slots, this.renderedMesh)) {
      dye = [slots.mesh.sourceSha256, slots.sidecar, byId('slot-dye-active').checked, slots.colors];
    }
    const signature = JSON.stringify([profile, width, height, values, dye]);
    if (!orbit) {
      return signature;
    }
    if (!this.renderedMesh?.sourceSha256 || this.renderedMesh.skinnedSource || state.motion ||
        byId('outline').checked) {
      return null;
    }
    return {signature, translation, shift: this.previewShift(), rotation: this.rotationAngles(),
      aspect: width / height};
  }

  adaptivePlan(spatial) {
    if (spatial && !this.detached && frameControls(this)) {
      return this.frameLoop?.plan;
    }
    return null;
  }

  drawSparks(plan, scale) {
    const gl = this.gl;
    try {
      this.sparks ??= new PreviewSparks(gl, compileProgram);
      return this.sparks.draw(plan.seconds, scale, plan.density, ...this.optics.size);
    } finally {
      gl.bindVertexArray(this.vao);
    }
  }

  drawToBuffer(lighting, aspect) {
    const gl = this.gl;
    const uniform = lighting ? this.lightUniform : this.uniform;
    gl.disableVertexAttribArray(4);
    gl.useProgram(lighting ? this.lightProgram : this.program);
    this.applyDye(uniform);
    this.applyDaylight(uniform);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.uniform1f(uniform.aspect, aspect);
    this.applyRotation(uniform);
    gl.uniform1f(uniform.meshShift, this.previewShift());
    this.applyStudio(uniform, false);
    if (byId('outline').checked) {
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[4]);
      gl.enable(gl.CULL_FACE);
      gl.cullFace(gl.FRONT);
      gl.uniform1f(uniform.shell, .0055);
      gl.drawElements(gl.TRIANGLES, this.count, gl.UNSIGNED_SHORT, 0);
      gl.disable(gl.CULL_FACE);
    }
    gl.uniform1f(uniform.shell, 0);
    this.drawBody(uniform);
  }

  drawBody(uniform) {
    const gl = this.gl;
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[4]);
    let count = this.count;
    this.canvas.dataset.meshletSkipped = '0';
    if (this.drawLodDye(uniform) || this.drawSlotDye(uniform)) {
      return;
    }
    const culling = this.meshlets && !byId('studio-camera').checked;
    const mode = culling ? byId('meshlet').value : 'both';
    if (mode !== 'both') {
      gl.enable(gl.CULL_FACE);
      gl.cullFace(gl.BACK);
    }
    if (mode === 'cone') {
      const radians = Math.PI / 180;
      const {indices, skipped} = this.meshlets.visible(Number(byId('rotation').value) * radians,
        Number(byId('tilt').value) * radians);
      this.canvas.dataset.meshletSkipped = String(skipped);
      this.canvas.dataset.meshletTotal = String(this.meshlets.clusters.length);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.meshletBuffer);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STREAM_DRAW);
      count = indices.length;
    }
    gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_SHORT, 0);
    if (mode !== 'both') {
      gl.disable(gl.CULL_FACE);
    }
  }

  applyStudio(uniform, enabled) {
    const gl = this.gl;
    gl.uniform1i(uniform.useStudio, Number(enabled));
    const report = byId('studio-report');
    if (!enabled) {
      if (!this.detached) {
        report.value = '关闭（原正交预览）';
      }
      return;
    }
    const {offset, focal} = studioCamera(this);
    gl.uniform3fv(uniform.studioOffset, offset);
    gl.uniform1f(uniform.studioFocal, focal);
    report.value = focal + ' mm · 构图模式（暂停预览景深、重建和网格簇剔除，原设置保留）';
  }

  rotationAngles() {
    const radians = Math.PI / 180;
    return ['rotation', 'tilt', 'roll'].map(key => Math.fround(Number(byId(key).value) * radians));
  }

  drawLodDye(uniform) {
    const spans = this.renderedMesh?.authorLodSpans;
    if (this.detached || !spans || !byId('author-lod-dye').checked ||
        !uniform.dyeSlot || !uniform.dyeSlotTarget) {
      return false;
    }
    const gl = this.gl;
    const picked = Number(byId('author-lod-dye-id').value);
    gl.uniform3fv(uniform.dyeSlotTarget, linearColor(byId('author-lod-dye-color').value));
    for (const {id, start, count} of spans) {
      gl.uniform1i(uniform.dyeSlot, Number(id === picked));
      gl.drawElements(gl.TRIANGLES, count * 3, gl.UNSIGNED_SHORT, start * 6);
    }
    gl.uniform1i(uniform.dyeSlot, 0);
    return true;
  }

  drawSlotDye(uniform) {
    const slots = state.dyeSlots;
    if (this.detached || !slotsMatchMesh(slots, this.renderedMesh) ||
        !byId('slot-dye-active').checked || byId('studio-camera').checked) {
      return false;
    }
    const gl = this.gl;
    if (!uniform.dyeSlot || !uniform.dyeSlotTarget) {
      return false;
    }
    for (const span of slots.spans) {
      const color = slots.colors[span.slot];
      gl.uniform1i(uniform.dyeSlot, Number(color !== null));
      if (color !== null) {
        gl.uniform3fv(uniform.dyeSlotTarget, linearColor(color));
      }
      gl.drawElements(gl.TRIANGLES, span.count * 3, gl.UNSIGNED_SHORT, span.start * 6);
    }
    gl.uniform1i(uniform.dyeSlot, 0);
    return true;
  }

  applyRotation(uniform) {
    this.gl.uniform3fv(uniform.rotation, this.rotationAngles());
  }

  applyDaylight(uniform) {
    const gl = this.gl;
    const report = byId('daylight-report');
    const lights = ['photo-key', 'photo-rim', 'photo-catch'].map(id => Number(byId(id).value) / 100);
    gl.uniform3fv(uniform.photoLights, lights);
    const enabled = byId('daylight').checked;
    gl.uniform1i(uniform.useDaylight, Number(enabled));
    if (!enabled) {
      gl.clearColor(.037, .073, .105, 1);
      if (!this.detached) {
        report.value = '关闭（原预览）';
      }
      return;
    }
    const minute = Number(byId('day-minute').value);
    const frame = daylight(minute);
    gl.uniform3fv(uniform.skyColor, frame.sky);
    gl.uniform3fv(uniform.sunDirection, frame.direction);
    gl.uniform3fv(uniform.sunColor, frame.sun);
    gl.uniform3fv(uniform.lampColor, frame.lamp);
    gl.clearColor(...frame.fog, 1);
    const hh = String(Math.floor(minute / 60)).padStart(2, '0');
    const mm = String(minute % 60).padStart(2, '0');
    if (!this.detached) {
      report.value = hh + ':' + mm + ' · 天顶 ' + frame.skyY.toFixed(2) + ' kcd/m² · 暖灯 ' +
        Math.round(100 * frame.lampWeight) + '%（' + frame.lampKelvin + ' K）';
    }
  }

  applyDye(uniform = this.uniform) {
    const active = byId('dye').checked;
    this.gl.uniform1i(uniform.applyDye, active ? 1 : 0);
    if (active) {
      const colors = ['dye1', 'dye2', 'dye3'].map(id => linearColor(byId(id).value));
      const amount = Number(byId('dye-transport').value) / 100;
      const target = ['target1', 'target2', 'target3'].map(id => linearColor(byId(id).value));
      this.gl.uniform3fv(uniform['dyes[0]'], previewPalette(colors, target, amount).flat());
    }
  }
}

async function fetchData(path, file) {
  const options = {cache: 'no-store'};
  if (file) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/octet-stream'};
    options.body = file;
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    const error = Error(data.error || '本机预览失败');
    error.motionGone = response.status === 404 && data.code === 'motion-gone';
    throw error;
  }
  return data;
}

function matchingFace(mesh) {
  const binding = state.material;
  const sourceVersion = byId('mesh-version').value === 'source';
  if (binding && binding.mesh === mesh && binding.pose === state.motion && sourceVersion) {
    return binding;
  }
  return null;
}

function faceMode() {
  return !byId('studio-camera').checked && byId('optic-profile').value === 'legacy';
}

function updateFaceControls(mesh, failure = '') {
  const binding = matchingFace(mesh);
  const ready = Boolean(binding) && faceMode() && !failure;
  const toggle = byId('mesh-face');
  toggle.disabled = !ready;
  byId('mesh-face-angle').disabled = !ready || !toggle.checked;
  let label = state.materialStatus;
  if (binding && !faceMode()) {
    label = '原预览模式下才启用脸部材质。';
  } else if (state.material && !binding) {
    label = '只支持获准的原始 LBS 网格。';
  }
  byId('mesh-face-report').value = failure || label;
}

function selectedFaceStyle(mesh) {
  const binding = matchingFace(mesh);
  if (!binding || !byId('mesh-face').checked || !faceMode()) {
    return null;
  }
  const layer = Number(byId('mesh-face-angle').value) / 15;
  if (!Number.isInteger(layer) || layer < 0 || layer >= 24) {
    throw RangeError('脸部光向超出范围。');
  }
  return {binding, layer};
}

function clearFaceForLoad() {
  state.material = null;
  state.materialStatus = '等待当前本机动作的脸部材质核验。';
  painter?.draw();
}

function setFaceForPose(binding, statusText) {
  state.material = binding;
  state.materialStatus = statusText;
  if (!binding) {
    byId('mesh-face').checked = false;
  }
  painter?.draw();
}

async function loadFaceForPose(data) {
  const generation = state.generation;
  try {
    const binding = await prepareFace(data);
    if (generation === state.generation && state.view === data) {
      if (binding) {
        setFaceForPose(binding, '本机授权脸部材质已核验 · 仅原创几何。');
      } else {
        setFaceForPose(null, '这段剪辑没有可用的本机脸部材质许可。');
      }
    }
  } catch (error) {
    if (generation === state.generation && state.view === data) {
      setFaceForPose(null, error.message);
    }
  }
}

function studioCamera(view) {
  const focal = Math.max(16, Math.min(135, Number(byId('studio-focal').value)));
  const offset = [Number(byId('studio-x').value), Number(byId('studio-y').value),
    -Number(byId('studio-z').value)].map(Math.fround);
  return {offset, focal, angles: view.rotationAngles(), orbit: STUDIO_ORBIT, near: STUDIO_NEAR};
}

function updateCameraLod() {
  const enabled = byId('author-lod-auto');
  const report = byId('author-lod-camera');
  const selection = byId('author-lod-level');
  if (!painter || !state.view?.lodBounds || !enabled.checked) {
    report.value = '';
    return false;
  }
  if (!byId('studio-camera').checked) {
    report.value = '正交预览保留当前档。';
    return false;
  }
  const {width, height} = painter.canvas;
  const bounds = activeLodPose()?.bounds ?? state.view.lodBounds;
  const pixels = projectedLodPixels(bounds, studioCamera(painter), width, height);
  const level = lodWithHysteresis(pixels, Number(selection.value));
  report.value = Number.isFinite(pixels) ? Math.round(pixels) + ' px · 最大投影边' : '近裁面 · 保留最高档';
  if (level === Number(selection.value)) {
    return false;
  }
  selection.value = String(level);
  renderMesh();
  return true;
}

function cameraChanged() {
  if (!updateCameraLod()) {
    painter?.draw();
  }
}

function activeLodPose() {
  const frame = Number(byId('author-lod-pose').value);
  return state.view?.lodPoses?.[frame];
}

function stopLodPlayback() {
  if (lodPlayback !== null) {
    cancelAnimationFrame(lodPlayback);
  }
  lodPlayback = null;
  byId('author-lod-play').textContent = '播放作者短动作';
}

function displayLodPose(control, index, milliseconds) {
  control.value = String(index);
  byId('author-lod-clock').value = milliseconds + ' ms';
  if (!updateCameraLod()) {
    renderMesh();
  }
}

function playLodOnce() {
  if (lodPlayback !== null) {
    stopLodPlayback();
    return;
  }
  const source = state.view;
  const times = source?.lodTimesMs;
  if (!times) {
    return;
  }
  const control = byId('author-lod-pose');
  let start = null;
  let index = -1;
  byId('author-lod-play').textContent = '停止';
  function advance(now) {
    if (state.view !== source || document.hidden) {
      stopLodPlayback();
      return;
    }
    start ??= now;
    const elapsed = now - start;
    let sample = index;
    while (sample + 1 < times.length && times[sample + 1] <= elapsed) {
      ++sample;
    }
    if (sample !== index) {
      index = sample;
      displayLodPose(control, index, times[index]);
    }
    if (index + 1 < times.length) {
      lodPlayback = requestAnimationFrame(advance);
    } else {
      stopLodPlayback();
    }
  }
  lodPlayback = requestAnimationFrame(advance);
}

function bindLodPoses(frames, times) {
  stopLodPlayback();
  byId('author-lod-clock').value = '';
  byId('author-lod-play').hidden = !times;
  const control = byId('author-lod-pose');
  control.replaceChildren(new Option('静止绑定姿态', -1));
  for (let i = 0; i < (frames?.length ?? 0); ++i) {
    control.add(new Option('作者动作 ' + (i + 1), i));
  }
  byId('author-lod-pose-label').hidden = !frames;
}

function renderMesh() {
  if (!state.view) {
    return;
  }
  const choice = byId('mesh-version').value;
  let mesh = state.view[choice] || state.view.source;
  if (state.view.lod) {
    const level = Number(byId('author-lod-level').value);
    mesh = state.view.lod[level];
    const pose = activeLodPose();
    if (pose) {
      mesh = {...mesh, ...pose.levels[level]};
    }
    if (state.view.lodSlots) {
      mesh = {...mesh, authorLodSpans: state.view.lodSlots.levels[level]};
    }
  }
  const gpu = byId('author-gpu-dqs');
  gpu.disabled = !mesh.gpuAuthorSkin;
  if (gpu.disabled) {
    gpu.checked = false;
  }
  if (painter) {
    painter.upload(mesh);
  }
  shadows?.mesh(mesh);
  metrics.value = mesh.name + ' · ' + mesh.vertices + ' 顶点 / ' + mesh.triangles + ' 面 · ' +
    mesh.outline.duplicates + ' 重合描边位置';
  scope.value = mesh.sourceSha256 ? 'FE126 · 仅本机几何' : '原创几何样例';
  if (state.view.lod) {
    scope.value = state.view.lodScope === 'bind-pose' ? '作者 LOD · 静止绑定姿态' : '作者静态 LOD';
    if (activeLodPose()) {
      scope.value = '作者 LOD · 自有刚体姿势 DQS';
    }
  }
}

function authoredSlotToken(mesh) {
  const motion = state.motion;
  return motion && mesh?.sourceSha256 && motion.authorDyeSource === mesh.sourceSha256
    ? motion.token : null;
}

function slotsMatchMesh(slots, mesh) {
  if (!slots || !mesh) {
    return false;
  }
  if (!slots.motionToken) {
    return !state.motion && slots.mesh === mesh;
  }
  return mesh === state.view?.source && authoredSlotToken(mesh) === slots.motionToken &&
    mesh.sourceSha256 === slots.mesh.sourceSha256 && mesh.triangles === slots.mesh.triangles;
}

function clearSlots() {
  dyeSelection++;
  state.dyeSlots = null;
  byId('slot-preset-file').value = '';
  for (const id of ['slot-preset-file', 'slot-preset-save', 'slot-preset-reset']) {
    byId(id).disabled = true;
  }
  byId('slot-dye-file').value = '';
  byId('slot-dye-active').checked = false;
  byId('slot-dye-active').disabled = true;
  byId('slot-dye-target').replaceChildren();
  byId('slot-dye-report').value = '未绑定作者材质槽';
}

function checkedSlots(data, mesh) {
  if (!mesh?.sourceSha256 || mesh.sourceSha256 !== data.meshSha256 || data.format !== 'zenith-author-slots-v1') {
    throw Error('材质槽与当前原始网格不匹配。');
  }
  if (!Array.isArray(data.slots) || data.slots.length < 2 || data.slots.length > 8 ||
      !Array.isArray(data.spans) || !data.spans.length || data.spans.length > 64) {
    throw Error('材质槽数量无效。');
  }
  if (new Set(data.slots).size !== data.slots.length ||
      data.slots.some(name => typeof name !== 'string' || !name.trim() || name.length > 48)) {
    throw Error('材质槽名称无效。');
  }
  let covered = 0;
  const used = new Set();
  for (const span of data.spans) {
    if (span.start !== covered || !Number.isSafeInteger(span.count) || span.count < 1 ||
        !Number.isSafeInteger(span.slot) || span.slot < 0 || span.slot >= data.slots.length) {
      throw Error('材质三角面区间不连续或无效。');
    }
    covered += span.count;
    used.add(span.slot);
  }
  if (covered !== mesh.triangles || used.size !== data.slots.length) {
    throw Error('材质槽未完整覆盖实际三角面。');
  }
  return {mesh, spans: data.spans};
}

async function loadSlots(event) {
  const file = event.target.files[0];
  const mesh = state.view?.source;
  const motionToken = authoredSlotToken(mesh);
  clearSlots();
  const selection = dyeSelection;
  if (!file) {
    painter?.draw();
    return;
  }
  try {
    if (file.size > 16384) {
      throw Error('材质槽文件过大。');
    }
    const bytes = await file.arrayBuffer();
    const data = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    const sidecar = Array.from(hash, value => value.toString(16).padStart(2, '0')).join('');
    if (selection !== dyeSelection) {
      return;
    }
    const current = state.view?.source;
    if (motionToken ? authoredSlotToken(current) !== motionToken : current !== mesh || state.motion) {
      throw Error('加载期间已切换网格或动作。');
    }
    state.dyeSlots = {...checkedSlots(data, mesh), motionToken, sidecar,
      colors: data.slots.map(() => null), version: 0};
    for (const id of ['slot-preset-file', 'slot-preset-save', 'slot-preset-reset']) {
      byId(id).disabled = false;
    }
    byId('slot-dye-target').replaceChildren(...data.slots.map((name, index) => new Option(name, index)));
    byId('slot-dye-active').disabled = false;
    byId('slot-dye-report').value = '已绑定 ' + data.slots.length + ' 个作者槽（仅原始网格）';
  } catch (error) {
    if (selection !== dyeSelection) {
      return;
    }
    byId('slot-dye-report').value = error.message;
  }
  painter?.optics?.resetHistory();
  painter?.draw();
}

function repaintSlots() {
  painter?.optics?.resetHistory();
  painter?.draw();
}

function showSlotColor(slots) {
  byId('slot-dye-color').value = slots.colors[Number(byId('slot-dye-target').value)] ?? '#ff00a0';
}

function changeSlot(id) {
  const slots = state.dyeSlots;
  if (!slots) {
    return;
  }
  slots.version++;
  if (id === 'slot-dye-target') {
    showSlotColor(slots);
  } else if (id === 'slot-dye-color' || byId('slot-dye-active').checked) {
    slots.colors[Number(byId('slot-dye-target').value)] = byId('slot-dye-color').value;
  }
  repaintSlots();
}

function saveSlotPreset() {
  const slots = state.dyeSlots;
  if (!slotsMatchMesh(slots, painter?.renderedMesh)) {
    return;
  }
  const body = JSON.stringify({schema: 'zenith-author-dye-preset-v1', mesh: slots.mesh.sourceSha256,
    sidecar: slots.sidecar, colors: slots.colors, active: byId('slot-dye-active').checked});
  const url = URL.createObjectURL(new Blob([body], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'zenith-author-dye.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function resetSlotPreset() {
  const slots = state.dyeSlots;
  if (!slots) {
    return;
  }
  slots.version++;
  slots.colors.fill(null);
  byId('slot-dye-active').checked = false;
  showSlotColor(slots);
  repaintSlots();
}

async function importSlotPreset(file) {
  const slots = state.dyeSlots;
  if (!file || !slots) {
    return;
  }
  const request = ++slots.version;
  try {
    if (!file.size || file.size > 4096) {
      throw Error('预设大小无效。');
    }
    const doc = JSON.parse(await file.text());
    if (slots !== state.dyeSlots || slots.version !== request) {
      return;
    }
    if (!slotsMatchMesh(slots, painter?.renderedMesh) || doc.schema !== 'zenith-author-dye-preset-v1' ||
        doc.mesh !== slots.mesh.sourceSha256 || doc.sidecar !== slots.sidecar || typeof doc.active !== 'boolean' ||
        !Array.isArray(doc.colors) || doc.colors.length !== slots.colors.length ||
        doc.colors.some(c => c !== null && (typeof c !== 'string' || !/^#[0-9a-f]{6}$/.test(c)))) {
      throw Error('预设与当前作者网格或槽文件不匹配。');
    }
    slots.colors = doc.colors;
    byId('slot-dye-active').checked = doc.active;
    showSlotColor(slots);
    byId('slot-dye-report').value = '已应用同源外观预设。';
    repaintSlots();
  } catch (error) {
    if (slots === state.dyeSlots && slots.version === request) {
      byId('slot-dye-report').value = error.message;
    }
  }
}

async function decodeLodTexture(descriptor) {
  if (!descriptor) {
    return null;
  }
  const raw = Uint8Array.from(atob(descriptor.png), item => item.charCodeAt(0));
  const bitmap = await createImageBitmap(new Blob([raw], {type: 'image/png'}));
  const [width, height] = descriptor.size;
  if (bitmap.width !== width || bitmap.height !== height) {
    bitmap.close();
    throw Error('作者 LOD 纹理的实际尺寸不符。');
  }
  return bitmap;
}

function bindLodSlotDye(slots) {
  byId('author-lod-slot-controls').hidden = !slots;
  byId('author-lod-dye').checked = false;
  const select = byId('author-lod-dye-id');
  select.replaceChildren();
  if (slots) {
    for (const id of slots.ids) {
      select.add(new Option('作者槽 ' + id, id));
    }
  }
}


function accepted(data, bitmap = null, meshVersion = 'refined') {
  painter?.setAuthorTexture(bitmap);
  state.view = data;
  bindLodPoses(data.lodPoses, data.lodTimesMs);
  bindLodSlotDye(data.lodSlots);
  byId('author-lod-control').hidden = !data.lod;
  byId('author-lod-level').value = '0';
  byId('author-lod-auto').checked = false;
  byId('author-lod-camera').value = '';
  byId('mesh-version').options[1].disabled = !data.refined;
  byId('mesh-version').value = data.refined ? meshVersion : 'source';
  renderMesh();
}

async function selectFile(event, lod = false) {
  stopClip();
  const file = event.target.files[0];
  if (!file) {
    return;
  }
  const generation = ++state.generation;
  clearSlots();
  clearFaceForLoad();
  state.file = null;
  state.motion = null;
  byId('motion-frame').disabled = true;
  byId('motion-play').disabled = true;
  byId('motion-method').disabled = true;
  byId('motion-clock').value = '尚未加载动作';
  byId('subdivide').disabled = true;
  status.textContent = '正在核验本机网格…';
  if (lod || state.view?.lod) {
    if (demoMesh) {
      accepted({source: demoMesh, refined: null});
    }
    byId('author-lod-control').hidden = true;
  }
  try {
    const data = await fetchData(lod ? '/zenith/author-lod' : '/zenith/inspect', file);
    const bitmap = await decodeLodTexture(data.lodTexture);
    if (generation === state.generation) {
      if (!lod) {
        state.file = file;
        byId('subdivide').disabled = false;
      }
      try {
        accepted(data, bitmap);
      } finally {
        bitmap?.close();
      }
      setFaceForPose(null, '普通几何未加载可定格的脸部动作。');
      status.textContent = '已读入原始三角、UV 与法线。未编辑源文件。';
    } else {
      bitmap?.close();
    }
  } catch (error) {
    if (generation === state.generation) {
      setFaceForPose(null, '未加载所选动作的脸部材质。');
      status.textContent = error.message + ' 上次预览未被覆盖。';
    }
  }
}

function bindMeshFiles() {
  byId('mesh-file').addEventListener('change', selectFile);
  byId('author-lod-file').addEventListener('change', event => selectFile(event, true));
  byId('author-lod-level').addEventListener('change', () => {
    byId('author-lod-auto').checked = false;
    byId('author-lod-camera').value = '';
    renderMesh();
  });
  for (const key of ['author-lod-dye', 'author-lod-dye-id', 'author-lod-dye-color']) {
    byId(key).addEventListener('input', () => painter?.draw());
  }
  byId('author-lod-auto').addEventListener('change', cameraChanged);
  byId('author-lod-pose').addEventListener('change', event => {
    stopLodPlayback();
    const frame = Number(event.target.value);
    byId('author-lod-clock').value = state.view?.lodTimesMs?.[frame] ?? '';
    if (!updateCameraLod()) {
      renderMesh();
    }
  });
  byId('author-lod-play').addEventListener('click', playLodOnce);
  window.addEventListener('pagehide', stopLodPlayback);
}

function stopClip() {
  if (clipPlayback) {
    clearTimeout(clipPlayback.timer);
    clipPlayback = null;
  }
  const control = byId('motion-play');
  control.textContent = '播放已验证动作';
  control.disabled = !state.motion || state.motion.frames < 2;
}

function releasedMotion(error, token) {
  if (!error.motionGone || state.motion?.token !== token) {
    return;
  }
  ++state.generation;
  state.motion = null;
  clearSlots();
  clearFaceForLoad();
  stopClip();
  byId('motion-frame').disabled = true;
  byId('motion-method').disabled = true;
  byId('motion-life-mode').disabled = true;
  byId('motion-clock').value = '动作已释放';
  if (demoMesh) {
    accepted({source: demoMesh, refined: null});
  }
}

function queueClip(play, delay) {
  if (clipPlayback === play) {
    play.timer = setTimeout(() => advanceClip(play), delay);
  }
}

async function advanceClip(play) {
  const current = state.motion;
  if (clipPlayback !== play || !current || current.token !== play.token ||
      current.method !== play.method || play.generation !== state.generation || document.hidden) {
    return;
  }
  const frame = (current.frame + 1) % current.frames;
  const started = performance.now();
  try {
    const data = await fetchData('/zenith/pose/' + current.token + '/' + frame + '/' + current.method);
    if (clipPlayback !== play || play.generation !== state.generation) {
      return;
    }
    if (data.motion.token !== play.token || data.motion.frame !== frame || data.motion.method !== play.method) {
      throw Error('动作帧不匹配。');
    }
    motionAccepted(data);
    queueClip(play, Math.max(0, play.interval - (performance.now() - started)));
  } catch (error) {
    if (clipPlayback === play) {
      releasedMotion(error, play.token);
      stopClip();
      status.textContent = error.message;
    }
  }
}

function toggleClip() {
  if (clipPlayback) {
    stopClip();
    return;
  }
  const current = state.motion;
  if (!current || current.frames < 2 || !Number.isFinite(current.fps) || current.fps <= 0) {
    return;
  }
  painter?.optics?.resetHistory();
  clipPlayback = {token: current.token, method: current.method, generation: state.generation,
    interval: 1000 / Math.min(30, current.fps), timer: null};
  byId('motion-play').textContent = '暂停';
  queueClip(clipPlayback, clipPlayback.interval);
}

function slotsMatchOnMotion(slots, mesh) {
  return Boolean(slots.motionToken && authoredSlotToken(mesh) === slots.motionToken &&
    mesh.sourceSha256 === slots.mesh.sourceSha256 && mesh.triangles === slots.mesh.triangles);
}

function motionAccepted(data) {
  const current = data.motion;
  state.motion = current;
  if (state.dyeSlots && !slotsMatchOnMotion(state.dyeSlots, data.source)) {
    clearSlots();
  }
  byId('motion-play').disabled = current.frames < 2;
  if (current.photoAction) {
    photoMotions.delete(current.photoAction);
    photoMotions.set(current.photoAction, current);
    if (photoMotions.size > 2) {
      photoMotions.delete(photoMotions.keys().next().value);
    }
  }
  updatePhotoActions();
  const frame = byId('motion-frame');
  frame.max = String(current.frames - 1);
  frame.value = String(current.frame);
  frame.disabled = false;
  const mode = byId('motion-method');
  mode.value = current.method;
  mode.disabled = current.faceOnly;
  byId('motion-life-mode').disabled = !current.authorLife;
  byId('motion-clock').value = (current.frame + 1) + ' / ' + current.frames + ' 帧 · ' +
    (current.frame / current.fps).toFixed(3) + ' 秒 · ' + current.method.toUpperCase() +
    (current.faceOnly ? ' · 仅原脸，不代表全身' : '');
  const previous = byId('mesh-version').value;
  accepted(data, null, previous);
  loadFaceForPose(data);
}

async function selectMotion(event, author = false) {
  stopClip();
  const file = event.target.files[0];
  if (!file) {
    return;
  }
  const generation = ++state.generation;
  clearSlots();
  clearFaceForLoad();
  state.motion = null;
  state.file = null;
  byId('subdivide').disabled = true;
  byId('motion-frame').disabled = true;
  byId('motion-play').disabled = true;
  byId('motion-method').disabled = true;
  status.textContent = '正在核对同代模型、骨骼、动画和机主来源描述…';
  try {
    const slot = byId('motion-slot').selectedIndex;
    const data = await fetchData('/zenith/motion/' + (author ? 'author-flat' : slot), file);
    if (generation === state.generation) {
      motionAccepted(data);
      status.textContent = data.scope;
      if (data.motionCache) {
        const cache = data.motionCache;
        status.textContent += ' · 会话数组 ' + cache.arrayBytes + ' / ' + cache.maxArrayBytes +
          ' B · ' + cache.sessions + ' 个';
      }
    }
  } catch (error) {
    if (generation === state.generation) {
      setFaceForPose(null, '未加载所选动作的脸部材质。');
      status.textContent = error.message + ' 上次预览未被覆盖。';
    }
  }
}

async function chooseRecovered() {
  stopClip();
  const generation = ++state.generation;
  clearSlots();
  clearFaceForLoad();
  state.motion = null;
  state.file = null;
  byId('subdivide').disabled = true;
  byId('motion-frame').disabled = true;
  byId('motion-play').disabled = true;
  byId('motion-method').disabled = true;
  status.textContent = '正在计算已授权的归档原始动作…';
  try {
    const data = await fetchData('/zenith/recovered');
    if (generation === state.generation) {
      motionAccepted(data);
      status.textContent = '已取授权归档的同代原网格与动作。没有复制原件。';
    }
  } catch (error) {
    if (generation === state.generation) {
      setFaceForPose(null, '未加载归档动作的脸部材质。');
      status.textContent = error.message;
    }
  }
}

async function chooseFrame() {
  stopClip();
  if (!state.motion) {
    return;
  }
  const generation = ++state.generation;
  clearFaceForLoad();
  const frame = byId('motion-frame').value;
  const token = state.motion.token;
  try {
    const mode = byId('motion-method').value;
    const data = await fetchData('/zenith/pose/' + token + '/' + frame + '/' + mode);
    if (generation === state.generation) {
      motionAccepted(data);
    }
  } catch (error) {
    if (generation === state.generation) {
      releasedMotion(error, token);
      setFaceForPose(null, '所选帧未通过脸部材质核验。');
      status.textContent = error.message;
    }
  }
}

async function refineFile() {
  if (!state.file) {
    return;
  }
  const generation = ++state.generation;
  clearFaceForLoad();
  const button = byId('subdivide');
  button.disabled = true;
  status.textContent = '正在做共边细分、保棱与双调和权重扩散…';
  try {
    const data = await fetchData('/zenith/refine', state.file);
    if (generation === state.generation) {
      accepted(data);
      const audit = data.audit;
      setFaceForPose(null, '重建几何不使用获准的原网格脸部材质。');
      status.textContent = '曲率细分已完成。实际保棱段：' + audit.measuredCreaseSegments + '。';
    }
  } catch (error) {
    if (generation === state.generation) {
      setFaceForPose(null, '原几何不绑定可定格脸部材质。');
      status.textContent = error.message + ' 原几何仍可查看。';
    }
  } finally {
    if (generation === state.generation) {
      button.disabled = false;
    }
  }
}

function unpack(value) {
  return Uint8Array.from(atob(value), character => character.charCodeAt(0));
}

async function switchScene(scene) {
  state.scene = scene;
  const active = scene === 'mesh';
  byId('mesh-tools').hidden = !active;
  byId('mesh-canvas').hidden = !active;
  byId('face-tools').hidden = active;
  byId('sdf-canvas').hidden = active;
  byId('mesh-tab').setAttribute('aria-pressed', active.toString());
  byId('face-tab').setAttribute('aria-pressed', (!active).toString());
  painter?.frameLoop?.sync();
  painter?.reclaimIdleOptics();
  if (active) {
    renderMesh();
    return;
  }
  try {
    if (!state.atlas) {
      const data = await fetchData('/zenith/face');
      data.inside = unpack(data.head);
      data.distance = new DataView(unpack(data.littleEndianFloat32).buffer);
      state.atlas = data;
    }
    if (state.scene === 'face') {
      drawFace();
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

function colorize(pixel, distance, softness, debug) {
  let blend = Math.max(0, Math.min(1, .5 + distance / (2 * softness)));
  blend = blend * blend * (3 - 2 * blend);
  if (debug) {
    pixel[0] = 35 + 220 * blend;
    pixel[1] = 120 + 90 * (1 - blend);
    pixel[2] = 230 - 102 * blend;
    return;
  }
  pixel[0] = 84 + 159 * blend;
  pixel[1] = 92 + 115 * blend;
  pixel[2] = 130 + 53 * blend;
}

function faceImage(context, data, angle, softness, debug) {
  const phase = ((angle + 360) % 360) * data.frames / 360;
  const first = Math.floor(phase);
  const factor = phase - first;
  const second = (first + 1) % data.frames;
  const size = data.width * data.height;
  const image = context.createImageData(data.width, data.height);
  for (let index = 0; index < size; index += 1) {
    const pixel = image.data.subarray(index * 4, index * 4 + 4);
    if (data.inside[index]) {
      const left = data.distance.getFloat32(4 * (first * size + index), true);
      const right = data.distance.getFloat32(4 * (second * size + index), true);
      colorize(pixel, left * (1 - factor) + right * factor, softness, debug);
      pixel[3] = 255;
    }
  }
  return image;
}

function drawFace() {
  if (!state.atlas) {
    return;
  }
  const data = state.atlas;
  const canvas = byId('sdf-canvas');
  const context = canvas.getContext('2d');
  const source = document.createElement('canvas');
  source.width = data.width;
  source.height = data.height;
  const angle = Number(byId('azimuth').value);
  const mixSize = Number(byId('softness').value);
  source.getContext('2d').putImageData(faceImage(context, data, angle, mixSize, byId('field').checked), 0, 0);
  context.fillStyle = '#0a1520';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = 'high';
  const side = Math.min(canvas.width, canvas.height) * .92;
  context.drawImage(source, (canvas.width - side) / 2, (canvas.height - side) / 2, side, side);
  metrics.value = angle + '° · ' + data.frames + ' 方向 · ' + data.width + '² 精确像素距离';
  scope.value = '原创示意 · 角度循环';
  status.textContent = '源掩码采用精确欧氏距离；过渡使用相邻方向插值。';
}

async function takeTemporalPhoto() {
  const motion = state.motion;
  const report = byId('temporal-report');
  const button = byId('temporal-take');
  if (!motion?.faceOnly) {
    report.value = '请先打开已授权原脸。';
    return;
  }
  button.disabled = true;
  try {
    const prior = byId('temporal-prior').value;
    const mode = byId('temporal-enabled').checked ? 'on' : 'off';
    const prefix = '/zenith/temporal-photo/';
    const request = prefix + [motion.token, motion.frame, prior, mode].join('/');
    const data = await fetchData(request);
    if (state.motion !== motion) {
      return;
    }
    const bytes = unpack(data.image);
    const image = await createImageBitmap(new Blob([bytes], {type: 'image/png'}));
    if (state.motion !== motion) {
      image.close();
      return;
    }
    const canvas = byId('temporal-picture');
    canvas.getContext('2d').drawImage(image, 0, 0);
    image.close();
    canvas.hidden = false;
    report.value = data.mode + ' · 历史像素 ' + data.historyPixels;
  } catch (error) {
    report.value = error.message;
  } finally {
    button.disabled = false;
  }
}

function shutterSelection() {
  const current = state.motion;
  if (!current) {
    return {demo: true};
  }
  if (Number(byId('motion-frame').value) !== current.frame || byId('motion-method').value !== current.method) {
    throw Error('请等待当前帧核验后再拍摄。');
  }
  return {token: current.token, frame: current.frame, method: current.method, version: byId('mesh-version').value};
}

// Synchronously draw the committed pose before any encoding or later UI event can observe it.
function styledFrame() {
  if (!state.motion || state.scene !== 'mesh' || !painter) {
    throw Error('先打开已核验的动作帧，并切回模型视图。');
  }
  if (byId('studio-camera').checked || byId('optic-profile').value !== 'legacy') {
    throw Error('有样式快照仅支持具备薄透镜景深的原预览模式。');
  }

  const selected = shutterSelection();
  const mesh = state.view[selected.version];
  if (!mesh || Number(byId('motion-frame').value) !== selected.frame
      || byId('motion-method').value !== selected.method) {
    throw Error('所选动作与几何尚未就绪。');
  }
  if (state.materialStatus.startsWith('等待') && byId('mesh-face').checked) {
    throw Error('等当前脸部材质通过核验再拍照。');
  }
  const canvas = document.createElement('canvas');
  canvas.width = 1920;
  canvas.height = 1080;
  const snapshot = new GeometryViewport(canvas, true);
  try {
    snapshot.upload(mesh);
    const copy = document.createElement('canvas');
    copy.width = canvas.width;
    copy.height = canvas.height;
    const pixels = copy.getContext('2d');
    if (!pixels) {
      throw Error('无法建立独立 PNG 像素缓冲。');
    }
    pixels.drawImage(canvas, 0, 0);
    return {copy, selected, layer: canvas.dataset.faceLayer};
  } finally {
    snapshot.gl.getExtension('WEBGL_lose_context')?.loseContext();
  }
}

function encodeStyledPng(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(value => {
      if (value) {
        resolve(value);
      } else {
        reject(Error('无法编码有样式的 PNG。'));
      }
    }, 'image/png');
  });
}

async function takeStyledFrame() {
  const button = byId('styled-take');
  const report = byId('styled-report');
  const download = byId('styled-download');
  button.disabled = true;
  try {
    const {copy, selected, layer} = styledFrame();
    let label = '授权帧 ' + (selected.frame + 1) + ' · ' + selected.method.toUpperCase();
    if (layer !== 'off') {
      label += ' · 脸部光向 ' + Number(layer) * 15 + '°';
    }
    report.value = '正在编码：' + label;
    const blob = await encodeStyledPng(copy);
    if (!download.hidden) {
      URL.revokeObjectURL(download.href);
    }
    download.href = URL.createObjectURL(blob);
    download.hidden = false;
    report.value = '已冻结 1920 × 1080：' + label;
  } catch (error) {
    report.value = error.message;
  } finally {
    button.disabled = false;
  }
}

function studioShot() {
  if (!byId('studio-camera').checked) {
    return null;
  }
  const ids = {focal: 'studio-focal', x: 'studio-x', y: 'studio-y', z: 'studio-z',
    yaw: 'rotation', pitch: 'tilt', roll: 'roll'};
  const fields = Object.entries(ids).map(([key, id]) => [key, Number(byId(id).value)]);
  return Object.fromEntries(fields);
}

async function shutterReply(path, request) {
  const response = await fetch(path, request);
  const data = await response.json();
  if (!response.ok) {
    throw Error(data.error || '诊断快门暂不可用。');
  }
  return data;
}

async function awaitShutter(id) {
  const path = '/zenith/shutter/' + id;
  for (let attempt = 0; attempt < 480; attempt += 1) {
    await new Promise(resolve => setTimeout(resolve, 500));
    const data = await shutterReply(path);
    if (data.state === 'ready') {
      return path + '/download';
    }
  }
  throw Error('等待诊断照超时。');
}

async function takeShutter() {
  const button = byId('shutter-take');
  const report = byId('shutter-report');
  const download = byId('shutter-download');
  button.disabled = true;
  download.hidden = true;
  try {
    const selection = shutterSelection();
    const camera = studioShot();
    if (camera) {
      selection.camera = camera;
    }
    if (byId('shutter-aperture').checked) {
      if (!camera) {
        throw Error('薄透镜取景必须启用透视构图。');
      }
      selection.aperture = {focus: Number(byId('shutter-focus').value),
        radius: Number(byId('shutter-radius').value)};
    }
    let label = '自有示范几何';
    if (!selection.demo) {
      label = '授权帧 ' + (selection.frame + 1) + ' · ' + selection.method.toUpperCase();
    }
    if (camera) {
      label += ' · 定格透视 ' + camera.focal + ' mm';
    }
    if (selection.aperture) {
      label += ' · 4 点薄透镜';
    }
    report.value = '正在后台生成：' + label;
    const request = {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(selection)};
    const started = await shutterReply('/zenith/shutter', request);
    download.href = await awaitShutter(started.id);
    download.hidden = false;
    report.value = '已生成 7680 × 4320：' + label + '。请下载。';
  } catch (error) {
    report.value = error.message;
  } finally {
    button.disabled = false;
  }
}

function updatePhotoActions() {
  const select = byId('photo-action');
  select.replaceChildren(new Option('选择已校验动作', ''));
  for (const item of photoEntries) {
    const option = new Option(item.label, item.id);
    option.disabled = !photoMotions.has(item.id);
    select.append(option);
  }
  select.disabled = !photoEntries.some(item => photoMotions.has(item.id));
  select.value = state.motion?.photoAction || '';
  byId('photo-action-report').value = photoEntries.length + ' 条动作 · ' + photoMotions.size + ' 条机主剪辑已绑定';
}

async function choosePhotoAction(event) {
  const action = event.target.value;
  const selected = photoMotions.get(action);
  if (!selected) {
    return;
  }
  const generation = ++state.generation;
  clearFaceForLoad();
  try {
    const data = await fetchData('/zenith/pose/' + selected.token + '/' + selected.frame + '/' + selected.method);
    if (generation === state.generation) {
      motionAccepted(data);
    }
  } catch (error) {
    if (generation === state.generation) {
      releasedMotion(error, selected.token);
      setFaceForPose(null, '所选动作未通过脸部材质核验。');
      photoMotions.delete(action);
      updatePhotoActions();
      byId('photo-action-report').value = error.message;
    }
  }
}

function daylightControls() {
  let timer;
  const setting = byId('daylight');
  const minute = byId('day-minute');
  const cycle = byId('day-cycle');
  const restart = () => {
    clearInterval(timer);
    minute.disabled = !setting.checked;
    cycle.disabled = !setting.checked;
    if (setting.checked && cycle.checked) {
      const start = performance.now();
      const first = Number(minute.value);
      timer = setInterval(() => {
        // Derive from elapsed time instead of losing minutes when the tab is suspended.
        minute.value = String((first + Math.floor((performance.now() - start) / 2000)) % 1440);
        if (state.scene === 'mesh') {
          painter?.draw();
        }
      }, 2000);
    }
    painter?.draw();
  };
  for (const node of [setting, minute, cycle]) {
    node.addEventListener('input', restart);
  }
}

function frameControls(view) {
  const mode = byId('optic-profile').value;
  const base = Number(byId('optic-scale').value);
  if (!byId('frame-mpc').checked || document.hidden || state.scene !== 'mesh' || byId('studio-camera').checked) {
    return null;
  }
  if (!view.count || !view.opticSources || (mode !== 'spatial' && mode !== 'combined') || base < .6) {
    return null;
  }
  const ceiling = Math.min(base, Number(byId('frame-thermal-cap').value));
  return {ceiling, budget: Number(byId('frame-budget').value), sparks: !view.sharedHistory(),
    allowFrameInterval: byId('frame-interval-fallback').checked};
}

function frameStatus(value) {
  const report = byId('frame-mpc-report');
  if (!value) {
    report.value = '关闭，或等待可用的空间重建与 ≥60% 手动比例。';
    return;
  }
  const ratio = Math.round(value.particles.actualScale * 100);
  const particles = '近 ' + value.particles.near + '／远 ' + value.particles.far;
  const source = value.source + '（GPU ' + value.gpuCount + ' 帧）';
  const cpu = 'CPU 提交 ' + value.cpu.toFixed(2) + ' ms';
  let interval = '';
  if (value.interval !== null) {
    interval = '，浏览器帧间隔 ' + value.interval.toFixed(2) + ' ms';
  }
  report.value = '3D ' + ratio + '%，' + particles + '，' + cpu + interval + '，时序 ' + value.frames + '/30，' + source;
}

function installFrameLoop(view) {
  view.frameLoop = new PreviewFrameLoop(view.gl, {
    options: () => frameControls(view),
    draw: () => {
      view.frameParticles = null;
      view.draw();
      return view.frameParticles;
    },
    report: frameStatus
  });
  const redraw = () => {
    view.frameLoop.sync();
    view.draw();
  };
  for (const key of ['frame-mpc', 'frame-budget', 'frame-thermal-cap', 'frame-interval-fallback',
    'optic-profile', 'optic-scale',
    'studio-camera', 'frame-history-combine', 'optic-temporal']) {
    byId(key).addEventListener('change', () => {
      view.optics?.resetHistory();
      redraw();
    });
  }
  document.addEventListener('visibilitychange', () => {
    view.optics?.resetHistory();
    view.frameLoop.sync();
    if (byId('optic-idle-reclaim').checked && !view.reclaimIdleOptics()) {
      view.draw();
    }
  });
  window.addEventListener('pagehide', () => {
    view.pageSuspended = true;
    view.frameLoop.stop();
    view.reclaimIdleOptics();
  });
  window.addEventListener('pageshow', () => {
    view.pageSuspended = false;
    if (byId('optic-idle-reclaim').checked && !view.reclaimIdleOptics()) {
      view.frameLoop.sync();
      view.draw();
    }
  });
  view.canvas.addEventListener('webglcontextlost', () => view.frameLoop.stop());
}

function bindAuthorMotionControls() {
  byId('motion-play').addEventListener('click', toggleClip);
  byId('author-gpu-dqs').addEventListener('change', () => painter?.draw());
}

function controls() {
  daylightControls();
  byId('photo-action').addEventListener('change', choosePhotoAction);
  for (const light of ['photo-key', 'photo-rim', 'photo-catch']) {
    byId(light).addEventListener('input', () => painter?.draw());
  }
  shadows = bindShadow();
  byId('shutter-take').addEventListener('click', takeShutter);
  byId('styled-take').addEventListener('click', takeStyledFrame);
  byId('temporal-take').addEventListener('click', takeTemporalPhoto);
  bindMeshFiles();
  byId('slot-dye-file').addEventListener('change', loadSlots);
  for (const id of ['slot-dye-active', 'slot-dye-target', 'slot-dye-color']) {
    byId(id).addEventListener('input', () => changeSlot(id));
  }
  byId('slot-preset-save').addEventListener('click', saveSlotPreset);
  byId('slot-preset-reset').addEventListener('click', resetSlotPreset);
  byId('slot-preset-file').addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    importSlotPreset(file);
  });
  byId('subdivide').addEventListener('click', refineFile);
  byId('motion-file').addEventListener('change', selectMotion);
  byId('motion-flat-file').addEventListener('change', event => selectMotion(event, true));
  byId('motion-frame').addEventListener('change', chooseFrame);
  byId('motion-method').addEventListener('change', chooseFrame);
  bindAuthorMotionControls();
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopClip();
    }
  });
  byId('recover-motion').addEventListener('click', chooseRecovered);
  byId('mesh-version').addEventListener('change', () => {
    if (state.dyeSlots?.motionToken && byId('mesh-version').value !== 'source') {
      clearSlots();
    }
    renderMesh();
  });
  byId('mesh-tab').addEventListener('click', () => switchScene('mesh'));
  byId('face-tab').addEventListener('click', () => switchScene('face'));
  const controls = ['outline', 'meshlet', 'rotation', 'tilt', 'roll',
    'studio-camera', 'studio-focal', 'studio-x', 'studio-y', 'studio-z',
    'dof', 'focus', 'dye', 'dye1', 'dye2', 'dye3', 'mesh-face', 'mesh-face-angle'];
  for (const key of controls) {
    byId(key).addEventListener('input', cameraChanged);
  }
  for (const key of ['dye-transport', 'target1', 'target2', 'target3']) {
    byId(key).addEventListener('input', cameraChanged);
  }
  byId('optic-shift').addEventListener('input', () => painter?.draw());
  byId('optic-shift-mode').addEventListener('change', () => {
    painter?.optics?.resetHistory();
    painter?.draw();
  });
  for (const key of ['optic-profile', 'optic-scale', 'optic-temporal', 'optic-target-budget',
    'optic-orbit', 'optic-horizon', 'optic-idle-reclaim']) {
    byId(key).addEventListener('change', () => painter?.draw());
  }
  for (const key of ['azimuth', 'softness', 'field']) {
    byId(key).addEventListener('input', drawFace);
  }
  const canvas = byId('mesh-canvas');
  canvas.addEventListener('pointerdown', event => canvas.setPointerCapture(event.pointerId));
  canvas.addEventListener('pointermove', event => {
    if (!canvas.hasPointerCapture(event.pointerId)) {
      return;
    }
    const rotation = byId('rotation');
    const angle = Number(rotation.value) + event.movementX * .7;
    rotation.value = String(((angle + 540) % 360) - 180);
    cameraChanged();
  });
}

async function start() {
  controls();
  try {
    painter = new GeometryViewport(byId('mesh-canvas'));
    installFrameLoop(painter);
    readOpticsSources().then(sources => {
      painter.opticSources = sources;
      byId('optic-profile').disabled = byId('studio-camera').checked;
      painter.frameLoop.sync();
    }).catch(error => {
      byId('optic-report').value = error.message;
    });
  } catch (error) {
    status.textContent = error.message;
  }
  try {
    const data = await fetchData('/zenith/sample');
    const access = await fetchData('/zenith/recovery-status');
    photoEntries = (await fetchData('/zenith/expressions')).entries;
    updatePhotoActions();
    byId('recover-motion').hidden = !access.enabled;
    byId('temporal-photo-controls').hidden = !access.temporalPhoto;
    demoMesh = data.source;
    if (state.generation === 0 && state.scene === 'mesh') {
      accepted(data);
      if (painter) {
        status.textContent = '本机几何预览已就绪。可打开已持有的 FE126 网格。';
      }
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

start();
