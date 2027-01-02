// 【模块职责】管理授权脸部风格预览和二维色板。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {prepareFace} from '/zenith-face-style.js';
import {byId, metrics, scope, state, status, viewSession} from '/zenith-view-session.js';

function matchingFace(mesh) {
  const binding = state.material;
  const sourceVersion = byId('mesh-version').value === 'source';
  if (binding && binding.mesh === mesh && binding.pose === state.motion && sourceVersion) {
    return binding;
  }
  return null;
}

function faceMode() {
  return !byId('studio-camera').checked && byId('optic-profile').value === 'legacy';
}

function updateFaceControls(mesh, failure = '') {
  const binding = matchingFace(mesh);
  const ready = Boolean(binding) && faceMode() && !failure;
  const toggle = byId('mesh-face');
  toggle.disabled = !ready;
  byId('mesh-face-angle').disabled = !ready || !toggle.checked;
  let label = state.materialStatus;
  if (binding && !faceMode()) {
    label = '原预览模式下才启用脸部材质。';
  } else if (state.material && !binding) {
    label = '只支持获准的原始 LBS 网格。';
  }
  byId('mesh-face-report').value = failure || label;
}

function selectedFaceStyle(mesh) {
  const binding = matchingFace(mesh);
  if (!binding || !byId('mesh-face').checked || !faceMode()) {
    return null;
  }
  const layer = Number(byId('mesh-face-angle').value) / 15;
  if (!Number.isInteger(layer) || layer < 0 || layer >= 24) {
    throw RangeError('脸部光向超出范围。');
  }
  return {binding, layer};
}

function clearFaceForLoad() {
  state.material = null;
  state.materialStatus = '等待当前本机动作的脸部材质核验。';
  viewSession.painter?.draw();
}

function setFaceForPose(binding, statusText) {
  state.material = binding;
  state.materialStatus = statusText;
  if (!binding) {
    byId('mesh-face').checked = false;
  }
  viewSession.painter?.draw();
}

async function loadFaceForPose(data) {
  const generation = state.generation;
  try {
    const binding = await prepareFace(data);
    if (generation === state.generation && state.view === data) {
      if (binding) {
        setFaceForPose(binding, '本机授权脸部材质已核验 · 仅原创几何。');
      } else {
        setFaceForPose(null, '这段剪辑没有可用的本机脸部材质许可。');
      }
    }
  } catch (error) {
    if (generation === state.generation && state.view === data) {
      setFaceForPose(null, error.message);
    }
  }
}

let faceBuffer = null;
let faceBufferContext = null;

function colorize(out, offset, distance, twoSoftness, debug) {
  let blend = Math.max(0, Math.min(1, .5 + distance / twoSoftness));
  blend = blend * blend * (3 - 2 * blend);
  if (debug) {
    out[offset] = 35 + 220 * blend;
    out[offset + 1] = 120 + 90 * (1 - blend);
    out[offset + 2] = 230 - 102 * blend;
    return;
  }
  out[offset] = 84 + 159 * blend;
  out[offset + 1] = 92 + 115 * blend;
  out[offset + 2] = 130 + 53 * blend;
}

function faceImage(context, data, angle, softness, debug) {
  const phase = ((angle + 360) % 360) * data.frames / 360;
  const first = Math.floor(phase);
  const factor = phase - first;
  const second = (first + 1) % data.frames;
  const size = data.width * data.height;
  const image = context.createImageData(data.width, data.height);
  const out = image.data;
  const firstOffset = first * size;
  const secondOffset = second * size;
  const oneMinusFactor = 1 - factor;
  const twoSoftness = 2 * softness;
  for (let index = 0; index < size; index += 1) {
    if (data.inside[index]) {
      const left = data.distance.getFloat32(4 * (firstOffset + index), true);
      const right = data.distance.getFloat32(4 * (secondOffset + index), true);
      const offset = index * 4;
      colorize(out, offset, left * oneMinusFactor + right * factor, twoSoftness, debug);
      out[offset + 3] = 255;
    }
  }
  return image;
}

function drawFace() {
  if (!state.atlas) {
    return;
  }
  const data = state.atlas;
  const canvas = byId('sdf-canvas');
  const context = canvas.getContext('2d');
  if (!faceBuffer) {
    faceBuffer = document.createElement('canvas');
    faceBufferContext = faceBuffer.getContext('2d');
  }
  if (faceBuffer.width !== data.width || faceBuffer.height !== data.height) {
    faceBuffer.width = data.width;
    faceBuffer.height = data.height;
  }
  const angle = Number(byId('azimuth').value);
  const mixSize = Number(byId('softness').value);
  faceBufferContext.putImageData(
    faceImage(context, data, angle, mixSize, byId('field').checked),
    0,
    0
  );
  context.fillStyle = '#0a1520';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = 'high';
  const side = Math.min(canvas.width, canvas.height) * .92;
  context.drawImage(faceBuffer, (canvas.width - side) / 2, (canvas.height - side) / 2, side, side);
  metrics.value = angle + '° · ' + data.frames + ' 方向 · ' + data.width + '² 精确像素距离';
  scope.value = '原创示意 · 角度循环';
  status.textContent = '源掩码采用精确欧氏距离；过渡使用相邻方向插值。';
}

export {
  clearFaceForLoad, drawFace, loadFaceForPose, selectedFaceStyle, setFaceForPose,
  updateFaceControls
};
