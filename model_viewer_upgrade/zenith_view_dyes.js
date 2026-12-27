// 【模块职责】验证、选择、保存和恢复当前网格染色槽。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {byId, state, viewSession} from '/zenith-view-session.js';

function authoredSlotToken(mesh) {
  const motion = state.motion;
  return motion && mesh?.sourceSha256 && motion.authorDyeSource === mesh.sourceSha256
    ? motion.token : null;
}

function slotsMatchMotionMesh(slots, mesh) {
  return Boolean(slots?.motionToken && authoredSlotToken(mesh) === slots.motionToken &&
    mesh?.sourceSha256 === slots.mesh.sourceSha256 && mesh.triangles === slots.mesh.triangles);
}

function slotsMatchMesh(slots, mesh) {
  if (!slots || !mesh) {
    return false;
  }
  if (!slots.motionToken) {
    return !state.motion && slots.mesh === mesh;
  }
  return mesh === state.view?.source && slotsMatchMotionMesh(slots, mesh);
}

function clearSlots() {
  viewSession.dyeSelection++;
  state.dyeSlots = null;
  byId('slot-preset-file').value = '';
  for (const id of ['slot-preset-file', 'slot-preset-save', 'slot-preset-reset']) {
    byId(id).disabled = true;
  }
  byId('slot-dye-file').value = '';
  byId('slot-dye-active').checked = false;
  byId('slot-dye-active').disabled = true;
  byId('slot-dye-target').replaceChildren();
  byId('slot-dye-report').value = '未绑定作者材质槽';
}

function checkedSlots(data, mesh) {
  if (!mesh?.sourceSha256 || mesh.sourceSha256 !== data.meshSha256 || data.format !== 'zenith-author-slots-v1') {
    throw Error('材质槽与当前原始网格不匹配。');
  }
  if (!Array.isArray(data.slots) || data.slots.length < 2 || data.slots.length > 8 ||
      !Array.isArray(data.spans) || !data.spans.length || data.spans.length > 64) {
    throw Error('材质槽数量无效。');
  }
  if (new Set(data.slots).size !== data.slots.length ||
      data.slots.some(name => typeof name !== 'string' || !name.trim() || name.length > 48)) {
    throw Error('材质槽名称无效。');
  }
  let covered = 0;
  const used = new Set();
  for (const span of data.spans) {
    if (span.start !== covered || !Number.isSafeInteger(span.count) || span.count < 1 ||
        !Number.isSafeInteger(span.slot) || span.slot < 0 || span.slot >= data.slots.length) {
      throw Error('材质三角面区间不连续或无效。');
    }
    covered += span.count;
    used.add(span.slot);
  }
  if (covered !== mesh.triangles || used.size !== data.slots.length) {
    throw Error('材质槽未完整覆盖实际三角面。');
  }
  return {mesh, spans: data.spans};
}

async function loadSlots(event) {
  const file = event.target.files[0];
  const mesh = state.view?.source;
  const motionToken = authoredSlotToken(mesh);
  clearSlots();
  const selection = viewSession.dyeSelection;
  if (!file) {
    viewSession.painter?.draw();
    return;
  }
  try {
    if (file.size > 16384) {
      throw Error('材质槽文件过大。');
    }
    const bytes = await file.arrayBuffer();
    const data = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    const sidecar = Array.from(hash, value => value.toString(16).padStart(2, '0')).join('');
    if (selection !== viewSession.dyeSelection) {
      return;
    }
    const current = state.view?.source;
    if (motionToken ? authoredSlotToken(current) !== motionToken : current !== mesh || state.motion) {
      throw Error('加载期间已切换网格或动作。');
    }
    state.dyeSlots = {...checkedSlots(data, mesh), motionToken, sidecar,
      colors: data.slots.map(() => null), version: 0};
    for (const id of ['slot-preset-file', 'slot-preset-save', 'slot-preset-reset']) {
      byId(id).disabled = false;
    }
    byId('slot-dye-target').replaceChildren(...data.slots.map((name, index) => new Option(name, index)));
    byId('slot-dye-active').disabled = false;
    byId('slot-dye-report').value = '已绑定 ' + data.slots.length + ' 个作者槽（仅原始网格）';
  } catch (error) {
    if (selection !== viewSession.dyeSelection) {
      return;
    }
    byId('slot-dye-report').value = error.message;
  }
  viewSession.painter?.optics?.resetHistory();
  viewSession.painter?.draw();
}

