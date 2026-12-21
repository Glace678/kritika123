// 【模块职责】连接帧节拍、日光控制和帧状态反馈。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {PreviewFrameLoop} from '/zenith-frame-mpc.js';
import {byId, state, viewSession} from '/zenith-view-session.js';

function daylightControls() {
  let timer;
  const setting = byId('daylight');
  const minute = byId('day-minute');
  const cycle = byId('day-cycle');
  const restart = () => {
    clearInterval(timer);
    minute.disabled = !setting.checked;
    cycle.disabled = !setting.checked;
    if (setting.checked && cycle.checked) {
      const start = performance.now();
      const first = Number(minute.value);
      timer = setInterval(() => {
        // Derive from elapsed time instead of losing minutes when the tab is suspended.
        minute.value = String((first + Math.floor((performance.now() - start) / 2000)) % 1440);
        if (state.scene === 'mesh') {
          viewSession.painter?.draw();
        }
      }, 2000);
    }
    viewSession.painter?.draw();
  };
  for (const node of [setting, minute, cycle]) {
    node.addEventListener('input', restart);
  }
}

function frameControls(view) {
  const mode = byId('optic-profile').value;
  const base = Number(byId('optic-scale').value);
  if (!byId('frame-mpc').checked || document.hidden || state.scene !== 'mesh' || byId('studio-camera').checked) {
    return null;
  }
  if (!view.count || !view.opticSources || (mode !== 'spatial' && mode !== 'combined') || base < .6) {
    return null;
  }
  const ceiling = Math.min(base, Number(byId('frame-thermal-cap').value));
  return {ceiling, budget: Number(byId('frame-budget').value), sparks: !view.sharedHistory(),
    allowFrameInterval: byId('frame-interval-fallback').checked};
}

function frameStatus(value) {
  const report = byId('frame-mpc-report');
  if (!value) {
    report.value = '关闭，或等待可用的空间重建与 ≥60% 手动比例。';
    return;
  }
  const ratio = Math.round(value.particles.actualScale * 100);
  const particles = '近 ' + value.particles.near + '／远 ' + value.particles.far;
  const source = value.source + '（GPU ' + value.gpuCount + ' 帧）';
  const cpu = 'CPU 提交 ' + value.cpu.toFixed(2) + ' ms';
  let interval = '';
  if (value.interval !== null) {
    interval = '，浏览器帧间隔 ' + value.interval.toFixed(2) + ' ms';
  }
  report.value = '3D ' + ratio + '%，' + particles + '，' + cpu + interval + '，时序 ' + value.frames + '/30，' + source;
}

function installFrameLoop(view) {
  view.frameLoop = new PreviewFrameLoop(view.gl, {
    options: () => frameControls(view),
    draw: () => {
      view.frameParticles = null;
      view.draw();
      return view.frameParticles;
    },
    report: frameStatus
  });
  const redraw = () => {
    view.frameLoop.sync();
    view.draw();
  };
  for (const key of ['frame-mpc', 'frame-budget', 'frame-thermal-cap', 'frame-interval-fallback',
    'optic-profile', 'optic-scale',
    'studio-camera', 'frame-history-combine', 'optic-temporal']) {
    byId(key).addEventListener('change', () => {
      view.optics?.resetHistory();
      redraw();
    });
  }
  document.addEventListener('visibilitychange', () => {
    view.optics?.resetHistory();
    view.frameLoop.sync();
    if (byId('optic-idle-reclaim').checked && !view.reclaimIdleOptics()) {
      view.draw();
    }
  });
  window.addEventListener('pagehide', () => {
    view.pageSuspended = true;
    view.frameLoop.stop();
    view.reclaimIdleOptics();
  });
  window.addEventListener('pageshow', () => {
    view.pageSuspended = false;
    if (byId('optic-idle-reclaim').checked && !view.reclaimIdleOptics()) {
      view.frameLoop.sync();
      view.draw();
    }
  });
  view.canvas.addEventListener('webglcontextlost', () => view.frameLoop.stop());
}

export {daylightControls, frameControls, installFrameLoop};
