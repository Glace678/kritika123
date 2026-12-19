/* 【模块职责】将获准姿势的脸部 SDF 材质装入既有工坊的可选 WebGL 绘制程序。
 * 【上游入口与下游输出】用本机工坊回执中的源网格、逐角覆盖、曝光方向和 RG8 纹理绘制。
 * 【线程模型与不变量】默认着色器不变；一个 GPU 上下文只缓存一个图集和最近一次姿势遮罩。
 * 【安全修改指南】仅认可当前动作、图集与拓扑摘要；不得把原文件路径或原版素材传入接口。
 */
'use strict';

import {compileProgram} from '/zenith-optics.js';

const FORMAT = 'zenith-owned-face-material-v1';
const SIDE = 64;
const LAYERS = 24;
const ATLAS_BYTES = SIDE * SIDE * LAYERS * 2;
const ATLAS_SHA = '8874cb5813ad66bb383cb5d298dafa0a07d6f06617457d81c06192a44b1fd739';
const GLSL_SHA = '1251718292f06b4eb64745a472d90f69f4919028b50b8b49b3ce4f281fafdcb8';
const UNIFORMS = ['zenithFaceSdf', 'zenithFaceUvRect', 'zenithFaceLayer', 'zenithFaceEnabled'];
let assetsPromise;

function checked(value, message) {
  if (!value) {
    throw Error(message);
  }
}

function bytes(value, size) {
  checked(typeof value === 'string' && value.length === Math.ceil(size / 3) * 4, '本机脸部数据长度不对。');
  const decoded = atob(value);
  checked(decoded.length === size, '本机脸部数据未完整解码。');
  return Uint8Array.from(decoded, unit => unit.charCodeAt(0));
}

async function digest(value) {
  const sum = await crypto.subtle.digest('SHA-256', value);
  return Array.from(new Uint8Array(sum), item => item.toString(16).padStart(2, '0')).join('');
}

async function request(path) {
  const response = await fetch(path, {cache: 'no-store'});
  checked(response.ok, '本机脸部材质文件不可用。');
  return response;
}

async function loadAssets() {
  const [storage, shader] = await Promise.all([
    request('/zenith/face-material-atlas'), request('/zenith/face-material-shader')]);
  const body = await storage.json();
  const code = await shader.text();
  checked(body.size === SIDE && body.layers === LAYERS && body.digest === ATLAS_SHA,
    '脸部图集尺寸或版本未匹配。');
  const pixels = bytes(body.pixels, ATLAS_BYTES);
  const [atlasHash, shaderHash] = await Promise.all([digest(pixels), digest(new TextEncoder().encode(code))]);
  checked(atlasHash === ATLAS_SHA && shaderHash === GLSL_SHA, '脸部图集或着色器未通过摘要校验。');
  return {code, pixels};
}

function assets() {
  if (!assetsPromise) {
    assetsPromise = loadAssets().catch(error => {
      assetsPromise = undefined;
      throw error;
    });
  }
  return assetsPromise;
}

function topology(mesh) {
  const buffer = new ArrayBuffer((mesh.uv.length + mesh.indices.length) * 4);
  const view = new DataView(buffer);
  mesh.uv.forEach((item, index) => view.setFloat32(index * 4, item, true));
  const offset = mesh.uv.length * 4;
  mesh.indices.forEach((item, index) => view.setUint32(offset + index * 4, item, true));
  return buffer;
}

function positions(mesh) {
  const buffer = new ArrayBuffer(mesh.positions.length * 4);
  const view = new DataView(buffer);
  mesh.positions.forEach((item, index) => view.setFloat32(index * 4, item, true));
  return buffer;
}

function corners(encoded, count) {
  const values = bytes(encoded, count);
  let faces = 0;
  for (let index = 0; index < count; index += 3) {
    const bit = values[index];
    checked((bit === 0 || bit === 255) && bit === values[index + 1] && bit === values[index + 2],
      '脸部裁切不符合逐三角形覆盖契约。');
    faces += Number(bit === 255);
  }
  checked(faces > 0 && faces * 3 < count, '脸部裁切没有独立边界。');
  return values;
}

