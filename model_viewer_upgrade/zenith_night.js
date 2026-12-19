// 【模块职责】用普通 WebGL 工作台和生产镜头渲染原创 HDR 发光体及深度前景。
// 【上游入口与下游输出】公开工坊页面控制光圈、焦距、曝光；输出实际可见帧。
// 【线程模型与不变量】事件触发重绘，无后台下载或原版资产写回。
// 【安全修改指南】原始发光体要保留亮度大于1；不能把预制圆图当做镜头验证。

import {ThinLens} from '/zenith-optics.js';
import {daylight} from '/zenith-daylight.js';

function paint(gl, location, rgba, depth) {
  gl.scissor(...location);
  gl.clearBufferfv(gl.COLOR, 0, rgba);
  gl.clearDepth(depth);
  gl.clear(gl.DEPTH_BUFFER_BIT);
}

function wallColor(light, amount) {
  const stone = [.012, .018, .028];
  return stone.map((base, i) => base + amount * light.fog[i]).concat(1);
}

function neighborhood(gl, width, height, street) {
  const light = daylight(street.minute);
  const ground = Math.floor(height * .30);
  paint(gl, [0, 0, width, height], [...light.sky, 1], 1);
  paint(gl, [0, 0, width, ground], wallColor(light, .38), .72);
  for (const [index, roof] of [.84, .74, .88, .79].entries()) {
    const x = Math.floor(width * (.07 + .23 * index)) + street.pan;
    const front = Math.floor(width * .225);
    const top = Math.floor(height * roof);
    paint(gl, [x, ground, front, top - ground], wallColor(light, .31 + index * .03), 1);
    paint(gl, [x, top - 2, front, 2], wallColor(light, .14), 1);
  }
  return light;
}

function emitters(gl, width, height, pan, weight) {
  if (weight <= 0) {
    return;
  }
  for (let index = 0; index < 7; ++index) {
    const x = Math.floor(width * (.18 + .105 * index)) + pan;
    const y = Math.floor(height * (.52 + .11 * Math.cos(index)));
    const glow = [40 - 3 * index, 19, 2 + 2 * index].map(channel => channel * weight);
    paint(gl, [x, y, 1, 1], [...glow, 1], 1);
  }
}

export function nightScene(lens, gl, focus, aperture, exposure, street = null) {
  const width = gl.drawingBufferWidth;
  const height = gl.drawingBufferHeight;
  lens.use(true);
  gl.enable(gl.SCISSOR_TEST);
  if (street) {
    const light = neighborhood(gl, width, height, street);
    emitters(gl, width, height, street.pan, light.lampWeight);
    paint(gl, [Math.floor(width * .50), 35, 5, Math.floor(height * .60)], wallColor(light, .1), 0);
    paint(gl, [0, 35, width, 7], wallColor(light, .17), 0);
  } else {
    paint(gl, [0, 0, width, height], [.002, .004, .009, 1], 1);
    emitters(gl, width, height, 0, 1);
    paint(gl, [0, 35, width, 7], [.012, .015, .02, 1], 0);
  }
  gl.disable(gl.SCISSOR_TEST);
  lens.render(focus, aperture, exposure);
}

function start() {
  const canvas = document.querySelector('#night');
  const report = document.querySelector('#night-report');
  if (!canvas) {
    return;
  }
  try {
    const gl = canvas.getContext('webgl2', {preserveDrawingBuffer: true});
    if (!gl) {
      throw Error('需要 WebGL2');
    }
    const fields = ['focus-distance', 'aperture', 'exposure'].map(id => document.getElementById(id));
    const street = document.querySelector('#street-mode');
    const clock = document.querySelector('#night-clock');
    const pan = document.querySelector('#night-pan');
    const lens = new ThinLens(gl, canvas.width, canvas.height, {hdr: true});
    const draw = () => {
      const [focus, aperture, exposure] = fields.map(element => Number(element.value));
      const enabled = street.checked;
      clock.disabled = !enabled;
      pan.disabled = !enabled;
      const minute = Number(clock.value);
      const scene = enabled ? {minute, pan: Number(pan.value)} : null;
      nightScene(lens, gl, focus, aperture, exposure / 100, scene);
      report.value = 'RGBA16F · f/' + aperture + ' · 对焦 ' + focus + ' mm';
    };
    [street, clock, pan, ...fields].forEach(field => field.addEventListener('input', draw));
    clock.addEventListener('input', () => {
      const minute = Number(clock.value);
      const hours = String(Math.floor(minute / 60)).padStart(2, '0');
      const minutes = String(minute % 60).padStart(2, '0');
      clock.setAttribute('aria-valuetext', hours + ':' + minutes);
    });
    draw();
  } catch (error) {
    report.value = error.message;
  }
}

start();
