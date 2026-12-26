/* 【模块职责】显示本机原生逐帧道场记录，不接触服务器或已有快照。
 * 【上游入口与下游输出】显式文件选择提供受限 JSON；画布、时间轴和来源文字为输出。
 * 【线程模型与不变量】一条播放循环；旧文件、关闭或损坏输入不会留下叠加。
 * 【安全修改指南】文件仅作为严格限定字段的数据；不当作 HTML、命令或可联网路径。 */
import {DojoWire} from '/zenith-dojo-wire.js';

const MAX_FILE = 256 * 1024;
const MAX_STRIKE_FILE = 2 * 1024 * 1024;
const SHA = /^[0-9a-f]{64}$/;
const field = id => document.getElementById('dojo-' + id);
const toggle = field('overlay');
const warning = field('warning');
const slider = field('tick');
const button = field('play');
let view = null;
let data = null;
let request = null;
let selected = 0;
let epoch = 0;

function requireRecord(valid) {
  if (!valid) {
    throw Error('记录格式不完整或超限；没有显示线框。');
  }
}

function count(value, max) {
  return Number.isSafeInteger(value) && value >= 0 && value <= max;
}

function verifySeat(seat) {
  const {position, dash, guard, cast, evade} = seat;
  requireRecord(Array.isArray(position) && position.length === 3);
  requireRecord(position.every(value => Number.isFinite(value) && Math.abs(value) <= 32));
  requireRecord(count(dash, 5) && count(guard, 3));
  requireRecord(typeof cast === 'boolean' && typeof evade === 'boolean');
}

function verifyDefense(row) {
  if (row === null) {
    return;
  }
  const {result, hpBefore, hpAfter} = row;
  requireRecord(['hit', 'parried', 'unconfirmed'].includes(result));
  requireRecord(count(hpBefore, 10000) && count(hpAfter, 10000));
  requireRecord(result !== 'hit' || hpBefore > hpAfter);
  requireRecord(result !== 'parried' || hpBefore === hpAfter);
}

function boundedVector(row, width, cap) {
  return Array.isArray(row) && row.length === width &&
    row.every(value => Number.isFinite(value) && Math.abs(value) <= cap);
}

function verifyInterval(value) {
  requireRecord(value === null || (boundedVector(value, 2, 1) && value[0] >= 0 && value[0] <= value[1]));
}

function verifyStrike(frame) {
  const strikes = frame.strikes;
  requireRecord(Array.isArray(strikes) && strikes.length <= 2);
  for (const strike of strikes) {
    requireRecord(count(strike.caster, 1) && frame.seats[strike.caster].cast);
    requireRecord(['hit', 'protected', 'miss', 'matched-no-score', 'unconfirmed'].includes(strike.outcome));
    requireRecord(Array.isArray(strike.samples) && strike.samples.length <= 10);
    strike.samples.forEach((row, offset) => {
      requireRecord(row.last === frame.tick - offset && (row.first === row.last || row.first === row.last - 1));
      for (const vector of [row.anchor, row.relativeFrom, row.relativeTo]) {
        requireRecord(boundedVector(vector, 3, 32));
      }
      verifyInterval(row.vertical);
      verifyInterval(row.horizontal);
      const closest = row.closest;
      requireRecord(closest === null || Number.isFinite(closest) && closest >= 0 && closest <= 1);
      requireRecord(typeof row.matched === 'boolean' && typeof row.protected === 'boolean');
    });
  }
}

function checkRecord(raw) {
  const source = raw.source;
  const limits = raw.limits;
  const v2 = raw.schema === 'kritika-dojo-overlay-v2';
  const defense = raw.schema === 'kritika-dojo-overlay-defense-v1';
  const strikes = raw.schema === 'kritika-dojo-overlay-strikes-v1';
  requireRecord((strikes || defense || v2 || raw.schema === 'kritika-dojo-overlay-v1') &&
    raw.scope === 'native offline arena playback only');
  if (strikes || v2 || (defense && limits?.relativeCast !== undefined)) {
    requireRecord(Array.isArray(limits?.relativeCast) && limits.relativeCast.length === 2);
    requireRecord(limits.relativeCast.every(value => Number.isFinite(value) && value >= .1 && value <= 4));
  }
  const accepted = defense || strikes;
  const kind = accepted ? 'accepted-input-to-DUL1' : 'DLR1-to-DUL1';
  const original = accepted ? source?.recordingSha256 : source?.clipSha256;
  requireRecord(source?.kind === kind && source.hz === 60);
  requireRecord([original, source.nativeSha256, source.replaySha256].every(value => SHA.test(value)));
  requireRecord(limits?.contactRim === .38 && limits.hitObb === false && limits.hurtCapsule === false);
  requireRecord(Array.isArray(raw.frames) && raw.frames.length > 0 && raw.frames.length <= 600);
  const first = raw.frames[0].tick;
  raw.frames.forEach((frame, index) => {
    requireRecord(count(frame.tick, 5184000) && frame.tick === first + index);
    requireRecord(typeof frame.replaySha256 === 'string' && SHA.test(frame.replaySha256));
    requireRecord(Array.isArray(frame.seats) && frame.seats.length === 2);
    if (defense) {
      verifyDefense(frame.defense);
    }
    for (const seat of frame.seats) {
      verifySeat(seat);
      if (v2 || defense || strikes) {
        requireRecord(count(seat.armor, 60) && typeof seat.score === 'boolean');
      }
    }
    if (strikes) {
      verifyStrike(frame);
    }
  });
  return raw;
}

