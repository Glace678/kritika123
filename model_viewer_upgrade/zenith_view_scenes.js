// 【模块职责】装载已选网格、切换场景并渲染当前预览。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {
  activeLodPose, bindLodPoses, cameraChanged, playLodOnce, stopLodPlayback, updateCameraLod
} from '/zenith-view-camera.js';
import {bindLodSlotDye, clearSlots, decodeLodTexture} from '/zenith-view-dyes.js';
import {clearFaceForLoad, drawFace, setFaceForPose} from '/zenith-view-faces.js';
import {stopClip} from '/zenith-view-motion.js';
import {byId, metrics, scope, state, status, viewSession} from '/zenith-view-session.js';
import {fetchData} from '/zenith-view-wire.js';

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
  if (viewSession.painter) {
    viewSession.painter.upload(mesh);
  }
  viewSession.shadows?.mesh(mesh);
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

function accepted(data, bitmap = null, meshVersion = 'refined') {
  viewSession.painter?.setAuthorTexture(bitmap);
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

function beginLoadGeneration() {
  const generation = ++state.generation;
  clearSlots();
  clearFaceForLoad();
  state.motion = null;
  state.file = null;
  byId('subdivide').disabled = true;
  byId('motion-frame').disabled = true;
  byId('motion-play').disabled = true;
  byId('motion-method').disabled = true;
  return generation;
}

async function selectFile(event, lod = false) {
  stopClip();
  const file = event.target.files[0];
  if (!file) {
    return;
  }
  const generation = beginLoadGeneration();
  byId('motion-clock').value = '尚未加载动作';
  status.textContent = '正在核验本机网格…';
  if (lod || state.view?.lod) {
    if (viewSession.demoMesh) {
      accepted({source: viewSession.demoMesh, refined: null});
    }
    byId('author-lod-control').hidden = true;
  }
  try {
    const data = await fetchData(lod ? '/zenith/author-lod' : '/zenith/inspect', file);
    const bitmap = await decodeLodTexture(data.lodTexture);
    if (generation !== state.generation) {
      bitmap?.close();
      return;
    }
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
    byId(key).addEventListener('input', () => viewSession.painter?.draw());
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
  viewSession.painter?.frameLoop?.sync();
  viewSession.painter?.reclaimIdleOptics();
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

export {
  accepted, beginLoadGeneration, bindMeshFiles, refineFile, renderMesh, switchScene, unpack
};
