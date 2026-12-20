/* 【模块职责】真实本机 60Hz 片段与原创躯干、头骨、视线的只读 WebGL 消费。
 * 【上游入口与下游输出】用户显式文件；独立画布输出原姿势或叠加，不改其他视图。
 * 【线程模型与不变量】单个播放器响应；锁定选帧和状态来自清洗后的本机数据。
 * 【安全修改指南】不把报告文本当代码；不写原始动作、数值或命中状态。 */
import {compileProgram} from '/zenith-optics.js';
import {bladeStamps, createTrailSurface, trackStamps} from '/zenith-trail-surface.js';
import {buildTrack, pitchRotate, rotated, visual, yawRotate} from '/zenith-life-pose.js';

const get = key => document.getElementById('life-' + key);
const SHA = /^[0-9a-f]{64}$/;
const BLUE = [.30, .70, .98];
const RED = [.95, .34, .27];
const GOLD = [1., .75, .18];
const GRID = [.27, .38, .50];
const LIMIT = 384 * 1024;
let data;
let rounds;
let comparison;
let track;
let stamps;
let groove;
let epoch = 0;
let raf = null;
let draw;

function requireView(condition) {
  if (!condition) {
    throw Error('本机动作记录格式或容量错误。');
  }
}

function vector(value, limit) {
  return Array.isArray(value) && value.length === 3 &&
    value.every(component => Number.isFinite(component) && Math.abs(component) <= limit);
}

function verify(data) {
  requireView(data.schema === 'kritika-life-replay-v1' && data.origin === 'DLR1-to-DUL1-native' && data.hz === 60);
  const digests = [data.clipSha256, data.nativeSha256, data.framesSha256];
  requireView(digests.every(value => typeof value === 'string' && SHA.test(value)));
  requireView(Array.isArray(data.frames) && data.frames.length >= 1 && data.frames.length <= 600);
  verifyFrames(data.frames, false);
  return data;
}

function verifyFrames(frames, round) {
  frames.forEach((frame, index) => {
    requireView(Number.isSafeInteger(frame.tick) && frame.tick >= 0 && frame.tick <= 5184000);
    requireView(frame.tick === frames[0].tick + index);
    requireView(typeof frame.sha256 === 'string' && SHA.test(frame.sha256));
    requireView(Array.isArray(frame.actors) && frame.actors.length === 2);
    for (const actor of frame.actors) {
      requireView(vector(actor.position, 32) && vector(actor.velocity, 64) && typeof actor.combat === 'boolean');
      if (round) {
        requireView(Number.isSafeInteger(actor.hp) && actor.hp >= 0 && actor.hp <= 10000 &&
          Number.isSafeInteger(actor.event) && actor.event >= 0 && actor.event <= 0xffffffff);
      }
    }
  });
}

function verifyRounds(record) {
  requireView(record.hz === 60 && record.rated === false && Array.isArray(record.rounds) &&
    record.rounds.length >= 1 && record.rounds.length <= 3600);
  let remaining = 3600;
  for (const {frames} of record.rounds) {
    requireView(Array.isArray(frames) && frames.length >= 1 && frames.length <= remaining && frames[0].tick === 1);
    remaining -= frames.length;
    verifyFrames(frames, true);
  }
  return record.rounds;
}

function verifyFork(record) {
  const tick = record.forkTick;
  requireView(record.rated === false && record.hz === 60 && Number.isInteger(tick) && tick >= 0 && tick < 5400);
  const digests = [record.tapeSha256, record.acceptedSha256];
  requireView(record.verifiedPrefixTicks === tick);
  requireView(digests.every(value => typeof value === 'string' && SHA.test(value)));
  const {original, branch} = record;
  const count = original.frames.length;
  requireView(count > 0 && count <= 601 && branch.frames.length === count);
  for (const {frames} of [original, branch]) {
    requireView(Array.isArray(frames) && frames[0].tick === Math.max(1, tick) && frames.at(-1).tick <= 5400);
    verifyFrames(frames, true);
    requireView(frames.every(frame => Number.isSafeInteger(frame.scores) && frame.scores >= 0));
  }
  requireView(!tick || original.frames[0].sha256 === branch.frames[0].sha256);
  return record;
}

