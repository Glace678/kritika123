/* 【职责】窄屏可收起的 F9 性能 HUD。只在打开时采样和发少量同源探针。
 * 【上下游】自有道场真实绘制与 guard 应答→实际时间和可选本机 60 秒诊断下载。
 * 【不变量】队列只合并过时画面，不合并/丢弃操作；JSON 和 CSV 导出同一份冻结报告。
 * 【修改指南】未知值保持“未测”，导出不含名字、键值、坐标或网络地址。 */
import { Meter, frameGraphHeight } from "./perf_meter.js";
const by = (id) => document.getElementById(id);
const ownerUnavailable = "道场服务端摘要未响应；仍可查看本机观察。";
function clearOwnerNotice() {
  const notice = by("perf-notice");
  if (notice.textContent === ownerUnavailable) {
    notice.textContent = "";
  }
}
// A frozen numeric value has the same label until that particular metric changes.
function fixedLabel(places) {
  let previous, label = "—";
  return (value) => {
    if (!Object.is(value, previous)) {
      previous = value;
      label = Number.isFinite(value) ? value.toFixed(places) : "—";
    }
    return label;
  };
}
const frameRate = fixedLabel(1), roundTrip = fixedLabel(1), lowFrameRate = fixedLabel(1);
const drawCpu = fixedLabel(3), jitter = fixedLabel(3), failureRate = fixedLabel(1);
const matchedCanvas = fixedLabel(1), acknowledgment = fixedLabel(1);
const hudCost = fixedLabel(3), serverTick = fixedLabel(3);
const csvKeys = [
  "relative_second",
  "raf_intervals",
  "dojo_draws",
  "mean_raf_interval_ms",
  "mean_draw_cpu_ms",
];
function label(q) {
  if (q.median_rtt_ms === null) {
    if (q.http_failure_fraction === 1) {
      return "请求均失败";
    }
    return q.unmeasurable_http_replies > 0 ? "已有应答，暂无有效计时" : "尚无探针";
  }
  if (q.median_rtt_ms > 80 || q.http_failure_fraction > 0.01) {
    return "延迟或请求失败";
  }
  if (q.median_rtt_ms >= 35) {
    return "需留意";
  }
  return "正常";
}
function simple(s) {
  return (
    frameRate(s.raf_fps) +
    " rAF/s · RTT " +
    roundTrip(s.net.median_rtt_ms) +
    " ms · " +
    label(s.net)
  );
}
function detailed(s) {
  const q = s.net;
  const fail =
    q.http_failure_fraction === null ? null : q.http_failure_fraction * 100;
  return (
    "1% low " +
    lowFrameRate(s.raf_1pct_low_fps) +
    " · 道场 CPU " +
    drawCpu(s.cpu_draw_p50_ms) +
    " ms · 应用抖动 " +
    jitter(q.interarrival_jitter_ms) +
    " ms · HTTP 失败 " +
    failureRate(fail) +
    "%"
  );
}
function extended(s) {
  const server =
    s.authoritative_owner?.last_work_ms ??
    s.authoritative_owner?.last?.last_work_ms;
  return (
    "格挡→匹配画布 " +
    matchedCanvas(s.guard_ack_state_to_canvas_submit_p50_ms) +
    " ms · 应答 " +
    acknowledgment(s.guard_command_ack_p50_ms) +
    " ms · HUD P95 " +
    hudCost(s.hud_update_p95_ms) +
    " ms · 服务 tick " +
    serverTick(server) +
    " ms · GPU/显存/温度/按键到光子：未测"
  );
}
export class FrameGraph {
  constructor(context) {
    this.context = context;
    this.heights = new Float64Array(120);
    this.drawn = -1;
    if (context) {
      this.restore();
      context.canvas.addEventListener("contextrestored", () => this.restore());
    }
  }
  restore() {
    this.drawn = -1;
    this.context.strokeStyle = "#80d9bd";
    this.context.globalCompositeOperation = "copy";
  }
  draw(history) {
    const g = this.context;
    if (!g) {
      return;
    }
    const count = history.length, size = history.values.length;
    let slot = (history.next - count + size) % size;
    let changed = count !== this.drawn;
    const projected = history.graphHeights;
    for (let x = 0; x < count; ++x) {
      const y = projected ? projected[slot] : frameGraphHeight(history.values[slot]);
      changed ||= this.heights[x] !== y;
      this.heights[x] = y;
      if (++slot === size) {
        slot = 0;
      }
    }
    if (!changed) {
      return;
    }
    this.drawn = count;
    if (count < 2) {
      g.clearRect(0, 0, 120, 20);
      return;
    }
    g.beginPath();
    if (count) {
      g.moveTo(0, this.heights[0]);
    }
    for (let x = 1; x < count; ++x) {
      if (x + 1 < count && this.heights[x - 1] === this.heights[x] && this.heights[x] === this.heights[x + 1]) {
        continue;
      }
      g.lineTo(x, this.heights[x]);
    }
    g.stroke();
  }
}
function saveReport(s, format) {
  if (!s) {
    return;
  }
  const csv = format === "csv";
  const mime = csv ? "text/csv" : "application/json";
  const data = csv ? [
      csvKeys.join(","),
      ...s.observed_seconds.map((r) =>
        csvKeys.map((k) => r[k] ?? "").join(","),
      ),
    ].join("\r\n") : JSON.stringify(s, null, 2);
  const u = URL.createObjectURL(new Blob([data], { type: mime })),
    a = document.createElement("a");
  a.href = u;
  a.download = "p18-perf." + format;
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 1000);
}
class PerformanceHud {
  constructor(canvas, paint) {
    this.canvas = canvas;
    this.paint = paint;
    this.m = new Meter();
    this.lines = ["perf-line", "perf-detail", "perf-extended"].map((id) => {
      const element = by(id);
      const text = document.createTextNode(element.textContent);
      element.replaceChildren(text);
      return text;
    });
    this.lastLines = [null, null, null];
    this.graph = new FrameGraph(by("perf-graph").getContext("2d"));
    this.visibleMetrics = { net: {} };
    this.level = 0;
    this.observationEpoch = 0;
    this.probeId = 0;
    this.activeProbe = null;
    this.pending = null;
    this.frameScheduled = false;
    this.observer = 0;
    this.lastPaint = -Infinity;
    this.lastProbe = -Infinity;
    this.frozen = null;
    this.pendingReport = null;
    this.activeReport = null;
    this.reportLesson = 0;
    this.observe = this.observe.bind(this);
    this.canvasFrame = this.canvasFrame.bind(this);
    this.bind();
  }
  newLesson() {
    this.reportLesson++;
    clearOwnerNotice();
    this.activeReport?.abort();
    this.activeReport = null;
    this.pendingReport = null;
    this.observationEpoch++;
    this.stopProbe();
    this.pending = null;
    this.m.newLesson();
  }
  canvasFrame() {
    this.frameScheduled = false;
    const state = this.pending, requestedAt = this.pendingRequestedAt;
    this.pending = null;
    if (!state) {
      return;
    }
    const t = performance.now();
    this.paint(this.canvas, state);
    if (this.level && !document.hidden) {
      const end = performance.now();
      this.m.draw(end, end - t, state, requestedAt);
    }
  }
  submit(state, requestedAt = performance.now()) {
    const observation = this.guardObservation();
    // A hidden or disabled queue still draws the latest state, but it is not a visible drop.
    if (observation !== null && this.pending !== null && this.pendingObservation === observation) {
      this.m.replaced++;
    }
    this.pendingObservation = observation;
    this.pending = state;
    this.pendingRequestedAt = requestedAt;
    if (!this.frameScheduled) {
      this.frameScheduled = true;
      requestAnimationFrame(this.canvasFrame);
    }
  }
  guardObservation() {
    return this.level && !document.hidden ? this.observationEpoch : null;
  }
  guard(on, at, ack, observedAtDispatch) {
    if (observedAtDispatch !== null && observedAtDispatch === this.guardObservation()) {
      this.m.guardApplied(on, at, ack);
    }
  }
  async probe() {
    if (!this.level || document.hidden || this.activeProbe) {
      return;
    }
    const request = new AbortController();
    this.activeProbe = request;
    const timer = setTimeout(() => request.abort(), 800);
    const id = ++this.probeId, t0 = performance.now();
    let httpOk = false;
    try {
      const r = await fetch("perf-probe/" + id, {
        cache: "no-store",
        signal: request.signal,
      });
      httpOk = r.ok;
      if (!httpOk) {
        // The status is final; release its unobserved body before allowing the next probe.
        request.abort();
      }
      const reply = httpOk ? await r.json() : null;
      const t3 = performance.now();
      if (request !== this.activeProbe || document.hidden) {
        return;
      }
      if (reply && reply.sequence === id && this.m.net.accept(t0, reply.received_ms, reply.sending_ms, t3)) {
        return;
      }
      this.m.net.recordAttempt(httpOk);
    } catch (e) {
      if (request === this.activeProbe && !document.hidden) {
        this.m.net.recordAttempt(httpOk);
      }
    } finally {
      clearTimeout(timer);
      if (this.activeProbe === request) {
        this.activeProbe = null;
      }
    }
  }
  stopProbe() {
    const request = this.activeProbe;
    this.activeProbe = null;
    this.lastProbe = -Infinity;
    request?.abort();
  }
  line(index, text) {
    if (this.lastLines[index] !== text) {
      this.lines[index].data = text;
      this.lastLines[index] = text;
    }
  }
  paintHud(now) {
    const begin = performance.now(),
      s = this.m.display(this.visibleMetrics, this.level, now);
    this.line(0, simple(s));
    if (this.level >= 2) {
      this.line(1, detailed(s));
      this.graph.draw(this.m.raf);
    }
    if (this.level === 3) {
      this.line(2, extended(s));
    }
    const end = performance.now();
    this.m.hud.push(end - begin, end);
  }
  observe(now) {
    this.observer = 0;
    if (!this.level || document.hidden) {
      return;
    }
    this.m.frame(now);
    if (now - this.lastPaint >= 225) {
      this.paintHud(now);
      this.lastPaint = now;
    }
    if (now - this.lastProbe >= 350) {
      this.probe();
      this.lastProbe = now;
    }
    this.observer = requestAnimationFrame(this.observe);
  }
  set(to) {
    this.level = to;
    const pane = by("perf-hud");
    pane.hidden = !to;
    pane.dataset.level = String(to);
    by("perf-toggle").setAttribute("aria-pressed", String(Boolean(to)));
    by("perf-detail").hidden = to < 2;
    by("perf-graph").hidden = to < 2;
    by("perf-extended").hidden = to !== 3;
    if (this.observer) {
      cancelAnimationFrame(this.observer);
    }
    if (!this.level || document.hidden) {
      this.observationEpoch++;
      this.stopProbe();
      this.m.pause();
    }
    this.observer = 0;
    if (this.level && !document.hidden) {
      const now = performance.now();
      this.paintHud(now);
      this.lastPaint = now;
      this.observer = requestAnimationFrame(this.observe);
    }
  }
  report() {
    if (!this.pendingReport) {
      const lesson = this.reportLesson;
      this.pendingReport = this.refreshReport(lesson).finally(() => {
        if (lesson === this.reportLesson) {
          this.pendingReport = null;
        }
      });
    }
    return this.pendingReport;
  }
  async refreshReport(lesson) {
    const ownerAtRequest = this.m.owner;
    let owner = null, unavailable = false;
    const request = new AbortController();
    this.activeReport = request;
    const timer = setTimeout(() => request.abort(), 750);
    try {
      const response = await fetch("owner-perf", {
        cache: "no-store",
        signal: request.signal,
      });
      if (!response.ok) {
        request.abort(); // Release the unread failed response; do not wait for its body.
        throw new Error("Dojo owner report unavailable");
      }
      owner = await response.json();
    } catch {
      unavailable = true;
    } finally {
      clearTimeout(timer);
      if (this.activeReport === request) {
        this.activeReport = null;
      }
    }
    if (lesson !== this.reportLesson) {
      return;
    }
    if (unavailable) {
      by("perf-notice").textContent = ownerUnavailable;
    } else {
      clearOwnerNotice();
    }
    const now = performance.now();
    // A failed request cannot erase a live tick drawn while the report was in flight.
    if (owner || this.m.owner === ownerAtRequest) {
      this.m.observeOwner(owner, now);
    }
    this.frozen = this.m.snapshot(now);
    this.frozen.authoritative_owner = owner; // Export the actual reply, never a substituted live sample.
    by("perf-json").textContent = JSON.stringify(this.frozen, null, 2);
    by("perf-report").hidden = false;
    by("perf-report").open = true;
  }
  command(e) {
    e.preventDefault();
    const cmd = by("perf-command").value.trim();
    if (cmd === "/perf") {
      this.set((this.level + 1) % 4);
    }
    else if (cmd === "/perf report") {
      this.report();
    }
    else {
      by("perf-notice").textContent = "只接受 /perf 或 /perf report。";
      return;
    }
    by("perf-notice").textContent = cmd;
  }
  bind() {
    by("perf-toggle").onclick = () => this.set((this.level + 1) % 4);
    by("perf-form").onsubmit = (e) => this.command(e);
    by("perf-export-json").onclick = () => saveReport(this.frozen, "json");
    by("perf-export-csv").onclick = () => saveReport(this.frozen, "csv");
    document.addEventListener("keydown", (e) => {
      const reserved = e.defaultPrevented || e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey;
      if (e.code === "F9" && !e.repeat && !reserved) {
        e.preventDefault();
        this.set((this.level + 1) % 4);
      }
    });
    document.addEventListener("visibilitychange", () => this.set(this.level));
  }
}
export function performanceHud(canvas, paint) {
  return new PerformanceHud(canvas, paint);
}
