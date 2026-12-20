// 【模块职责】用普通 WebGL 工作台和生产镜头渲染原创 HDR 发光体及深度前景。
// 【上游入口与下游输出】公开工坊页面控制光圈、焦距、曝光；输出实际可见帧。
// 【线程模型与不变量】默认单次绘制，用户自主开启天气或日时钟才在可见页短步更新。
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

function mistColor(color, light, rain, distance) {
  if (!rain) {
    return color;
  }
  const transmission = Math.exp(-rain * .026 * distance);
  return color.slice(0, 3).map((value, index) => {
    return value * transmission + light.fog[index] * (1 - transmission);
  }).concat(1);
}

function wetStreet(gl, width, ground, street, light) {
  const wetness = street.wetness;
  const widthScale = width * .0002;
  const bands = 16;
  for (let row = 0; row < bands; row += 1) {
    const lower = Math.floor(ground * row / bands);
    const upper = Math.floor(ground * (row + 1) / bands);
    const normal = 1 - (row + .5) / bands;
    const fresnel = .02 + .98 * (1 - normal) ** 5;
    wetRoadBand(gl, [0, lower, width, upper - lower], light, wetness * fresnel);
  }
  if (light.lampWeight <= 0) {
    return;
  }
  for (let lamp = 0; lamp < 7; lamp += 1) {
    const x = Math.floor(width * (.18 + .105 * lamp)) + street.pan;
    lampReflection(gl, x, ground, widthScale, light, wetness, lamp);
  }
}

function wetRoadBand(gl, rectangle, light, reflectance) {
  const dry = wallColor(light, .38).slice(0, 3);
  const rgb = dry.map((channel, index) => channel * (1 - reflectance) + light.sky[index] * reflectance);
  paint(gl, rectangle, [...rgb, 1], .72);
}

function lampReflection(gl, x, ground, widthScale, light, wetness, lamp) {
  for (let band = 0; band < 5; band += 1) {
    const height = Math.max(1, Math.floor(ground / 27));
    const y = Math.floor(ground * .79) - band * height;
    const half = Math.max(1, Math.floor((2 + 2 * band) * widthScale));
    const falloff = .55 / (1 + .45 * band * band);
    const glow = light.lamp.map(value => .008 + value * wetness * falloff * (1 - lamp * .065));
    paint(gl, [x - half, y, 2 * half, height], [...glow, 1], .72);
  }
}

function rainStreaks(gl, width, height, street, light) {
  const count = Math.round(34 * street.rain);
  const time = Math.floor(street.elapsed * 108);
  const glow = light.fog.map(channel => Math.min(.55, .055 + .57 * channel)).concat(1);
  for (let drop = 0; drop < count; drop += 1) {
    const x = (drop * 109 + 17 * (time % 13)) % width;
    const y = ((drop * 197 - time * (2 + drop % 3)) % height + height) % height;
    paint(gl, [x, y, 1, 4 + drop % 5], glow, .61);
  }
}