function findWarnings(raw) {
  const windows = [];
  if (raw.schema !== 'kritika-dojo-overlay-defense-v1') {
    return windows;
  }
  let end = 0;
  for (const {tick, defense, seats} of raw.frames) {
    if (!defense || defense.warningTick === undefined) {
      continue;
    }
    const start = defense.warningTick;
    requireRecord(count(start, tick) && start > end && start >= raw.frames[0].tick && tick - start === 22);
    requireRecord(seats[1].cast && ['hit', 'parried'].includes(defense.result));
    windows.push({start, tick});
    end = tick;
  }
  return windows;
}

function stop() {
  if (request !== null) {
    cancelAnimationFrame(request);
  }
  request = null;
  button.textContent = '播放';
}

function defenseText(row) {
  if (!row) {
    return [];
  }
  const {result, hpBefore, hpAfter} = row;
  if (result === 'parried') {
    return ['招架成功 · HP ' + hpBefore + ' → ' + hpAfter];
  }
  if (result === 'hit') {
    return ['受击 −' + (hpBefore - hpAfter) + ' HP · HP ' + hpBefore + ' → ' + hpAfter];
  }
  return ['本帧未确认受击或招架'];
}

function strikeText(strikes) {
  const names = {hit: '命中', protected: '受保护', miss: '挥空', 'matched-no-score': '有重叠但无得分',
    unconfirmed: '无可核对的样本'};
  const interval = value => value ? '[' + value.map(number => number.toFixed(3)).join(', ') + ']' : '无';
  return strikes.map(row => {
    const found = row.samples.find(sample => sample.matched) || row.samples[0];
    const span = found ? ' · 样本 ' + found.first + '→' + found.last + ' · 竖 ' + interval(found.vertical) +
      ' 横 ' + interval(found.horizontal) : '';
    const protection = row.samples.filter(sample => sample.protected).map(sample => sample.last);
    const protectedAt = protection.length ? ' · 防护 Tick ' + protection.join('/') : '';
    return '席 ' + (row.caster + 1) + ' ' + names[row.outcome] + ' [' + row.samples.length + ' 个样本]' +
      span + protectedAt;
  });
}

function render(index) {
  if (!data) {
    view?.draw(null);
    return;
  }
  const frame = data.frames[index];
  selected = index;
  slider.value = String(index);
  const poses = frame.seats.map((seat, i) => '席 ' + (i + 1) + ' Dash=' + seat.dash + ' Guard=' + seat.guard);
  const millis = (frame.tick / 60 * 1000).toFixed(3);
  const tag = toggle.checked ? '显示' : '关闭';
  const defenseRow = data.schema === 'kritika-dojo-overlay-defense-v1' ? frame.defense : null;
  const strikes = data.schema === 'kritika-dojo-overlay-strikes-v1' ? frame.strikes : [];
  field('report').value = [
    'Tick ' + frame.tick + ' · ' + millis + ' ms', ...poses, ...defenseText(defenseRow), ...strikeText(strikes),
    '线框 ' + tag
  ].join(' · ');
  if (toggle.checked) {
    const bounds = data.schema !== 'kritika-dojo-overlay-v1' && data.limits.relativeCast;
    const active = warning.checked &&
      data.windows.some(span => span.start <= frame.tick && frame.tick < span.tick);
    view?.draw(frame, data.limits.contactRim, bounds, active, strikes);
  } else {
    view?.draw(null);
  }
}

async function load(file) {
  const version = ++epoch;
  stop();
  data = null;
  toggle.checked = warning.checked = false;
  warning.disabled = toggle.disabled = slider.disabled = button.disabled = true;
  view?.draw(null);
  field('source').value = '';
  field('report').value = '正在读取本机记录；旧时间轴已清空。';
  try {
    requireRecord(file && file.size > 0 && file.size <= MAX_STRIKE_FILE);
    const raw = JSON.parse(await file.text());
    requireRecord(raw.schema === 'kritika-dojo-overlay-strikes-v1' || file.size <= MAX_FILE);
    const verified = checkRecord(raw);
    const windows = findWarnings(verified);
    if (version !== epoch) {
      return;
    }
    data = {...verified, windows};
    warning.disabled = !windows.length;
    slider.max = String(data.frames.length - 1);
    toggle.disabled = slider.disabled = button.disabled = false;
    const source = data.source;
    const origin = source.recordingSha256 ? '已接收动作 ' + source.recordingSha256 : 'DLR1 ' + source.clipSha256;
    field('source').value = '离线原生 · ' + origin + ' · ABI ' + source.nativeSha256;
    render(0);
  } catch {
    if (version === epoch) {
      field('report').value = '记录无效或超限，线框已清空。';
    }
  }
}

function play() {
  if (request !== null) {
    stop();
    return;
  }
  if (!data) {
    return;
  }
  const from = selected === data.frames.length - 1 ? 0 : selected;
  const start = performance.now();
  button.textContent = '暂停';
  function tick(now) {
    const next = Math.min(data.frames.length - 1, from + Math.floor((now - start) * .06));
    render(next);
    if (next >= data.frames.length - 1) {
      stop();
    } else {
      request = requestAnimationFrame(tick);
    }
  }
  request = requestAnimationFrame(tick);
}

// The record reader and the link to the live room do not need a GPU.
function toggleWire() {
  if (toggle.checked && !view) {
    try {
      view = new DojoWire(field('canvas'));
    } catch (error) {
      toggle.checked = false;
      render(selected);
      field('report').value += ' · ' + error.message;
      return;
    }
  }
  render(selected);
}

field('file').addEventListener('change', event => load(event.target.files[0]));
toggle.addEventListener('change', toggleWire);
warning.addEventListener('change', () => render(selected));
slider.addEventListener('input', () => {
  stop();
  render(Number(slider.value));
});
button.addEventListener('click', play);
window.addEventListener('pagehide', stop);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stop();
  }
});
