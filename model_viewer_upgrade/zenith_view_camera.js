// 【模块职责】管理镜头 LOD 选择及姿态播放。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {lodWithHysteresis, projectedLodPixels} from '/zenith-lod-camera.js';
import {renderMesh} from '/zenith-view-scenes.js';
import {STUDIO_NEAR, STUDIO_ORBIT, byId, state, viewSession} from '/zenith-view-session.js';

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
  if (!viewSession.painter || !state.view?.lodBounds || !enabled.checked) {
    report.value = '';
    return false;
  }
  if (!byId('studio-camera').checked) {
    report.value = '正交预览保留当前档。';
    return false;
  }
  const {width, height} = viewSession.painter.canvas;
  const bounds = activeLodPose()?.bounds ?? state.view.lodBounds;
  const pixels = projectedLodPixels(bounds, studioCamera(viewSession.painter), width, height);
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
    viewSession.painter?.draw();
  }
}

function activeLodPose() {
  const frame = Number(byId('author-lod-pose').value);
  return state.view?.lodPoses?.[frame];
}

function stopLodPlayback() {
  if (viewSession.lodPlayback !== null) {
    cancelAnimationFrame(viewSession.lodPlayback);
  }
  viewSession.lodPlayback = null;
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
  if (viewSession.lodPlayback !== null) {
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
      viewSession.lodPlayback = requestAnimationFrame(advance);
    } else {
      stopLodPlayback();
    }
  }
  viewSession.lodPlayback = requestAnimationFrame(advance);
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

export {
  activeLodPose, bindLodPoses, cameraChanged, playLodOnce, stopLodPlayback, studioCamera,
  updateCameraLod
};