function compareAt(index) {
  if (!comparison) {
    return;
  }
  const before = comparison.original.frames[index];
  const after = comparison.branch.frames[index];
  const health = row => row.actors.map(actor => actor.hp).join(' / ');
  const same = before.sha256 === after.sha256 ? '原生帧一致' : '原生帧不同';
  get('compare-status').value = 'Tick ' + before.tick + ' · 原局 HP ' + health(before) +
    ' · 分支 HP ' + health(after) + ' · ' + same;
}

function showFork(record) {
  comparison = verifyFork(record);
  get('fork-picker').hidden = false;
  get('side').value = 'original';
  if (record.sourceKind === 'live-branch-receipt') {
    const last = comparison.original.frames.at(-1).tick;
    get('source').value = '本机现场练习回执 · 共同前缀 ' + record.verifiedPrefixTicks +
      ' Tick · 仅显示共同区间 ' + record.forkTick + '–' + last + ' · 浏览器只核对格式';
  } else {
    get('source').value = '已导出本机对照 · 共同前缀 ' + record.verifiedPrefixTicks +
      ' Tick · 原录像 SHA-256 ' + record.tapeSha256 + ' · 浏览器只核对格式';
  }
  get('divergence').disabled = difference() < 0;
  setFrames(comparison.original);
}

function difference() {
  return comparison.original.frames.findIndex((row, i) => row.sha256 !== comparison.branch.frames[i].sha256);
}


function add(a, b) {
  return a.map((n, i) => n + b[i]);
}

function part(lines, a, b, rgb) {
  lines.push([a, rgb], [b, rgb]);
}

function boneRig(lines, actor) {
  const root = actor.position;
  const at = (x, y, z) => add(root, yawRotate(actor.heading, [x, y, z]));
  const aboveChest = (x, y, z) => {
    if (!actor.stopPitch) {
      return at(x, y, z);
    }
    const lean = pitchRotate(actor.stopPitch, [x, y - .56, z]);
    return at(lean[0], lean[1] + .56, lean[2]);
  };
  const chest = aboveChest(0, 1.04 + actor.breath, .02);
  const head = aboveChest(0, 1.42 + actor.breath, .02);
  const gaze = yawRotate(actor.heading, pitchRotate(actor.stopPitch, rotated(actor.q, [0, 0, .48])));
  part(lines, at(0, .56, 0), chest, RED);
  part(lines, chest, head, BLUE);
  part(lines, head, add(head, gaze), GOLD);
  part(lines, aboveChest(-.27, .98 + actor.breath, .02), aboveChest(.27, .98 + actor.breath, .02), BLUE);
  for (const side of [-1, 1]) {
    part(lines, at(side * .14, 0, 0), at(0, .56, 0), BLUE);
    part(lines, aboveChest(side * .27, .98 + actor.breath, .02), aboveChest(side * .36, .62, .02), BLUE);
  }
}

function cameraFrame(actors) {
  const first = actors[0].position;
  const second = actors[1].position;
  const x = (first[0] + second[0]) * .5;
  const z = (first[2] + second[2]) * .5;
  const radius = Math.max(2.6, Math.hypot(first[0] - second[0], first[2] - second[2]) * .8);
  return {x, z, radius, scale: .64 / radius};
}

function geometry(actors, {x, z, radius, scale}) {
  const lines = [];
  for (let i = -4; i <= 4; ++i) {
    const at = i * radius / 4;
    part(lines, [x + at, 0, z - radius], [x + at, 0, z + radius], GRID);
    part(lines, [x - radius, 0, z + at], [x + radius, 0, z + at], GRID);
  }
  for (const actor of actors) {
    boneRig(lines, actor);
  }
  const output = [];
  for (const [[px, y, pz], rgb] of lines) {
    const u = px - x;
    const v = pz - z;
    output.push((.90 * u + .43 * v) * scale, (y - .58 + .42 * (.43 * u - .90 * v)) * scale,
      (.43 * u - .90 * v) * scale * .24, ...rgb);
  }
  return new Float32Array(output);
}

const VS = '#version 300 es\nin vec3 point;in vec3 tint;out vec3 rgb;' +
  'void main(){gl_Position=vec4(point,1.);rgb=tint;}';
const FS = '#version 300 es\nprecision highp float;in vec3 rgb;out vec4 color;' +
  'void main(){color=vec4(rgb,1.);}';

