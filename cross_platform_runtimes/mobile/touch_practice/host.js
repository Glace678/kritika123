/* 【模块职责】把自有原生宿主实际提供的能力（或用户明确手选）转成练习渲染上限。
 * 【上游入口与下游输出】SDK 能力与 16 份 XML 派生同源表；输出本面板绘制节拍和只读诊断。
 * 【线程模型与不变量】不监听其他 App，不自行采传感器或设备唯一号；输入意图不受渲染限速。
 * 【安全修改指南】系统未识别时允许手选但不得声称已识别芯片；热等级不是摄氏度。
 */
"use strict";
{
  const data = window.P18TierData;
  const factText = value => typeof value === "string" ? value.trim().toLowerCase() : "";
  const clean = value => factText(value).replace(/[^a-z0-9]/g, "");
  const positive = (n, upper) => Number.isInteger(n) && n > 0 && n <= upper ? n : 0;
  const permitted = [
    "os",
    "device",
    "soc",
    "gpu",
    "apple_family",
    "ram_mib",
    "free_mib",
    "refresh_hz",
    "apis",
    "power",
    "thermal"
  ];
  let host = {};
  function recognized(f) {
    const os = clean(f.os),
      soc = clean(f.soc),
      gpu = clean(f.gpu);
    if (os === "ios" || os === "ipados") {
      return apple(f, soc, os);
    }
    if (os !== "android" && os !== "harmonyos") {
      return null;
    }
    if (soc.indexOf("snapdragon788") >= 0) {
      return null;
    }
    if (/^(hisilicon)?kirin(970|980|990)(5g)?$/.test(soc)) {
      return "T07";
    }
    if (gpu.indexOf("maleoon") >= 0 || /^(hisilicon)?kirin(9000|9010|9020)[a-z]*$/.test(soc)) {
      return "T08";
    }
    if (/^(google)?tensor(g[1-4])?$/.test(soc)) {
      return "T09";
    }
    if (/^(google)?tensorg5$/.test(soc)) {
      return "T10";
    }
    if (/^(sm7325|sm7315|sm7325ae)$/.test(soc)) {
      return "T11";
    }
    if (/^(qualcomm)?snapdragon(660|730g|765g|778g)(5g)?$/.test(soc)) {
      return "T11";
    }
    if (
      /^(qualcomm)?snapdragon8(s?gen|elite)/.test(soc) ||
      /^(mediatek)?dimensity9[0-9]{3}$/.test(soc)
    ) {
      return "T14";
    }
    return null;
  }
  function apple(f, soc, os) {
    const family = positive(f.apple_family, 64);
    if ((family >= 4 && family <= 6) || /^(apple)?a1[123](bionic)?$/.test(soc)) {
      return "T12";
    }
    if (family >= 7 || /^(apple)?a1[4-9](bionic|pro)?$/.test(soc)) {
      return "T13";
    }
    if (os === "ipados" && /^(apple)?m[1-9](pro|max|ultra)?$/.test(soc)) {
      return "T13";
    }
    return null;
  }
  function cacheBudget(p, f) {
    const ram = positive(f.ram_mib, 4194304), free = positive(f.free_mib, 4194304);
    const limits = [];
    if (p.target_bytes) {
      limits.push(p.target_bytes);
    }
    if (ram) {
      limits.push(Math.floor(ram * 1048576 * (p.host_pct || 40) / 100));
    }
    if (free) {
      limits.push(free * 1048576 / 2);
    }
    if (!limits.length) {
      return p.cache_kib;
    }
    // Same declared memory envelope and 8 KiB motion-cache ratio as p18_device_policy.
    return Math.min(p.cache_kib, Math.max(1, Math.floor(Math.min(...limits) / 8192)));
  }
  function plan(f, manual) {
    const id = manual || recognized(f),
      p = data[id],
      refresh = positive(f.refresh_hz, 1000);
    const signal = factText(f.thermal) || "unknown",
      power = factText(f.power);
    const constrained =
      ["severe", "serious", "critical"].indexOf(signal) >= 0 ||
      ["low-power", "battery-saver"].indexOf(power) >= 0;
    let cap = 0,
      cache = null,
      backend = null;
    if (p) {
      const options = p.caps.filter(value => value <= refresh);
      if (refresh) {
        cap = options.length ? Math.max.apply(null, options) : refresh;
      }
      if (Array.isArray(f.apis) && f.apis.every(api => typeof api === "string")) {
        const reported = f.apis.map(api => api.toLowerCase());
        backend = p.api.find(api => reported.includes(api)) || null;
      }
      cache = cacheBudget(p, f);
    }
    if (constrained && cap) {
      cap = Math.min(45, cap);
    }
    if (constrained && cache) {
      cache = Math.max(1, Math.floor(cache / 2));
    }
    if (signal === "critical" && cap) {
      cap = Math.min(30, cap);
    }
    if (signal === "critical" && cache) {
      cache = Math.max(1, Math.floor(cache / 2));
    }
    return {
      id,
      backend,
      render_cap_hz: cap,
      owned_motion_cache_kib: cache,
      manual: !!manual,
      source: factText(f.os) ? "native public API/input" : "web: no native evidence",
      performance_measured: false
    };
  }
  function refresh() {
    const manual = document.getElementById("tier-select").value;
    const result = plan(host, manual),
      output = document.getElementById("host-output");
    output.value = JSON.stringify(host, null, 2);
    document.getElementById("policy-label").textContent =
      (result.id || "未识别") + " · " + (result.render_cap_hz || "未测") + " Hz";
    output.dataset.policy = JSON.stringify(result);
    window.dispatchEvent(new CustomEvent("p18-frame-cap", { detail: result.render_cap_hz }));
  }
  function receive(event) {
    const values = event.detail;
    if (!values || typeof values !== "object") {
      return;
    }
    host = {};
    for (const key of permitted) {
      if (Object.prototype.hasOwnProperty.call(values, key)) {
        host[key] = values[key];
      }
    }
    refresh();
  }
  document.getElementById("tier-select").addEventListener("change", refresh);
  window.addEventListener("p18-facts", receive);
  refresh();
}
