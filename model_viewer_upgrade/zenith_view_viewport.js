// 【模块职责】持有一个 WebGL 视口的上下文、资源和原有绘制入口。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {FacePass} from '/zenith-face-style.js';
import {DemoMeshlets} from '/zenith-meshlet.js';
import {ThinLens, compileProgram} from '/zenith-optics.js';
import {selectedFaceStyle, updateFaceControls} from '/zenith-view-faces.js';
import {
  adaptivePlanForViewport, configureOpticsForViewport, drawOpticsForViewport,
  drawSparksForViewport, historyKeyForViewport, previewShiftForViewport,
  reclaimIdleOpticsForViewport, renderOpticsForViewport, sharedHistoryForViewport
} from '/zenith-view-optics-pass.js';
import {byId, state, status, viewSession} from '/zenith-view-session.js';
import {GLSL_FRAGMENT, GLSL_VERTEX, PREVIEW_UNIFORMS} from '/zenith-view-shaders.js';
import {
  applyDaylightForViewport, applyDyeForViewport, applyRotationForViewport,
  applyStudioForViewport, drawBodyForViewport, drawLodDyeForViewport, drawSlotDyeForViewport,
  drawToBufferForViewport, rotationAnglesForViewport
} from '/zenith-view-surface-pass.js';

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
    this.meshlets = mesh === viewSession.demoMesh ? new DemoMeshlets(positions, indices) : null;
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
        this.facePass ??= new FacePass(
          gl, GLSL_VERTEX, GLSL_FRAGMENT, PREVIEW_UNIFORMS, style.binding.assets);
        this.facePass.use(style.binding, style.layer);
        this.canvas.dataset.faceLayer = String(style.layer);
        return this.facePass.uniform;
      } catch (error) {
        this.reportFaceProgramFailure(error);
      }
    }
    gl.useProgram(this.program);
    return this.uniform;
  }

  reportFaceProgramFailure(error) {
    if (this.detached) {
      throw error;
    }
    this.faceError = '本机可选脸部着色器无法建立。';
    byId('mesh-face').checked = false;
    updateFaceControls(this.renderedMesh, this.faceError);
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
    return reclaimIdleOpticsForViewport(this);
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
    this.drawLegacySurface(studio);
  }

  drawLegacySurface(studio) {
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
    return drawOpticsForViewport(this, profile);
  }

  configureOptics() {
    return configureOpticsForViewport(this);
  }

  renderOptics(profile) {
    return renderOpticsForViewport(this, profile);
  }

  previewShift() {
    return previewShiftForViewport(this);
  }

  sharedHistory() {
    return sharedHistoryForViewport(this);
  }

  historyKey(profile, width, height, stable) {
    return historyKeyForViewport(this, profile, width, height, stable);
  }

  adaptivePlan(spatial) {
    return adaptivePlanForViewport(this, spatial);
  }

  drawSparks(plan, scale) {
    return drawSparksForViewport(this, plan, scale);
  }

  drawToBuffer(lighting, aspect) {
    return drawToBufferForViewport(this, lighting, aspect);
  }

  drawBody(uniform) {
    return drawBodyForViewport(this, uniform);
  }

  applyStudio(uniform, enabled) {
    return applyStudioForViewport(this, uniform, enabled);
  }

  rotationAngles() {
    return rotationAnglesForViewport(this);
  }

  drawLodDye(uniform) {
    return drawLodDyeForViewport(this, uniform);
  }

  drawSlotDye(uniform) {
    return drawSlotDyeForViewport(this, uniform);
  }

  applyRotation(uniform) {
    return applyRotationForViewport(this, uniform);
  }

  applyDaylight(uniform) {
    return applyDaylightForViewport(this, uniform);
  }

  applyDye(uniform = this.uniform) {
    return applyDyeForViewport(this, uniform);
  }
}

export {GeometryViewport};