function validatePose(record, pose, mesh) {
  checked(record.format === FORMAT && record.version === 'source' && record.atlasSha256 === ATLAS_SHA
    && record.frame === pose.frame && record.method === 'lbs' && pose.method === 'lbs' && !pose.faceOnly
    && mesh.sourceSha256 === record.meshSha256 && mesh.skinnedSource === true
    && typeof pose.photoAction === 'string', '脸部材质不属于这一帧。');
  const count = mesh.vertices;
  checked(Number.isInteger(count) && count > 0 && count <= 3072 && count % 3 === 0
    && count === record.cornerCount && mesh.positions.length === count * 3 && mesh.uv.length === count * 2
    && mesh.indices.length === count && mesh.indices.every((item, index) => item === index),
  '脸部材质的逐角网格不匹配。');
  checked(Array.isArray(record.uvRect) && record.uvRect.length === 4
    && record.uvRect.every(value => Number.isFinite(value) && value > 0 && value < 1),
  '脸部 UV 边界无效。');
  const [u0, v0, u1, v1] = record.uvRect;
  checked(u0 < u1 && v0 < v1, '脸部 UV 边界颠倒。');
  return corners(record.cornerMaskR8, count);
}

export async function prepareFace(data) {
  const pose = data.motion;
  const record = pose.faceMaterial;
  if (!record) {
    return null;
  }
  const mesh = data.source;
  const coverage = validatePose(record, pose, mesh);
  const [topologySha, positionSha] = await Promise.all([digest(topology(mesh)), digest(positions(mesh))]);
  checked(topologySha === record.topologyUvSha256 && positionSha === record.positionSha256,
    '脸部材质与实际提交的角点或姿势不一致。');
  return {mesh, pose, coverage, region: record.uvRect, assets: await assets()};
}

function addShaderFace(vertex, fragment, code) {
  const varying = 'flat out float faceCorner;\n';
  const attribute = 'layout(location=4) in float faceApproval;\n';
  const faceVertex = vertex.replace('out vec2 uvPreview;', 'out vec2 uvPreview;\n' + attribute + varying)
    .replace('uvPreview = textureUV;', 'uvPreview = textureUV;\n  faceCorner = faceApproval;');
  const output = 'daylightSurface(neutral, normal)';
  checked(faceVertex !== vertex && fragment.includes(output), '脸部材质没有接到既有模型管线。');
  const faceFragment = fragment.replace('in vec2 uvPreview;', 'in vec2 uvPreview;\nflat in float faceCorner;')
    .replace('void main() {', code + '\nvoid main() {')
    .replace(output, 'daylightSurface(zenithFaceColor(neutral, uvPreview, faceCorner, gl_FrontFacing), normal)');
  return [faceVertex, faceFragment];
}

export class FacePass {
  constructor(gl, vertex, fragment, bufferNames, resource) {
    this.gl = gl;
    this.program = compileProgram(gl, ...addShaderFace(vertex, fragment, resource.code));
    this.uniform = Object.fromEntries([...bufferNames, ...UNIFORMS].map(name =>
      [name, gl.getUniformLocation(this.program, name)]));
    this.coverage = null;
    this.buffer = gl.createBuffer();
    this.texture = gl.createTexture();
    checked(this.buffer && this.texture, '无法绑定可选脸部材质。');
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.texture);
    gl.texStorage3D(gl.TEXTURE_2D_ARRAY, 1, gl.RG8, SIDE, SIDE, LAYERS);
    gl.texSubImage3D(gl.TEXTURE_2D_ARRAY, 0, 0, 0, 0, SIDE, SIDE, LAYERS,
      gl.RG, gl.UNSIGNED_BYTE, resource.pixels);
    gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.activeTexture(gl.TEXTURE0);
  }

  use(binding, bearing) {
    const gl = this.gl;
    const locations = this.uniform;
    gl.useProgram(this.program);
    if (this.coverage !== binding.coverage) {
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
      gl.bufferData(gl.ARRAY_BUFFER, binding.coverage, gl.STATIC_DRAW);
      gl.vertexAttribPointer(4, 1, gl.UNSIGNED_BYTE, true, 0, 0);
      this.coverage = binding.coverage;
    }
    gl.enableVertexAttribArray(4);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.texture);
    gl.uniform1i(locations.zenithFaceSdf, 2);
    gl.uniform4fv(locations.zenithFaceUvRect, binding.region);
    gl.uniform1f(locations.zenithFaceLayer, bearing);
    gl.uniform1i(locations.zenithFaceEnabled, 1);
    gl.activeTexture(gl.TEXTURE0);
  }
}
