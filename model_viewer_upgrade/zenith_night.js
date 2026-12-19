// 【模块职责】用普通 WebGL 工作台和生产镜头渲染原创 HDR 发光体及深度前景。
// 【上游入口与下游输出】公开工坊页面控制光圈、焦距、曝光；输出实际可见帧。
// 【线程模型与不变量】事件触发重绘，无后台下载或原版资产写回。
// 【安全修改指南】原始发光体要保留亮度大于1；不能把预制圆图当做镜头验证。

import {ThinLens} from '/zenith-optics.js';

function paint(gl, location, rgba, depth) {
  gl.scissor(...location);
  gl.clearBufferfv(gl.COLOR, 0, rgba);
  gl.clearDepth(depth);
  gl.clear(gl.DEPTH_BUFFER_BIT);
}

export function nightScene(lens, gl, focus, aperture, exposure) {
  const width = gl.drawingBufferWidth;
  const height = gl.drawingBufferHeight;
  lens.use(true);
  gl.enable(gl.SCISSOR_TEST);
  paint(gl, [0, 0, width, height], [.002, .004, .009, 1], 1);
  // Original scene: lit windows and foreground railing; no prerecorded bokeh.
  for (let index = 0; index < 7; ++index) {
    const x = Math.floor(width * (.18 + .105 * index));
    const y = Math.floor(height * (.52 + .11 * Math.cos(index)));
    paint(gl, [x, y, 1, 1], [40 - 3 * index, 19, 2 + 2 * index, 1], 1);
  }
  paint(gl, [0, 35, width, 7], [.012, .015, .02, 1], 0);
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
    const lens = new ThinLens(gl, canvas.width, canvas.height, {hdr: true});
    const draw = () => {
      const [focus, aperture, exposure] = fields.map(element => Number(element.value));
      nightScene(lens, gl, focus, aperture, exposure / 100);
      report.value = 'RGBA16F · f/' + aperture + ' · 对焦 ' + focus + ' mm';
    };
    fields.forEach(field => field.addEventListener('input', draw));
    draw();
  } catch (error) {
    report.value = error.message;
  }
}

start();
