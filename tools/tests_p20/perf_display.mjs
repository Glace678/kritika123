// 【职责】复核完整采样图的每个坐标，以及可见热数据与冻结报告的一致性。
// 【上下游】以假绘图笔记录生产 FrameGraph；不更改浏览器刷新频率或阈值。
// 【不变量】重复画面可复用，发生任何坐标变化都重画，水平段不增删像素。
// 【复核】node tools/tests_p20/perf_display.mjs；真实 F9 另测。
import assert from "node:assert/strict";
import { Meter, Ring } from "../../model_viewer_upgrade/p18_sparring/perf_meter.js";
import { FrameGraph } from "../../model_viewer_upgrade/p18_sparring/perf_hud.js";

const pen = {
  draws: 0, points: [],
  beginPath() {},
  clearRect() { this.points = []; },
  moveTo(x, y) { this.points.push([x, y]); },
  lineTo(x, y) { this.points.push([x, y]); },
  stroke() { this.draws++; }
};
const meter = new Meter(), graph = new FrameGraph(pen), ring = new Ring(120);
const view = { net: {} };

function checkTrace(points, values) {
  let p = 0;
  for (let x = 0; x < values.length; ++x) {
    while (p + 1 < points.length && points[p + 1][0] <= x) {
      p++;
    }
    const [a, ya] = points[p], [b, yb] = points[p + 1] ?? points[p];
    const y = b === a ? ya : ya + (yb - ya) * (x - a) / (b - a);
    assert.equal(y, 19 - Math.min(18, values[x] / 3));
  }
}

for (let i = 0; i < 452; i++) {
  const delta = i < 150 ? 18 : 13 + ((i % 17) * (i % 3));
  ring.push(delta);
  meter.raf.push(delta);
  meter.draws.push(delta / 9);
  meter.hud.push(delta / 100);
  graph.draw(ring);
  const drawn = pen.draws;
  graph.draw(ring);
  assert.equal(pen.draws, drawn);
  checkTrace(pen.points, ring.chronological());
  meter.net.accept(i * 17, i * 17 + 2, i * 17 + 3, i * 17 + 9);
  meter.display(view, 3);
  const report = meter.current();
  for (const key of Object.keys(view).filter(k => k !== "net")) {
    assert.deepEqual(report[key], view[key]);
  }
  for (const key of Object.keys(view.net)) {
    assert.deepEqual(report.net[key], view.net[key]);
  }
}
console.log("frame graph: all x/y coordinates, scrolling/steady traces, and report-to-display equality pass");
