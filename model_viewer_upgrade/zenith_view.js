// 【模块职责】把真实工坊按钮接到相机、网格、配色、动作与照片功能，保留启动顺序。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {readOpticsSources} from '/zenith-render.js';
import {bindShadow} from '/zenith-shadow.js';
import {cameraChanged} from '/zenith-view-camera.js';
import {
  changeSlot, clearSlots, importSlotPreset, loadSlots, resetSlotPreset, saveSlotPreset
} from '/zenith-view-dyes.js';
import {drawFace} from '/zenith-view-faces.js';
import {daylightControls, installFrameLoop} from '/zenith-view-feedback.js';
import {
  chooseFrame, chooseRecovered, selectMotion, stopClip, toggleClip
} from '/zenith-view-motion.js';
import {
  choosePhotoAction, takeShutter, takeStyledFrame, takeTemporalPhoto, updatePhotoActions
} from '/zenith-view-photo.js';
import {accepted, bindMeshFiles, refineFile, renderMesh, switchScene} from '/zenith-view-scenes.js';
import {byId, state, status, viewSession} from '/zenith-view-session.js';
import {GeometryViewport} from '/zenith-view-viewport.js';
import {fetchData} from '/zenith-view-wire.js';

function bindAuthorMotionControls() {
  byId('motion-play').addEventListener('click', toggleClip);
  byId('author-gpu-dqs').addEventListener('change', () => viewSession.painter?.draw());
}

function bindPhotoAndDyeControls() {
  daylightControls();
  byId('photo-action').addEventListener('change', choosePhotoAction);
  for (const light of ['photo-key', 'photo-rim', 'photo-catch']) {
    byId(light).addEventListener('input', () => viewSession.painter?.draw());
  }
  viewSession.shadows = bindShadow();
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
}

function bindMeshAndMotionControls() {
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
}

function bindCameraControls() {
  const controls = ['outline', 'meshlet', 'rotation', 'tilt', 'roll',
    'studio-camera', 'studio-focal', 'studio-x', 'studio-y', 'studio-z',
    'dof', 'focus', 'dye', 'dye1', 'dye2', 'dye3', 'mesh-face', 'mesh-face-angle'];
  for (const key of controls) {
    byId(key).addEventListener('input', cameraChanged);
  }
  for (const key of ['dye-transport', 'target1', 'target2', 'target3']) {
    byId(key).addEventListener('input', cameraChanged);
  }
  byId('optic-shift').addEventListener('input', () => viewSession.painter?.draw());
  byId('optic-shift-mode').addEventListener('change', () => {
    viewSession.painter?.optics?.resetHistory();
    viewSession.painter?.draw();
  });
  for (const key of ['optic-profile', 'optic-scale', 'optic-temporal', 'optic-target-budget',
    'optic-orbit', 'optic-horizon', 'optic-idle-reclaim']) {
    byId(key).addEventListener('change', () => viewSession.painter?.draw());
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

function controls() {
  bindPhotoAndDyeControls();
  bindMeshAndMotionControls();
  bindCameraControls();
}

async function start() {
  controls();
  try {
    viewSession.painter = new GeometryViewport(byId('mesh-canvas'));
    installFrameLoop(viewSession.painter);
    readOpticsSources().then(sources => {
      viewSession.painter.opticSources = sources;
      byId('optic-profile').disabled = byId('studio-camera').checked;
      viewSession.painter.frameLoop.sync();
    }).catch(error => {
      byId('optic-report').value = error.message;
    });
  } catch (error) {
    status.textContent = error.message;
  }
  try {
    const data = await fetchData('/zenith/sample');
    const access = await fetchData('/zenith/recovery-status');
    viewSession.photoEntries = (await fetchData('/zenith/expressions')).entries;
    updatePhotoActions();
    byId('recover-motion').hidden = !access.enabled;
    byId('temporal-photo-controls').hidden = !access.temporalPhoto;
    viewSession.demoMesh = data.source;
    if (state.generation === 0 && state.scene === 'mesh') {
      accepted(data);
      if (viewSession.painter) {
        status.textContent = '本机几何预览已就绪。可打开已持有的 FE126 网格。';
      }
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

start();
