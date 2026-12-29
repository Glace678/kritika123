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
  complete(ticket) {
    if (ticket && this.latest.get(ticket.command.op) === ticket) {
      this.latest.delete(ticket.command.op);
    }
  }
  failed(ticket, status, now) {
    if (!ticket || this.latest.get(ticket.command.op) !== ticket) {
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
  let timedOut = false;
  const timeout = setTimeout(() => {
    timedOut = true;
    cancel();
  }, 4000);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const data = await response.json().catch((error) => {
      throw Object.assign(error, { status: response.ok ? undefined : response.status });
    });
    if (!response.ok) {
      const error = Error(data.error || "本机道场暂不可用");
      error.status = response.status;
      throw error;
    }
    return data;
  } catch (error) {
    if (timedOut) {
      throw Error("本机道场响应超时");
    }
    throw error;
  } finally {
    clearTimeout(timeout);
    parent?.removeEventListener("abort", cancel);
  }
}
