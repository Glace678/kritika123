// 【模块职责】将着色、姿态、摄影棚和日光传到同一视口的绘制参数。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {daylight} from '/zenith-daylight.js';
import {linearColor, previewPalette} from '/zenith-optics.js';
import {studioCamera} from '/zenith-view-camera.js';
import {slotsMatchMesh} from '/zenith-view-dyes.js';
import {previewShiftForViewport} from '/zenith-view-optics-pass.js';
import {byId, state} from '/zenith-view-session.js';

function drawOutlineAndBodyForViewport(renderer, uniform) {
  const gl = renderer.gl;
  if (byId('outline').checked) {
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, renderer.buffers[4]);
    gl.enable(gl.CULL_FACE);
    gl.cullFace(gl.FRONT);
    gl.uniform1f(uniform.shell, .0055);
    gl.drawElements(gl.TRIANGLES, renderer.count, gl.UNSIGNED_SHORT, 0);
    gl.disable(gl.CULL_FACE);
  }
  gl.uniform1f(uniform.shell, 0);
  drawBodyForViewport(renderer, uniform);
}

function drawToBufferForViewport(renderer, lighting, aspect) {
  const gl = renderer.gl;
  const uniform = lighting ? renderer.lightUniform : renderer.uniform;
  gl.disableVertexAttribArray(4);
  gl.useProgram(lighting ? renderer.lightProgram : renderer.program);
  applyDyeForViewport(renderer, uniform);
  applyDaylightForViewport(renderer, uniform);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.uniform1f(uniform.aspect, aspect);
  applyRotationForViewport(renderer, uniform);
  gl.uniform1f(uniform.meshShift, previewShiftForViewport(renderer));
  applyStudioForViewport(renderer, uniform, false);
  drawOutlineAndBodyForViewport(renderer, uniform);
}

function drawBodyForViewport(renderer, uniform) {
  const gl = renderer.gl;
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, renderer.buffers[4]);
  let count = renderer.count;
  renderer.canvas.dataset.meshletSkipped = '0';
  if (drawLodDyeForViewport(renderer, uniform) || drawSlotDyeForViewport(renderer, uniform)) {
    return;
  }
  const culling = renderer.meshlets && !byId('studio-camera').checked;
  const mode = culling ? byId('meshlet').value : 'both';
  if (mode !== 'both') {
    gl.enable(gl.CULL_FACE);
    gl.cullFace(gl.BACK);
  }
  if (mode === 'cone') {
    const radians = Math.PI / 180;
    const {indices, skipped} = renderer.meshlets.visible(Number(byId('rotation').value) * radians,
      Number(byId('tilt').value) * radians);
    renderer.canvas.dataset.meshletSkipped = String(skipped);
    renderer.canvas.dataset.meshletTotal = String(renderer.meshlets.clusters.length);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, renderer.meshletBuffer);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STREAM_DRAW);
    count = indices.length;
  }
  gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_SHORT, 0);
  if (mode !== 'both') {
    gl.disable(gl.CULL_FACE);
  }
}

function applyStudioForViewport(renderer, uniform, enabled) {
  const gl = renderer.gl;
  gl.uniform1i(uniform.useStudio, Number(enabled));
  const report = byId('studio-report');
  if (!enabled) {
    if (!renderer.detached) {
      report.value = '关闭（原正交预览）';
    }
    return;
  }
  const {offset, focal} = studioCamera(renderer);
  gl.uniform3fv(uniform.studioOffset, offset);
  gl.uniform1f(uniform.studioFocal, focal);
  report.value = focal + ' mm · 构图模式（暂停预览景深、重建和网格簇剔除，原设置保留）';
}

function rotationAnglesForViewport(renderer) {
  const radians = Math.PI / 180;
  return ['rotation', 'tilt', 'roll'].map(key => Math.fround(Number(byId(key).value) * radians));
}

function drawLodDyeForViewport(renderer, uniform) {
  const spans = renderer.renderedMesh?.authorLodSpans;
  if (renderer.detached || !spans || !byId('author-lod-dye').checked ||
      !uniform.dyeSlot || !uniform.dyeSlotTarget) {
    return false;
  }
  const gl = renderer.gl;
  const picked = Number(byId('author-lod-dye-id').value);
  gl.uniform3fv(uniform.dyeSlotTarget, linearColor(byId('author-lod-dye-color').value));
  for (const {id, start, count} of spans) {
    gl.uniform1i(uniform.dyeSlot, Number(id === picked));
    gl.drawElements(gl.TRIANGLES, count * 3, gl.UNSIGNED_SHORT, start * 6);
  }
  gl.uniform1i(uniform.dyeSlot, 0);
  return true;
}

function drawSlotDyeForViewport(renderer, uniform) {
  const slots = state.dyeSlots;
  if (renderer.detached || !slotsMatchMesh(slots, renderer.renderedMesh) ||
      !byId('slot-dye-active').checked || byId('studio-camera').checked) {
    return false;
  }
  const gl = renderer.gl;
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

function applyRotationForViewport(renderer, uniform) {
  renderer.gl.uniform3fv(uniform.rotation, rotationAnglesForViewport(renderer));
}

function applyDaylightForViewport(renderer, uniform) {
  const gl = renderer.gl;
  const report = byId('daylight-report');
  const lights = ['photo-key', 'photo-rim', 'photo-catch'].map(id => Number(byId(id).value) / 100);
  gl.uniform3fv(uniform.photoLights, lights);
  const enabled = byId('daylight').checked;
  gl.uniform1i(uniform.useDaylight, Number(enabled));
  if (!enabled) {
    gl.clearColor(.037, .073, .105, 1);
    if (!renderer.detached) {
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
  if (!renderer.detached) {
    report.value = hh + ':' + mm + ' · 天顶 ' + frame.skyY.toFixed(2) + ' kcd/m² · 暖灯 ' +
      Math.round(100 * frame.lampWeight) + '%（' + frame.lampKelvin + ' K）';
  }
}

function applyDyeForViewport(renderer, uniform) {
  const active = byId('dye').checked;
  renderer.gl.uniform1i(uniform.applyDye, active ? 1 : 0);
  if (active) {
    const colors = ['dye1', 'dye2', 'dye3'].map(id => linearColor(byId(id).value));
    const amount = Number(byId('dye-transport').value) / 100;
    const target = ['target1', 'target2', 'target3'].map(id => linearColor(byId(id).value));
    renderer.gl.uniform3fv(uniform['dyes[0]'], previewPalette(colors, target, amount).flat());
  }
}

export {
  applyDaylightForViewport, applyDyeForViewport, applyRotationForViewport,
  applyStudioForViewport, drawBodyForViewport, drawLodDyeForViewport,
  drawOutlineAndBodyForViewport, drawSlotDyeForViewport, drawToBufferForViewport,
  rotationAnglesForViewport
};