function repaintSlots() {
  viewSession.painter?.optics?.resetHistory();
  viewSession.painter?.draw();
}

function showSlotColor(slots) {
  byId('slot-dye-color').value = slots.colors[Number(byId('slot-dye-target').value)] ?? '#ff00a0';
}

function changeSlot(id) {
  const slots = state.dyeSlots;
  if (!slots) {
    return;
  }
  slots.version++;
  if (id === 'slot-dye-target') {
    showSlotColor(slots);
  } else if (id === 'slot-dye-color' || byId('slot-dye-active').checked) {
    slots.colors[Number(byId('slot-dye-target').value)] = byId('slot-dye-color').value;
  }
  repaintSlots();
}

function saveSlotPreset() {
  const slots = state.dyeSlots;
  if (!slotsMatchMesh(slots, viewSession.painter?.renderedMesh)) {
    return;
  }
  const body = JSON.stringify({schema: 'zenith-author-dye-preset-v1', mesh: slots.mesh.sourceSha256,
    sidecar: slots.sidecar, colors: slots.colors, active: byId('slot-dye-active').checked});
  const url = URL.createObjectURL(new Blob([body], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'zenith-author-dye.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function resetSlotPreset() {
  const slots = state.dyeSlots;
  if (!slots) {
    return;
  }
  slots.version++;
  slots.colors.fill(null);
  byId('slot-dye-active').checked = false;
  showSlotColor(slots);
  repaintSlots();
}

async function importSlotPreset(file) {
  const slots = state.dyeSlots;
  if (!file || !slots) {
    return;
  }
  const request = ++slots.version;
  try {
    if (!file.size || file.size > 4096) {
      throw Error('预设大小无效。');
    }
    const doc = JSON.parse(await file.text());
    if (slots !== state.dyeSlots || slots.version !== request) {
      return;
    }
    if (!slotsMatchMesh(slots, viewSession.painter?.renderedMesh) ||
        doc.schema !== 'zenith-author-dye-preset-v1' ||
        doc.mesh !== slots.mesh.sourceSha256 || doc.sidecar !== slots.sidecar || typeof doc.active !== 'boolean' ||
        !Array.isArray(doc.colors) || doc.colors.length !== slots.colors.length ||
        doc.colors.some(c => c !== null && (typeof c !== 'string' || !/^#[0-9a-f]{6}$/.test(c)))) {
      throw Error('预设与当前作者网格或槽文件不匹配。');
    }
    slots.colors = doc.colors;
    byId('slot-dye-active').checked = doc.active;
    showSlotColor(slots);
    byId('slot-dye-report').value = '已应用同源外观预设。';
    repaintSlots();
  } catch (error) {
    if (slots === state.dyeSlots && slots.version === request) {
      byId('slot-dye-report').value = error.message;
    }
  }
}

async function decodeLodTexture(descriptor) {
  if (!descriptor) {
    return null;
  }
  const raw = Uint8Array.from(atob(descriptor.png), item => item.charCodeAt(0));
  const bitmap = await createImageBitmap(new Blob([raw], {type: 'image/png'}));
  const [width, height] = descriptor.size;
  if (bitmap.width !== width || bitmap.height !== height) {
    bitmap.close();
    throw Error('作者 LOD 纹理的实际尺寸不符。');
  }
  return bitmap;
}

function bindLodSlotDye(slots) {
  byId('author-lod-slot-controls').hidden = !slots;
  byId('author-lod-dye').checked = false;
  const select = byId('author-lod-dye-id');
  select.replaceChildren();
  if (slots) {
    for (const id of slots.ids) {
      select.add(new Option('作者槽 ' + id, id));
    }
  }
}

export {
  authoredSlotToken, bindLodSlotDye, changeSlot, clearSlots, decodeLodTexture, importSlotPreset,
  loadSlots, resetSlotPreset, saveSlotPreset, slotsMatchMesh, slotsMatchMotionMesh
};
