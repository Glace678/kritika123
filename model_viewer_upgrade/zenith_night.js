// 【模块职责】用普通 WebGL 工作台和生产镜头渲染原创 HDR 发光体及深度前景。
// 【上游入口与下游输出】公开工坊页面控制光圈、焦距、曝光；输出实际可见帧。
// 【线程模型与不变量】事件触发重绘，无后台下载或原版资产写回。
// 【安全修改指南】原始发光体要保留亮度大于1；不能把预制圆图当做镜头验证。

import {ThinLens} from '/zenith-optics.js';
import {daylight, photometry} from '/zenith-daylight.js';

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
  if (street.panes) {
    paneRows(gl, width, height, street.pan, light.lamp);
  }
  return light;
}

function paneRows(gl, width, height, pan, lamp) {
  const outer = [0.007, 0.010, 0.017, 1];
  const pane = lamp.map(channel => channel * 0.36).concat(1);
  for (let building = 0; building < 4; ++building) {
    const left = Math.floor(width * (.07 + .23 * building)) + pan;
    for (const horizontal of [.045, .125]) {
      const x = left + Math.floor(width * horizontal);
      const y = Math.floor(height * (.38 + .045 * (building % 2)));
      paint(gl, [x, y, 24, 18], outer, .72);
      paint(gl, [x + 2, y + 2, 9, 14], pane, .72);
      paint(gl, [x + 13, y + 2, 9, 14], pane, .72);
    }
  }
}

function emitters(gl, width, height, pan, weight, authoredLamp) {
  if (weight <= 0) {
    return;
  }
  for (let index = 0; index < 7; ++index) {
    const x = Math.floor(width * (.18 + .105 * index)) + pan;
    const y = Math.floor(height * (.52 + .11 * Math.cos(index)));
    const glow = emitterColor(index, weight, authoredLamp);
    paint(gl, [x, y, 1, 1], [...glow, 1], 1);
  }
}

function emitterColor(index, weight, authoredLamp) {
  if (authoredLamp) {
    const intensity = (40 - 3 * index) / 0.43;
    return authoredLamp.map(channel => channel * intensity);
  }
  return [40 - 3 * index, 19, 2 + 2 * index].map(channel => channel * weight);
}

export function nightScene(lens, gl, focus, aperture, exposure, street = null) {
  const width = gl.drawingBufferWidth;
  const height = gl.drawingBufferHeight;
  lens.use(true);
  gl.enable(gl.SCISSOR_TEST);
  if (street) {
    const light = neighborhood(gl, width, height, street);
    const authoredLamp = street.panes ? light.lamp : null;
    emitters(gl, width, height, street.pan, light.lampWeight, authoredLamp);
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

function displayPhotometry(output, minute, enabled) {
  output.value = '';
  if (enabled) {
    try {
      output.value = describeLighting(minute);
    } catch (error) {
      output.value = '模型光度数据不可用：' + error.message;
    }
  }
}

function describeLighting(minute) {
  const reading = photometry(minute);
  const sky = reading.zenithCctKelvin === null ? '超出估算域' : Math.round(reading.zenithCctKelvin) + ' K';
  return '模型照度 ' + Math.round(reading.diffuseLux) + ' lx · 天顶相关色温 ' + sky
    + ' · 窗灯 ' + reading.lampKelvin + ' K';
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
    const lighting = document.querySelector('#night-lighting');
    const panes = document.querySelector('#street-panes');
    const pan = document.querySelector('#night-pan');
    const lens = new ThinLens(gl, canvas.width, canvas.height, {hdr: true});
    const draw = () => {
      const [focus, aperture, exposure] = fields.map(element => Number(element.value));
      const enabled = street.checked;
      clock.disabled = !enabled;
      pan.disabled = !enabled;
      panes.disabled = !enabled;
      const minute = Number(clock.value);
      const scene = enabled ? {minute, pan: Number(pan.value), panes: panes.checked} : null;
      nightScene(lens, gl, focus, aperture, exposure / 100, scene);
      report.value = 'RGBA16F · f/' + aperture + ' · 对焦 ' + focus + ' mm';
      displayPhotometry(lighting, minute, scene?.panes === true);
    };
    [street, clock, panes, pan, ...fields].forEach(field => field.addEventListener('input', draw));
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