function painter(canvas) {
  const gl = canvas.getContext('webgl2', {antialias: true, preserveDrawingBuffer: true});
  requireView(gl);
  const program = compileProgram(gl, VS, FS);
  const vertices = gl.createBuffer();
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
  ['point', 'tint'].forEach((name, i) => {
    const slot = gl.getAttribLocation(program, name);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, 3, gl.FLOAT, false, 24, 12 * i);
  });
  let terrain;
  return (actors, trail, tick, plane) => {
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(.067, .10, .16, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (plane) {
      terrain ??= createTrailSurface(gl);
      return terrain(plane, trail, tick);
    }
    if (actors) {
      const camera = cameraFrame(actors);
      let count = 0;
      if (trail) {
        terrain ??= createTrailSurface(gl);
        count = terrain(camera, trail, tick);
      }
      gl.useProgram(program);
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
      const buffer = geometry(actors, camera);
      gl.bufferData(gl.ARRAY_BUFFER, buffer, gl.STREAM_DRAW);
      gl.drawArrays(gl.LINES, 0, buffer.length / 6);
      return count;
    }
    return 0;
  };
}

function stop() {
  if (raf !== null) {
    cancelAnimationFrame(raf);
  }
  raf = null;
  get('play').textContent = '播放';
}

function render(index) {
  if (groove) {
    const enabled = get('trails').checked;
    const camera = {x: 0, z: 0, radius: groove.radius, scale: .75 / groove.radius};
    const marks = draw(null, enabled ? groove.marks : [], index, camera);
    get('frame').value = String(index);
    get('trail-status').value = '240 Hz 挂点 · 样本 ' + index + ' · 截至此帧实际穿越刻痕 ' + marks;
    return;
  }
  if (!data) {
    draw(null);
    return;
  }
  const frame = data.frames[index];
  const enabled = get('on').checked;
  const brakingOn = get('braking').checked;
  const actors = frame.actors.map((actor, i) => visual(actor, track[index][i], enabled, brakingOn));
  const trail = get('trails');
  const count = draw(actors, trail.checked && stamps, index);
  get('trail-status').value = trail.checked ? '截至此帧路径压痕：' + count : '';
  get('frame').value = String(index);
  const details = actors.map((actor, i) =>
    '席 ' + (i + 1) + ' Δ' + (actor.breath * 1000).toFixed(1) + ' mm／' +
    '模拟心率 ' + Math.round(actor.heart) + '／权重 ' + actor.weight);
  const health = (rounds || comparison) ? 'HP ' + frame.actors.map(actor => actor.hp).join(' / ') +
    ' · 事件 ' + frame.actors.map(actor => actor.event).join(' / ') + ' · ' : '';
  let brake = '';
  if (brakingOn) {
    brake = ' · 视觉减速前倾 ' + actors.map(actor => (actor.stopPitch * 180 / Math.PI).toFixed(2)).join(' / ') + '°';
  }
  compareAt(index);
  get('report').value = 'Tick ' + frame.tick + ' · ' + health + details.join(' · ') + brake;
}

function current() {
  render(Number(get('frame').value));
}

function freezeControls(frozen) {
  for (const key of ['on', 'braking', 'trails', 'frame', 'play', 'export']) {
    get(key).disabled = frozen;
  }
  get('export-status').value = '';
  get('on').checked = false;
  get('braking').checked = false;
  get('trails').checked = false;
  get('trail-status').value = '';
}

async function load(file) {
  const version = ++epoch;
  stop();
  data = null;
  groove = null;
  rounds = null;
  comparison = null;
  get('fork-picker').hidden = true;
  get('compare-status').value = '';
  get('divergence').disabled = true;
  get('round-picker').hidden = true;
  get('round').replaceChildren();
  track = null;
  stamps = null;
  draw(null);
  freezeControls(true);
  get('source').value = '';
  try {
    requireView(file && file.size >= 1 && file.size <= 2 * 1024 * 1024);
    const record = JSON.parse(await file.text());
    if (version !== epoch) {
      return;
    }
    if (record.schema === 'zenith-owned-socket-groove-v1') {
      loadGroove(record);
    } else if (record.schema === 'zenith-local-fork-view-v1') {
      showFork(record);
    } else if (record.schema === 'zenith-local-round-view-v1') {
      rounds = verifyRounds(record);
      rounds.forEach((_, index) => get('round').add(new Option('第 ' + (index + 1) + ' 局', index)));
      get('round-picker').hidden = false;
      get('source').value = '本机导出 · 离线练习不计分 · 浏览器只核对文件格式';
      setFrames(rounds[0]);
    } else {
      requireView(file.size <= LIMIT);
      verify(record);
      get('source').value = '真实练习时钟 60 Hz · DLR1 SHA-256 ' + record.clipSha256;
      setFrames(record);
    }
  } catch {
    if (version === epoch) {
      get('report').value = '本机记录无效，已清空。';
    }
  }
}

