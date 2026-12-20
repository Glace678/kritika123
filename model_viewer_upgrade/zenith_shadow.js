/* 【模块职责】对当前工坊网格栅格化两张正交光空间深度图并预览同一接收面。
 * 【上游入口与下游输出】仅显式开启时，从工坊网格缓冲和本仓 HLSL 输出 WebGL2 阴影。
 * 【线程模型与不变量】上传仅在网格改变时进行；接收面采样点世界坐标不随相机移动。
 * 【安全修改指南】不将工坊光图当成原版 D3D9，不上传资源或执行输入内容。 */
import {compileProgram} from '/zenith-optics.js';

const byId = id => document.getElementById(id);
const SIZE = 64;

const header = '#version 300 es\nprecision highp float;\nprecision highp int;\n' +
  '#define float2 vec2\n#define float3 vec3\n#define float4 vec4\n';
const coordinates = [
  'uniform vec2 cameraShift; uniform float lightSlope; uniform bool snapMap;',
  'float extent(int layer) { return 1. + float(layer); }',
  'vec2 center(int layer) {',
  '  if (snapMap) return snapCascade(cameraShift, extent(layer), 64.);',
  '  return cameraShift;',
  '}',
  'vec2 lightCoord(vec3 point) { return point.xz + point.y * vec2(lightSlope, -.27); }'
].join('\n');
const rasterBody = [
  'layout(location=0) in vec3 point; uniform int level;',
  'void main() {',
  '  vec3 placed = point + vec3(0., .72, 0.);',
  '  vec2 grid = (lightCoord(placed) - center(level)) / extent(level);',
  '  gl_Position = vec4(grid, -placed.y * .5, 1.);',
  '}'
].join('\n');
const fullscreen = [
  'void main() {',
  '  vec2 points[3] = vec2[3](vec2(-1.,-1.),vec2(3.,-1.),vec2(-1.,3.));',
  '  gl_Position = vec4(points[gl_VertexID],0.,1.);',
  '}'
].join('\n');
const sampler = [
  'uniform highp sampler2D depthMap; uniform bool combine; uniform bool traceCascade;',
  'int lane;',
  'float sampleLightDepth(vec2 at) {',
  '  if (combine && (any(lessThan(at,vec2(0.))) || any(greaterThanEqual(at,vec2(64.))))) return 4.;',
  '  ivec2 ij = clamp(ivec2(floor(at)), ivec2(0), ivec2(63));',
  '  return texelFetch(depthMap, ij + ivec2(0,64*lane), 0).r * 4.;',
  '}'
].join('\n');
const receiverBody = [
  'out vec4 shade;',
  'float sampleCascade(vec3 ground, int level) {',
  '  lane = level;',
  '  float texel = extent(lane) / 32.;',
  '  vec2 at = vec2(32.) + (lightCoord(ground) - center(lane)) / texel;',
  '  return contactShadow(at,2.,.36,texel,.001,8.,.356).x;',
  '}',
  'float radial(vec3 world, int level) {',
  '  vec2 delta = abs(lightCoord(world) - center(level));',
  '  return max(delta.x,delta.y) / extent(level);',
  '}',
  'vec3 combineCascades() {',
  '  vec2 localXZ = (gl_FragCoord.xy - vec2(64.,32.)) * .0375;',
  '  vec3 world = vec3(localXZ.x,0.,localXZ.y);',
  '  if (radial(world,1) >= 1.) return vec3(1.);',
  '  float farWeight = smoothstep(.52,.74,radial(world,0));',
  '  float visibility = 1.;',
  '  if (farWeight <= 0.) visibility = sampleCascade(world,0);',
  '  else if (farWeight >= 1.) visibility = sampleCascade(world,1);',
  '  else visibility = mix(sampleCascade(world,0),sampleCascade(world,1),farWeight);',
  '  if (traceCascade) return vec3(1.-farWeight,visibility,farWeight);',
  '  return vec3(visibility);',
  '}',
  'void main() {',
  '  if (combine) { shade = vec4(combineCascades(),1.); return; }',
  '  lane = int(gl_FragCoord.x) / 64;',
  '  vec2 samplePoint = vec2(mod(gl_FragCoord.x,64.),gl_FragCoord.y) - 32.;',
  '  vec3 ground = vec3(samplePoint.x*.018+.00313,0.,samplePoint.y*.018+.00451);',
  '  float texel = extent(lane) / 32.;',
  '  vec2 at = vec2(32.) + (lightCoord(ground) - center(lane)) / texel;',
  '  vec4 result = contactShadow(at,2.,.36,texel,.001,8.,.356);',
  '  shade = vec4(vec3(result.x),1.);',
  '}'
].join('\n');

