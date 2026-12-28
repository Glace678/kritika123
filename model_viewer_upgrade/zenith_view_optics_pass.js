// 【模块职责】执行视口光学通道、共享历史和降采样决策。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {PreviewSparks} from '/zenith-frame-mpc.js';
import {compileProgram} from '/zenith-optics.js';
import {OpticsLayer, geometryLighting} from '/zenith-render.js';
import {slotsMatchMesh} from '/zenith-view-dyes.js';
import {frameControls} from '/zenith-view-feedback.js';
import {byId, state} from '/zenith-view-session.js';
import {GLSL_VERTEX, PREVIEW_UNIFORMS} from '/zenith-view-shaders.js';
import {drawToBufferForViewport, rotationAnglesForViewport} from '/zenith-view-surface-pass.js';

function reclaimIdleOpticsForViewport(renderer) {
  if (renderer.detached || !byId('optic-idle-reclaim').checked) {
    return false;
  }
  if (!renderer.pageSuspended && !document.hidden && state.scene === 'mesh') {
    return false;
  }
  if (renderer.optics) {
    renderer.optics.resetHistory();
    renderer.optics.releaseScene();
  }
  renderer.canvas.dataset.temporalHistory = 'off';
  byId('optic-report').value = '闲置光学附件已释放；回到三维视图时重建。';
  return true;
}

function drawOpticsForViewport(renderer, profile) {
  try {
    renderOpticsForViewport(renderer, profile);
  } catch (error) {
    byId('optic-profile').value = 'legacy';
    renderer.draw();
    byId('optic-report').value = error.message;
  }
}

function configureOpticsForViewport(renderer) {
  if (renderer.optics) {
    return;
  }
  const gl = renderer.gl;
  renderer.optics = new OpticsLayer(gl, renderer.opticSources);
  renderer.lightProgram = compileProgram(gl, GLSL_VERTEX, geometryLighting(renderer.opticSources));
  const names = PREVIEW_UNIFORMS;
  renderer.lightUniform = Object.fromEntries(names.map(name =>
    [name, gl.getUniformLocation(renderer.lightProgram, name)]));
}

function renderOpticsForViewport(renderer, profile) {
  configureOpticsForViewport(renderer);
  const gl = renderer.gl;
  const width = renderer.canvas.width;
  const height = renderer.canvas.height;
  const lighting = profile === 'cel' || profile === 'combined';
  const spatial = profile === 'spatial' || profile === 'combined';
  let scale = spatial ? Number(byId('optic-scale').value) : 1;
  const plan = adaptivePlanForViewport(renderer, spatial);
  if (plan) {
    scale = Math.min(scale, plan.scale);
  }
  const limit = renderer.detached ? 0 : Number(byId('optic-target-budget').value) * 1048576;
  const dimensions = renderer.optics.begin(width, height, scale, limit);
  scale = Math.min(scale, dimensions[0] / width, dimensions[1] / height);
  drawToBufferForViewport(renderer, lighting, width / height);
  renderer.frameParticles = null;
  if (plan) {
    if (plan.sparks) {
      renderer.frameParticles = drawSparksForViewport(renderer, plan, scale);
    } else {
      renderer.frameParticles = {near: 0, far: 0};
    }
    renderer.frameParticles.actualScale = scale;
  }
  const history = historyKeyForViewport(renderer, profile, width, height, spatial && (!plan || !plan.sparks));
  const horizon = !renderer.detached && byId('optic-horizon').checked &&
    renderer.renderedMesh?.sourceSha256 && !renderer.renderedMesh.skinnedSource && !state.motion &&
    !byId('outline').checked && !(plan && plan.sparks);
  renderer.canvas.dataset.temporalHistory = renderer.optics.display(
    width, height, spatial, lighting, history, horizon);
  byId('dof').disabled = true;
  const text = dimensions.join('×') + ' → ' + width + '×' + height + ' · ' + renderer.optics.sceneFormat;
  const status = limit ? ' · ' + renderer.optics.nominalBytes() + ' / ' + limit + ' B 名义附件' : '';
  byId('optic-report').value = text + status;
  renderer.canvas.dataset.opticsMode = profile;
}

function previewShiftForViewport(renderer) {
  if (renderer.detached || !byId('optic-shift-mode').checked || !renderer.renderedMesh?.sourceSha256 ||
      renderer.renderedMesh.skinnedSource || state.motion || byId('outline').checked || state.dyeSlots ||
      byId('frame-mpc').checked && !sharedHistoryForViewport(renderer)) {
    return 0;
  }
  return Math.fround(Number(byId('optic-shift').value));
}

function sharedHistoryForViewport(renderer) {
  return byId('frame-history-combine').checked && byId('optic-temporal').checked;
}

function historyKeyForViewport(renderer, profile, width, height, stable) {
  if (renderer.detached || !stable || state.motion || !byId('optic-temporal').checked ||
      byId('frame-mpc').checked && !sharedHistoryForViewport(renderer)) {
    return null;
  }
  if (byId('frame-mpc').checked && (!renderer.renderedMesh?.sourceSha256 || renderer.renderedMesh.skinnedSource ||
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
  if (slotsMatchMesh(slots, renderer.renderedMesh)) {
    dye = [slots.mesh.sourceSha256, slots.sidecar, byId('slot-dye-active').checked, slots.colors];
  }
  const signature = JSON.stringify([profile, width, height, values, dye]);
  if (!orbit) {
    return signature;
  }
  if (!renderer.renderedMesh?.sourceSha256 || renderer.renderedMesh.skinnedSource || state.motion ||
      byId('outline').checked) {
    return null;
  }
  return {signature, translation, shift: previewShiftForViewport(renderer),
    rotation: rotationAnglesForViewport(renderer), aspect: width / height};
}

function adaptivePlanForViewport(renderer, spatial) {
  if (spatial && !renderer.detached && frameControls(renderer)) {
    return renderer.frameLoop?.plan;
  }
  return null;
}

function drawSparksForViewport(renderer, plan, scale) {
  const gl = renderer.gl;
  try {
    renderer.sparks ??= new PreviewSparks(gl, compileProgram);
    return renderer.sparks.draw(plan.seconds, scale, plan.density, ...renderer.optics.size);
  } finally {
    gl.bindVertexArray(renderer.vao);
  }
}

export {
  adaptivePlanForViewport, configureOpticsForViewport, drawOpticsForViewport,
  drawSparksForViewport, historyKeyForViewport, previewShiftForViewport,
  reclaimIdleOpticsForViewport, renderOpticsForViewport, sharedHistoryForViewport
};
