// 【模块职责】为两个作者工坊提供同一可复现的天气时间轴。
// 【上游入口与下游输出】接受活动时间，输出雨量、雾和积湿三个维度。
// 【线程模型与不变量】纯函数，不调度帧，不写布局或用户数据。
// 【安全修改指南】这是作者场景，不推断原版主城天气状态。
// 作者循环：与昼夜共用可见页时钟。雨滴先停，墙雾接着消散，湿路最后复干。
function weatherRamp(seconds, from, until) {
  const t = Math.max(0, Math.min(1, (seconds - from) / (until - from)));
  return t * t * (3 - 2 * t);
}

export function percent(value) {
  return Math.round(value * 100) + '%';
}

export function authoredWeather(elapsed) {
  const seconds = elapsed % 12;
  return {
    rain: .85 * weatherRamp(seconds, 1, 3) * (1 - weatherRamp(seconds, 5, 6.5)),
    mist: .75 * weatherRamp(seconds, 1.4, 4) * (1 - weatherRamp(seconds, 6, 8)),
    wetness: .95 * weatherRamp(seconds, 1.7, 4.5) * (1 - weatherRamp(seconds, 6, 11)),
  };
}