function programs(gl, sources) {
  const snap = sources.shadow.split('float2 vogelOffset', 1)[0];
  const prefix = header + sources.math;
  const zOnly = header + 'out vec4 pixel;void main(){pixel=vec4(0.);}';
  const depth = compileProgram(gl, prefix + snap + coordinates + rasterBody, zOnly);
  const ground = compileProgram(gl, header + fullscreen,
    prefix + sampler + sources.shadow + coordinates + receiverBody);
  return [depth, ground];
}

function atlas(gl) {
  const texture = gl.createTexture();
  const framebuffer = gl.createFramebuffer();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texStorage2D(gl.TEXTURE_2D, 1, gl.DEPTH_COMPONENT24, SIZE, SIZE * 2);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, texture, 0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    throw Error('此浏览器不支持双级深度贴图。');
  }
  return {texture, framebuffer};
}

function uniforms(gl, program) {
  return Object.fromEntries(['cameraShift', 'lightSlope', 'snapMap', 'level',
    'depthMap', 'combine', 'traceCascade'].map(name =>
    [name, gl.getUniformLocation(program, name)]));
}

class ShadowView {
  constructor(canvas, sources) {
    this.gl = canvas.getContext('webgl2', {antialias: false, preserveDrawingBuffer: true});
    if (!this.gl) {
      throw Error('本机 WebGL2 不可用。');
    }
    const gl = this.gl;
    this.canvas = canvas;
    const [raster, ground] = programs(gl, sources);
    this.raster = raster;
    this.ground = ground;
    this.rasterUniform = uniforms(gl, raster);
    this.groundUniform = uniforms(gl, ground);
    Object.assign(this, atlas(gl));
    this.vao = gl.createVertexArray();
    this.vertex = gl.createBuffer();
    this.index = gl.createBuffer();
    this.count = 0;
  }

  mesh(mesh) {
    const gl = this.gl;
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vertex);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(mesh.positions), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.index);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(mesh.indices), gl.STATIC_DRAW);
    this.count = mesh.indices.length;
  }

  location(uniform, x, y, slope, snapped) {
    const gl = this.gl;
    gl.uniform2f(uniform.cameraShift, x, y);
    gl.uniform1f(uniform.lightSlope, slope);
    gl.uniform1i(uniform.snapMap, Number(snapped));
  }

  draw(x, y, slope, snapped, combine, trace) {
    const gl = this.gl;
    gl.bindVertexArray(this.vao);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.framebuffer);
    gl.bindTexture(gl.TEXTURE_2D, null);
    gl.enable(gl.DEPTH_TEST);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(this.raster);
    this.location(this.rasterUniform, x, y, slope, snapped);
    for (let level = 0; level < 2; level++) {
      gl.viewport(0, SIZE * level, SIZE, SIZE);
      gl.uniform1i(this.rasterUniform.level, level);
      gl.drawElements(gl.TRIANGLES, this.count, gl.UNSIGNED_SHORT, 0);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.disable(gl.DEPTH_TEST);
    gl.useProgram(this.ground);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.uniform1i(this.groundUniform.depthMap, 0);
    gl.uniform1i(this.groundUniform.combine, Number(combine));
    gl.uniform1i(this.groundUniform.traceCascade, Number(trace));
    this.location(this.groundUniform, x, y, slope, snapped);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (gl.getError() !== gl.NO_ERROR) {
      throw Error('双级联绘制失败。');
    }
  }
}

export function bindShadow() {
  const enabled = byId('shadow-open');
  const canvas = byId('shadow-canvas');
  const report = byId('shadow-report');
  const fields = ['shadow-x', 'shadow-y', 'shadow-slope'].map(byId);
  const snap = byId('shadow-snap');
  const combine = byId('shadow-combine');
  const trace = byId('shadow-trace');
  let mesh;
  let view;
  let loading = false;

  function draw() {
    if (!enabled.checked || !view || !mesh) {
      return;
    }
    const [x, y, slope] = fields.map(field => Number(field.value));
    trace.disabled = !combine.checked;
    view.draw(x, y, slope, snap.checked, combine.checked, trace.checked);
    report.value = '真实三角网格 ' + mesh.triangles + ' 面 · ' + (snap.checked ? '纹素吸附' : '未吸附对照');
    canvas.hidden = false;
  }

  async function open() {
    canvas.hidden = true;
    if (!enabled.checked || loading) {
      return;
    }
    loading = true;
    try {
      if (!view) {
        const response = await fetch('/zenith/shadow-source', {cache: 'no-store'});
        if (!response.ok) {
          throw Error('本机光学源码不可用。');
        }
        view = new ShadowView(canvas, await response.json());
      }
      if (mesh) {
        view.mesh(mesh);
        draw();
      }
    } catch (error) {
      report.value = error.message;
    } finally {
      loading = false;
    }
  }

  enabled.addEventListener('change', open);
  for (const control of [...fields, snap, combine, trace]) {
    control.addEventListener('input', draw);
  }
  return {
    mesh(current) {
      mesh = current;
      if (view && enabled.checked) {
        view.mesh(current);
        draw();
      }
    },
  };
}
