/* 【职责】一次临时网络失败不应让松开的走位或格挡永远留在教学房。
 * 【上下游】只保存当前课程最新的持续输入；由成功取得状态的轮询重新送往真实所有者。
 * 【不变量】失败请求按退避重试；被覆盖、换课、永久拒收的输入不重发，闪避等一次动作绝不重放。
 * 【修改指南】同时复测按住、松开、丢包后再次按下，以及一次性动作。 */
export class HeldDelivery {
  constructor() {
    this.latest = new Map();
  }
  track(command) {
    if (command.op !== "walk" && command.op !== "guard") {
      return null;
    }
    const ticket = { command, delay: 200, retryAt: Infinity };
    this.latest.set(command.op, ticket);
    return ticket;
  }
  current(ticket) {
    return Boolean(ticket) && this.latest.get(ticket.command.op) === ticket;
  }
  complete(ticket) {
    if (this.current(ticket)) {
      this.latest.delete(ticket.command.op);
    }
  }
  failed(ticket, status, now) {
    if (!this.current(ticket)) {
      return;
    }
    if (status && status < 500 && status !== 408 && status !== 429) {
      this.complete(ticket);
      return;
    }
    ticket.retryAt = now + ticket.delay;
    ticket.delay = Math.min(ticket.delay * 2, 2000);
  }
  retry(now, send) {
    for (const ticket of this.latest.values()) {
      if (now >= ticket.retryAt) {
        ticket.retryAt = Infinity;
        send(ticket);
      }
    }
  }
  clear() {
    this.latest.clear();
  }
}

// A local room operation normally finishes within the Java owner's three-second wait.
export async function reply(url, init) {
  const controller = new AbortController(), parent = init?.signal;
  const cancel = () => controller.abort();
  if (parent?.aborted) {
    cancel();
  } else {
    parent?.addEventListener("abort", cancel, { once: true });
  }
  let timedOut = false, failureStatus;
  const timeout = setTimeout(() => {
    timedOut = true;
    cancel();
  }, 4000);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    if (!response.ok) {
      failureStatus = response.status;
    }
    const data = await response.json();
    if (!response.ok) {
      throw Error(data?.error || "本机道场暂不可用");
    }
    return data;
  } catch (error) {
    const failure = timedOut ? Error("本机道场响应超时") : error;
    // The HTTP status is already final even if a missing or stalled body cannot be decoded.
    if (failureStatus !== undefined) {
      failure.status = failureStatus;
    }
    throw failure;
  } finally {
    clearTimeout(timeout);
    parent?.removeEventListener("abort", cancel);
  }
}
