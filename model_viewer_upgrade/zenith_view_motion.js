// 【模块职责】加载及播放明确选定的动作及恢复帧。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {authoredSlotToken, clearSlots} from '/zenith-view-dyes.js';
import {clearFaceForLoad, loadFaceForPose, setFaceForPose} from '/zenith-view-faces.js';
import {updatePhotoActions} from '/zenith-view-photo.js';
import {accepted} from '/zenith-view-scenes.js';
import {byId, photoMotions, state, status, viewSession} from '/zenith-view-session.js';
import {fetchData} from '/zenith-view-wire.js';

function stopClip() {
  if (viewSession.clipPlayback) {
    clearTimeout(viewSession.clipPlayback.timer);
    viewSession.clipPlayback = null;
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
  if (viewSession.demoMesh) {
    accepted({source: viewSession.demoMesh, refined: null});
  }
}

function queueClip(play, delay) {
  if (viewSession.clipPlayback === play) {
    play.timer = setTimeout(() => advanceClip(play), delay);
  }
}

async function advanceClip(play) {
  const current = state.motion;
  if (viewSession.clipPlayback !== play || !current || current.token !== play.token ||
      current.method !== play.method || play.generation !== state.generation || document.hidden) {
    return;
  }
  const frame = (current.frame + 1) % current.frames;
  const started = performance.now();
  try {
    const data = await fetchData('/zenith/pose/' + current.token + '/' + frame + '/' + current.method);
    if (viewSession.clipPlayback !== play || play.generation !== state.generation) {
      return;
    }
    if (data.motion.token !== play.token || data.motion.frame !== frame || data.motion.method !== play.method) {
      throw Error('动作帧不匹配。');
    }
    motionAccepted(data);
    queueClip(play, Math.max(0, play.interval - (performance.now() - started)));
  } catch (error) {
    if (viewSession.clipPlayback === play) {
      releasedMotion(error, play.token);
      stopClip();
      status.textContent = error.message;
    }
  }
}

function toggleClip() {
  if (viewSession.clipPlayback) {
    stopClip();
    return;
  }
  const current = state.motion;
  if (!current || current.frames < 2 || !Number.isFinite(current.fps) || current.fps <= 0) {
    return;
  }
  viewSession.painter?.optics?.resetHistory();
  viewSession.clipPlayback = {token: current.token, method: current.method, generation: state.generation,
    interval: 1000 / Math.min(30, current.fps), timer: null};
  byId('motion-play').textContent = '暂停';
  queueClip(viewSession.clipPlayback, viewSession.clipPlayback.interval);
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

export {
  chooseFrame, chooseRecovered, motionAccepted, releasedMotion, selectMotion, stopClip,
  toggleClip
};
