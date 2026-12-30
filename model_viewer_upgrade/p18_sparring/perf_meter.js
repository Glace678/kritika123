/* 【职责】120 帧热环、60 次请求窗口及至多 60 秒聚合；不记录键值或身份。
 * 【上下游】毫秒单调时钟、真实提交与应用探针→本机诊断。网络抖动按 RFC 3550 §6.4.1。
 * 【不变量】HTTP 请求失败不是 IP/UDP 丢包；无物理来源的量为 null，不从 FPS 猜 GPU。
 * 【修改指南】不可把下一次 rAF 当成扫描输出或把单次系统时钟差当成晶振漂移。 */
export class Ring {
  constructor(n) {
    this.values = new Float64Array(n);
    this.order = new Float64Array(n);
    this.times = new Float64Array(n);
    this.next = 0;
    this.length = 0;
    this.total = 0;
  }
  lower(value, length) {
    let low = 0, high = length;
    while (low < high) {
      const mid = (low + high) >>> 1;
      if (this.order[mid] < value) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    return low;
  }
  push(value, at = performance.now()) {
    if (!Number.isFinite(value)) {
      return;
    }
    const size = this.values.length;
    if (this.length < size) {
      const slot = this.lower(value, this.length);
      this.order.copyWithin(slot + 1, slot, this.length);
      this.order[slot] = value;
      this.length++;
    } else {
      const old = this.values[this.next];
      if (old !== value) {
        this.replaceSorted(old, value);
      }
      this.total -= old;
    }
    this.times[this.next] = at;
    this.values[this.next] = value;
    this.next = (this.next + 1) % size;
    this.total += value;
  }
  // Remove the oldest successful RTT when its matching attempt leaves the 60-request window.
  dropOldest() {
    if (!this.length) {
      return;
    }
    const slot = (this.next - this.length + this.values.length) % this.values.length;
    const value = this.values[slot];
    const sorted = this.lower(value, this.length);
    this.order.copyWithin(sorted, sorted + 1, this.length);
    this.length--;
    this.total = this.length ? this.total - value : 0;
  }
  // Drop old observations from both the time-ordered and percentile views.
  expire(cutoff) {
    const size = this.values.length;
    if (this.length && this.times[(this.next + size - 1) % size] <= cutoff) {
      this.length = 0;
      this.total = 0;
    }
    while (this.length) {
      const first = this.times[(this.next - this.length + size) % size];
      if (first > cutoff) {
        return first;
      }
      this.dropOldest();
    }
    return Infinity;
  }
  replaceSorted(old, value) {
    const oldSlot = this.lower(old, this.length);
    let newSlot = this.lower(value, this.length);
    if (value > old) {
      newSlot--;
      this.order.copyWithin(oldSlot, oldSlot + 1, newSlot + 1);
    } else {
      this.order.copyWithin(newSlot + 1, newSlot, oldSlot);
    }
    this.order[newSlot] = value;
  }

  forEachChronological(visit) {
    let slot = (this.next - this.length + this.values.length) % this.values.length;
    for (let index = 0; index < this.length; index++) {
      visit(this.values[slot], index);
      slot = (slot + 1) % this.values.length;
    }
  }
  chronological() {
    const values = new Array(this.length);
    this.forEachChronological((value, index) => {
      values[index] = value;
    });
    return values;
  }
  sorted() {
    return Array.from(this.order.subarray(0, this.length));
  }
  quantile(q) {
    if (!this.length) {
      return null;
    }
    return this.order[Math.max(0, Math.ceil(q * this.length) - 1)];
  }
}
// The graph projection never replaces a raw interval or quantile.
export function frameGraphHeight(value) {
  return 19 - Math.min(18, value / 3);
}

class FrameIntervals extends Ring {
  constructor() {
    super(120);
    this.graphHeights = new Float64Array(this.values.length);
  }
  push(value, at) {
    const slot = this.next;
    super.push(value, at);
    if (this.next !== slot) {
      this.graphHeights[slot] = frameGraphHeight(value);
    }
  }
}

class Minutes {
  constructor() {
    this.seconds = new Int32Array(60).fill(-1);
    this.frames = new Uint32Array(60);
    this.draws = new Uint32Array(60);
    this.cpu = new Float64Array(60);
    this.delta = new Float64Array(60);
  }
  add(t, frame, draw, cpu, delta) {
    const sec = Math.floor(t / 1000),
      idx = sec % 60;
    if (this.seconds[idx] !== sec) {
      this.seconds[idx] = sec;
      this.frames[idx] = 0;
      this.draws[idx] = 0;
      this.cpu[idx] = 0;
      this.delta[idx] = 0;
    }
    this.frames[idx] += frame;
    this.draws[idx] += draw;
    this.cpu[idx] += cpu;
    this.delta[idx] += delta;
  }
  export(now) {
    const end = Math.floor(now / 1000),
      rows = [];
    for (let j = Math.max(0, end - 59); j <= end; j++) {
      const i = j % 60;
      if (this.seconds[i] !== j) {
        continue;
      }
      rows.push({
        relative_second: j - end,
        raf_intervals: this.frames[i],
        dojo_draws: this.draws[i],
        mean_raf_interval_ms: this.frames[i]
          ? this.delta[i] / this.frames[i]
          : null,
        mean_draw_cpu_ms: this.draws[i] ? this.cpu[i] / this.draws[i] : null,
      });
    }
    return rows;
  }
}
export class Probes {
  constructor() {
    this.answers = new Ring(60);
    this.measured = new Uint8Array(this.answers.values.length);
    this.rtt = new Ring(60);
    this.lastMeasuredAt = -Infinity;
    this.resetClock();
  }
  recordAttempt(httpOk, measured = false, at = performance.now()) {
    const attempts = this.answers;
    const slot = attempts.next;
    if (attempts.length === attempts.values.length && this.measured[slot]) {
      this.rtt.dropOldest();
      if (this.best?.slot === slot) {
        // The 60-request window can evict an anchor well before it is 60 seconds old.
        this.best = null;
        this.drift = null;
      }
    }
    if (!this.rtt.length) {
      this.resetClock();
    }
    this.measured[slot] = Number(measured);
    attempts.push(Number(httpOk), at);
  }
  resetClock() {
    this.lastTransit = null;
    this.jitter = 0;
    this.best = null;
    this.offset = null;
    this.drift = null;
  }
  expire(cutoff) {
    const first = this.answers.expire(cutoff);
    this.rtt.expire(cutoff);
    if (!this.rtt.length) {
      this.resetClock();
    } else if (this.best && this.best.received <= cutoff) {
      this.best = null;
      this.drift = null;
    }
    return first;
  }
  fail() {
    this.recordAttempt(false);
  }
  accept(t0, t1, t2, t3) {
    if (![t0, t1, t2, t3].every(Number.isFinite) || t2 < t1 || t3 < t0) {
      return false;
    }
    const elapsed = t3 - t0;
    const delay = elapsed - (t2 - t1);
    const arrivalTransit = t3 - t2;
    const middle = t0 + elapsed * 0.5;
    const offset = (t1 - t0) * 0.5 + (t2 - t3) * 0.5;
    // The HTTP response can succeed even when its clock values cannot measure a round trip.
    if (delay < 0 || ![delay, arrivalTransit, middle, offset].every(Number.isFinite)) {
      return false;
    }
    if (t3 - this.lastMeasuredAt >= 60000) {
      this.resetClock();
    }
    this.lastMeasuredAt = t3;
    const slot = this.answers.next;
    this.recordAttempt(true, true, t3);
    this.rtt.push(delay, t3);
    if (this.lastTransit !== null) {
      this.jitter +=
        (Math.abs(arrivalTransit - this.lastTransit) - this.jitter) / 16;
    }
    this.lastTransit = arrivalTransit;
    this.offset = offset;
    if (this.best === null || middle - this.best.t >= 60000) {
      // A slope between two old samples does not belong to the next clock window.
      this.best = { slot, t: middle, received: t3, rtt: delay, ms: this.offset };
      this.drift = null;
    } else if (middle - this.best.t >= 5000 && delay <= this.best.rtt + 3) {
      this.drift = ((offset - this.best.ms) * 1e6) / (middle - this.best.t);
    }
    return true;
  }
  data() {
    const count = this.answers.length;
    const miss = count - this.answers.total;
    return {
      probe_samples: count,
      http_failure_fraction: count ? miss / count : null,
      unmeasurable_http_replies: this.answers.total - this.rtt.length,
      median_rtt_ms: this.rtt.quantile(0.5),
      interarrival_jitter_ms: this.rtt.length > 1 ? this.jitter : null,
      clock_offset_change_ms:
        this.rtt.length > 1 && this.best && this.offset !== null ? this.offset - this.best.ms : null,
      clock_rate_estimate_ppm: this.rtt.length > 1 ? this.drift : null,
      wire_packet_loss: null,
      scope: "same-origin loopback HTTP; no wire loss inference",
    };
  }
}
// Describe clock precision independently of the measured paints. Never adjust observed durations.
function sourceClock() {
  let previous = performance.now();
  let smallest = Infinity;
  for (let i = 0; i < 2048; i++) {
    const now = performance.now();
    if (now > previous) {
      smallest = Math.min(smallest, now - previous);
    }
    previous = now;
  }
  return {
    cross_origin_isolated: globalThis.crossOriginIsolated === true,
    smallest_observed_positive_step_ms: Number.isFinite(smallest) ? smallest : null,
  };
}
export class Meter {
  constructor() {
    this.raf = new FrameIntervals();
    this.draws = new Ring(120);
    this.hud = new Ring(120);
    this.input = new Ring(60);
    this.acks = new Ring(60);
    this.net = new Probes();
    this.minute = new Minutes();
    this.last = null;
    this.nextExpiry = 0;
    this.ownerAt = -Infinity;
    this.replaced = 0;
    this.drawn = 0;
    this.armed = null;
    this.owner = null;
  }
  frame(t) {
    if (this.last !== null) {
      const v = t - this.last;
      // A visible long frame is a stall, not a pause. Hidden epochs reset last in pause().
      if (Number.isFinite(v) && v > 0) {
        this.raf.push(v, t);
        this.minute.add(t, 1, 0, 0, v);
      }
    }
    this.last = t;
  }
  draw(t, cpu, state, requestedAt = t) {
    if (state.perf_owner) {
      this.observeOwner(state.perf_owner, t);
    }
    this.draws.push(cpu, t);
    this.minute.add(t, 0, 1, cpu, 0);
    this.drawn++;
    // A snapshot requested before the acknowledgement may describe an older identical pose.
    if (this.armed && requestedAt >= this.armed.ack && state.player_guard === this.armed.on) {
      this.input.push(t - this.armed.at, t);
      this.armed = null;
    }
  }
  pause() {
    // A hidden or disabled HUD cannot witness the first matching visible canvas.
    this.last = null;
    this.armed = null;
  }
  newLesson() {
    // Accepted actions and matching paints belong to one lesson; frame/HTTP/HUD histories do not.
    this.acks = new Ring(60);
    this.input = new Ring(60);
    this.armed = null;
    this.owner = null;
  }
  guardApplied(on, at, ack) {
    this.acks.push(ack - at, ack);
    this.armed = { on, at, ack };
  }
  observeOwner(owner, at) {
    // A report and the canvas can arrive out of order within the same lesson.
    if (owner && this.owner && at - this.ownerAt < 60000 && owner.samples < this.owner.samples) {
      return;
    }
    this.owner = owner;
    this.ownerAt = at;
  }
  expire(now) {
    if (now < this.nextExpiry) {
      return;
    }
    const cutoff = now - 60000;
    if (this.ownerAt <= cutoff) {
      this.owner = null;
    }
    let oldest = Math.min(now, this.net.expire(cutoff));
    if (this.owner) {
      oldest = Math.min(oldest, this.ownerAt);
    }
    for (const ring of [this.raf, this.draws, this.hud, this.acks, this.input]) {
      oldest = Math.min(oldest, ring.expire(cutoff));
    }
    this.nextExpiry = oldest + 60000;
  }
  display(into, level, now = performance.now()) {
    this.expire(now);
    const frames = this.raf.length;
    into.raf_fps = this.raf.total > 0 ? 1000 * frames / this.raf.total : null;
    const net = this.net, count = net.answers.length;
    into.net.median_rtt_ms = net.rtt.quantile(0.5);
    into.net.unmeasurable_http_replies = net.answers.total - net.rtt.length;
    into.net.http_failure_fraction = count ? (count - net.answers.total) / count : null;
    if (level >= 2) {
      const p99 = this.raf.quantile(0.99);
      into.raf_1pct_low_fps = p99 > 0 ? 1000 / p99 : null;
      into.cpu_draw_p50_ms = this.draws.quantile(0.5);
      into.net.interarrival_jitter_ms = net.rtt.length > 1 ? net.jitter : null;
    }
    if (level >= 3) {
      into.hud_update_p95_ms = this.hud.quantile(0.95);
      into.guard_command_ack_p50_ms = this.acks.quantile(0.5);
      into.guard_ack_state_to_canvas_submit_p50_ms = this.input.quantile(0.5);
      into.authoritative_owner = this.owner;
    }
    return into;
  }
  current(now = performance.now()) {
    this.expire(now);
    const report = this.display({ net: this.net.data() }, 3, now);
    return Object.assign(report, {
      source: "independent local practice telemetry",
      maximum_retention_seconds: 60,
      lifetime_counters: ["dojo_draws", "replaced_stale_snapshots"],
      frame_intervals_collected: this.raf.length,
      dojo_draws: this.drawn,
      hud_update_samples: this.hud.length,
      hud_update_p50_ms: this.hud.quantile(0.5),
      accepted_guard_transition_samples: this.acks.length,
      matched_guard_canvas_samples: this.input.length,
      input_metric_origin:
        "local accepted guard action dispatch until matching guard state painted to Canvas2D; not photons",
      snapshot_queue_max: 1,
      replaced_stale_snapshots: this.replaced,
      gpu_frame_ms: null,
      gpu_frame_reason: "Canvas2D does not expose timing for this scene",
      vram_bytes: null,
      temperature_c: null,
      physical_input_to_photon_ms: null,
    });
  }
  snapshot(now) {
    return {
      ...this.current(now),
      observed_seconds: this.minute.export(now),
      hud_update_durations_ms: this.hud.chronological(),
      clock: sourceClock(),
    };
  }
}