function neighborhood(gl, width, height, street) {
  const light = daylight(street.minute);
  const ground = Math.floor(height * .30);
  paint(gl, [0, 0, width, height], mistColor([...light.sky, 1], light, street.mist, 30), 1);
  paint(gl, [0, 0, width, ground], wallColor(light, .38), .72);
  if (street.wetness) {
    wetStreet(gl, width, ground, street, light);
  }
  for (const [index, roof] of [.84, .74, .88, .79].entries()) {
    const x = Math.floor(width * (.07 + .23 * index)) + street.pan;
    const front = Math.floor(width * .225);
    const top = Math.floor(height * roof);
    const facade = mistColor(wallColor(light, .31 + index * .03), light, street.mist, 14 + 7 * index);
    paint(gl, [x, ground, front, top - ground], facade, 1);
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
    if (street.rain) {
      rainStreaks(gl, width, height, street, light);
    }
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

// 作者循环：与昼夜共用可见页时钟。雨滴先停，墙雾接着消散，湿路最后复干。
function weatherRamp(seconds, from, until) {
  const t = Math.max(0, Math.min(1, (seconds - from) / (until - from)));
  return t * t * (3 - 2 * t);
}

function percent(value) {
  return Math.round(value * 100) + '%';
}

function authoredWeather(elapsed) {
  const seconds = elapsed % 12;
  return {
    rain: .85 * weatherRamp(seconds, 1, 3) * (1 - weatherRamp(seconds, 5, 6.5)),
    mist: .75 * weatherRamp(seconds, 1.4, 4) * (1 - weatherRamp(seconds, 6, 8)),
    wetness: .95 * weatherRamp(seconds, 1.7, 4.5) * (1 - weatherRamp(seconds, 6, 11)),
  };
}

function liveStreetControls(fields, draw) {
  let frame = null;
  let last = null;
  let elapsed = 0;
  let minute = Number(fields.clock.value);
  let automatic = false;
  const enabled = () => fields.street.checked && !document.hidden
    && (automatic || fields.live.checked || Number(fields.rain.value) > 0);

  function next(stamp) {
    frame = null;
    if (!enabled()) {
      last = null;
      return;
    }
    const delta = Math.max(0, (stamp - (last ?? stamp)) / 1000);
    if (last === null || delta >= 1 / 15) {
      advance(Math.min(delta, .2));
      last = stamp;
      draw(elapsed);
    }
    frame = requestAnimationFrame(next);
  }

  function advance(seconds) {
    elapsed += seconds;
    if (automatic || fields.live.checked) {
      minute = (minute + seconds * 30) % 1440;
      fields.clock.value = String(Math.floor(minute));
      describeClock(fields.clock);
    }
  }

  function sync() {
    stop();
    minute = Number(fields.clock.value);
    const selected = fields.street.checked && fields.weather.checked;
    if (automatic !== selected || !fields.street.checked || (!selected && Number(fields.rain.value) === 0)) {
      elapsed = 0;
    }
    automatic = selected;
    draw(elapsed);
    resume();
  }

  function stop() {
    if (frame !== null) {
      cancelAnimationFrame(frame);
    }
    frame = last = null;
  }

  function resume() {
    if (enabled() && frame === null) {
      frame = requestAnimationFrame(next);
    }
  }

  document.addEventListener('visibilitychange', () => {
    stop();
    resume();
  });
  document.addEventListener('freeze', stop);
  document.addEventListener('resume', resume);
  window.addEventListener('pagehide', stop);
  window.addEventListener('pageshow', resume);
  return sync;
}

function describeClock(clock) {
  const time = Number(clock.value);
  const hours = String(Math.floor(time / 60)).padStart(2, '0');
  const minutes = String(time % 60).padStart(2, '0');
  clock.setAttribute('aria-valuetext', hours + ':' + minutes);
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
    const live = document.querySelector('#street-live');
    const rain = document.querySelector('#street-rain');
    const weather = document.querySelector('#street-weather');
    const weatherReport = document.querySelector('#street-weather-report');
    const lens = new ThinLens(gl, canvas.width, canvas.height, {hdr: true});
    const draw = elapsed => {
      const [focus, aperture, exposure] = fields.map(element => Number(element.value));
      const enabled = street.checked;
      clock.disabled = !enabled;
      pan.disabled = !enabled;
      panes.disabled = !enabled;
      live.disabled = !enabled;
      const automatic = enabled && weather.checked;
      weather.disabled = !enabled;
      rain.disabled = !enabled || automatic;
      const manual = Number(rain.value) / 100;
      let cloud = {rain: manual, mist: manual, wetness: manual};
      if (automatic) {
        cloud = authoredWeather(elapsed);
      }
      weatherReport.value = '';
      if (automatic) {
        weatherReport.value = '降雨 ' + percent(cloud.rain) + ' · 墙雾 ' + percent(cloud.mist)
          + ' · 路面湿度 ' + percent(cloud.wetness);
      }
      const minute = Number(clock.value);
      const scene = enabled
        ? {minute, pan: Number(pan.value), panes: panes.checked, ...cloud, elapsed}
        : null;
      nightScene(lens, gl, focus, aperture, exposure / 100, scene);
      report.value = 'RGBA16F · f/' + aperture + ' · 对焦 ' + focus + ' mm';
      displayPhotometry(lighting, minute, scene?.panes === true);
    };
    const sync = liveStreetControls({street, clock, live, rain, weather}, draw);
    [street, clock, panes, pan, live, rain, weather, ...fields]
      .forEach(field => field.addEventListener('input', sync));
    clock.addEventListener('input', () => describeClock(clock));
    sync();
  } catch (error) {
    report.value = error.message;
  }
}

start();
