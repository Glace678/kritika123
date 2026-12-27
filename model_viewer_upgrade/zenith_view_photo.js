// 【模块职责】执行单帧、时序与摄影棚快门，管理已选动作。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {clearFaceForLoad, setFaceForPose} from '/zenith-view-faces.js';
import {motionAccepted, releasedMotion, stopClip} from '/zenith-view-motion.js';
import {unpack} from '/zenith-view-scenes.js';
import {byId, photoMotions, state, viewSession} from '/zenith-view-session.js';
import {GeometryViewport} from '/zenith-view-viewport.js';
import {fetchData} from '/zenith-view-wire.js';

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
    try {
      if (state.motion !== motion) {
        return;
      }
      const canvas = byId('temporal-picture');
      const context = canvas.getContext('2d');
      if (!context) {
        throw Error('无法建立时序照片画布。');
      }
      context.drawImage(image, 0, 0);
      canvas.hidden = false;
      report.value = data.mode + ' · 历史像素 ' + data.historyPixels;
    } finally {
      image.close();
    }
  } catch (error) {
    if (state.motion === motion) {
      report.value = error.message;
    }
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
  if (!state.motion || state.scene !== 'mesh' || !viewSession.painter) {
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
  for (const item of viewSession.photoEntries) {
    const option = new Option(item.label, item.id);
    option.disabled = !photoMotions.has(item.id);
    select.append(option);
  }
  select.disabled = !viewSession.photoEntries.some(item => photoMotions.has(item.id));
  select.value = state.motion?.photoAction || '';
  byId('photo-action-report').value = viewSession.photoEntries.length + ' 条动作 · ' +
    photoMotions.size + ' 条机主剪辑已绑定';
}

async function choosePhotoAction(event) {
  const action = event.target.value;
  const selected = photoMotions.get(action);
  if (!selected) {
    return;
  }
  stopClip();
  const generation = ++state.generation;
  clearFaceForLoad();
  try {
    const data = await fetchData('/zenith/pose/' + selected.token + '/' + selected.frame + '/' + selected.method);
    if (generation === state.generation) {
      motionAccepted(data);
    }
  } catch (error) {
    if (generation !== state.generation) {
      return;
    }
    if (error.motionGone) {
      releasedMotion(error, selected.token);
      photoMotions.delete(action);
    }
    setFaceForPose(null, '所选动作尚未载入，未复用上一帧的脸部材质。');
    updatePhotoActions();
    if (!error.motionGone) {
      byId('photo-action').value = '';
    }
    byId('photo-action-report').value = error.message;
  }
}

export {choosePhotoAction, takeShutter, takeStyledFrame, takeTemporalPhoto, updatePhotoActions};