function loadGroove(record) {
  const {fps, radius, samples, sourceSha256, nativeSha256, bone} = record;
  requireView(fps === 240 && radius >= 1 && radius <= 12 && typeof radius === 'number');
  requireView(SHA.test(sourceSha256) && SHA.test(nativeSha256) && typeof bone === 'string' && bone.length <= 80);
  requireView(Array.isArray(samples) && samples.length >= 3 && samples.length <= 1025 &&
    samples.every(point => vector(point, 1024)));
  groove = {radius, marks: bladeStamps(samples, radius)};
  get('frame').max = String(samples.length - 1);
  get('frame').disabled = false;
  get('trails').disabled = false;
  get('report').value = '作者平地刻痕预览，仅显示挂点穿越；不读取角色根位置或战斗回放。';
  get('source').value = '本机 240 Hz 作者挂点导出 · 浏览器只核对文件格式';
  render(0);
}

function setFrames(record, index = 0) {
  stop();
  data = record;
  track = buildTrack(data.frames);
  stamps = trackStamps(data.frames);
  get('frame').max = String(data.frames.length - 1);
  freezeControls(false);
  if (comparison) {
    for (const key of ['on', 'braking', 'trails', 'export']) {
      const control = get(key);
      if (control) {
        control.disabled = true;
      }
    }
  }
  render(index);
}

function exportAuthorSelection() {
  const start = Number(get('frame').value);
  const seat = Number(get('export-seat').value);
  const count = Number(get('export-count').value);
  const status = get('export-status');
  if (!data || !Number.isInteger(start) || start < 0 || ![0, 1].includes(seat) ||
      !Number.isInteger(count) || count < 3 || count > 120 || start + 2 * (count - 1) >= data.frames.length) {
    status.value = '需要从当前 Tick 起的足量帧；未导出。';
    return;
  }
  const poses = [];
  const brakingOn = get('braking').checked;
  for (let i = 0; i < count; ++i) {
    const at = start + i * 2;
    const actor = data.frames[at].actors[seat];
    const result = visual(actor, track[at][seat], true, brakingOn);
    const pose = [actor.combat, result.breath, result.q];
    if (brakingOn) {
      pose.push(result.stopPitch);
    }
    poses.push(pose);
  }
  const version = brakingOn ? 'v2' : 'v1';
  const payload = JSON.stringify({schema: 'zenith-author-life-selection-' + version, fps: 30, poses});
  const url = URL.createObjectURL(new Blob([payload], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'author-life-selection.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  status.value = '已导出 ' + count + ' 个视觉姿势。';
}

function play() {
  if (raf !== null || !data) {
    stop();
    return;
  }
  const maximum = data.frames.length - 1;
  let first = Number(get('frame').value);
  if (first >= maximum) {
    first = 0;
  }
  const start = performance.now();
  get('play').textContent = '暂停';
  const advance = now => {
    const tick = Math.min(maximum, first + Math.floor(Math.max(0, now - start) * .06));
    render(tick);
    if (tick >= maximum) {
      stop();
    } else {
      raf = requestAnimationFrame(advance);
    }
  };
  raf = requestAnimationFrame(advance);
}

try {
  draw = painter(get('canvas'));
  draw(null);
  get('file').addEventListener('change', event => load(event.target.files[0]));
  get('frame').addEventListener('input', () => {
    stop();
    current();
  });
  get('round').addEventListener('change', () => setFrames(rounds[Number(get('round').value)]));
  get('side').addEventListener('change', () => {
    if (comparison) {
      const selection = get('side').value === 'branch' ? comparison.branch : comparison.original;
      setFrames(selection, Number(get('frame').value));
    }
  });
  get('divergence').addEventListener('click', () => {
    stop();
    if (comparison) {
      render(Math.max(0, difference()));
    }
  });
  get('on').addEventListener('change', current);
  get('braking').addEventListener('change', current);
  get('trails').addEventListener('change', current);
  get('play').addEventListener('click', play);
  get('export').addEventListener('click', exportAuthorSelection);
  window.addEventListener('pagehide', stop);
} catch (error) {
  get('report').value = error.message;
}
