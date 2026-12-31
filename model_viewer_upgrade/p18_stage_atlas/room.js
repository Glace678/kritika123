// 【模块职责】让玩家浏览原文图册并翻到唯一的相邻图纸。
// 【上游入口与下游输出】固定只读端点返回序列化原文行。
// 【线程模型与不变量】异步保留最后一次选择，无传送或写接口。
// 【安全修改指南】不擅自闭合点列，不把模糊引用当唯一。
import * as sky from "./sky.js";
const by = (id) => document.getElementById(id);
const fields = {
  stage: by("stage"),
  sector: by("sector"),
  filter: by("filter"),
  sky: by("sky"),
  clock: by("clock"),
};
let rows = [],
  times = [],
  version = 0,
  bootController = null,
  navController = null,
  disposed = false;
function say(t) {
  by("status").textContent = t;
}
function isAbortError(err) {
  return Boolean(err && err.name === "AbortError");
}
function reportError(err) {
  if (!isAbortError(err)) {
    say(err instanceof Error ? err.message : String(err));
  }
}
function beginNavigation() {
  navController?.abort();
  navController = new AbortController();
  return navController;
}
function clearView(message = "") {
  const map = by("drawing");
  map.replaceChildren();
  map.removeAttribute("viewBox");
  by("links").replaceChildren();
  by("source").textContent = "";
  by("detail").textContent = "";
  say(message);
}
async function load(part, signal) {
  const res = await fetch(part, { cache: "no-store", signal });
  if (!res.ok) {
    throw Error("未绑定这份本地图册或找不到来源行");
  }
  return res.json();
}
async function loadNavigation(part, signal) {
  try {
    return await load(part, signal);
  } catch (err) {
    if (isAbortError(err)) {
      return null;
    }
    throw err;
  }
}
function options(el, list, label) {
  el.replaceChildren(...list.map((item) => new Option(label(item), item.id)));
}
function tagged(r) {
  return (
    r.label +
    " · " +
    (r.registered ? "已登记" : "目录内未登记") +
    " · " +
    r.resource
  );
}
function node(type, attr) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", type);
  for (const [k, v] of Object.entries(attr)) {
    n.setAttribute(k, String(v));
  }
  return n;
}
function draw(r) {
  const map = by("drawing"),
    all = r.points.concat(r.gates.map((g) => g.point));
  map.replaceChildren();
  if (!all.length) {
    map.removeAttribute("viewBox");
    return;
  }
  const xs = all.map((p) => p[0]),
    zs = all.map((p) => p[1]),
    x0 = Math.min(...xs),
    z0 = Math.min(...zs);
  const w = Math.max(1, Math.max(...xs) - x0),
    h = Math.max(1, Math.max(...zs) - z0),
    pad = 0.07 * Math.max(w, h);
  map.setAttribute(
    "viewBox",
    [x0 - pad, -z0 - h - pad, w + 2 * pad, h + 2 * pad].join(" "),
  );
  map.append(
    node("polyline", {
      points: r.points.map(([x, z]) => x + "," + -z).join(" "),
      fill: "none",
      stroke: "#75dacc",
      "stroke-width": 2,
      "vector-effect": "non-scaling-stroke",
    }),
  );
  for (const p of r.points) {
    map.append(
      node("circle", { cx: p[0], cy: -p[1], r: pad * 0.11, fill: "#bdded2" }),
    );
  }
  for (const g of r.gates) {
    const n = node("circle", {
      cx: g.point[0],
      cy: -g.point[1],
      r: pad * 0.3,
      fill: "#ffb96a",
    });
    const title = node("title", {});
    title.textContent = g.label;
    n.append(title);
    map.append(n);
  }
}
function doors(r) {
  const wrap = by("links");
  wrap.replaceChildren();
  for (const g of r.gates) {
    const item = document.createElement("p");
    item.append(
      document.createTextNode(g.label + " (" + g.point.join(", ") + ") "),
    );
    for (const d of g.destinations) {
      const text = d.stage + " / " + d.sector + " / " + d.gate;
      if (d.matching_sector_rows.length === 1) {
        const b = document.createElement("button");
        b.textContent = "看图纸：" + text;
        b.onclick = () =>
          goSector(d.matching_sector_rows[0]).catch(reportError);
        item.append(b);
      } else {
        item.append(document.createTextNode(text + "（未找到唯一原文）"));
      }
    }
    wrap.append(item);
  }
}
function show(r) {
  draw(r);
  doors(r);
  by("source").textContent =
    r.resource +
    " · " +
    (r.registered
      ? "StageList 有此来源"
      : "目录有定义，但 StageList 未登记该来源");
  by("detail").textContent =
    r.stage_label +
    " / " +
    r.label +
    " · " +
    r.points.length +
    " 个原文点 · " +
    r.gates.length +
    " 个门 · 资源引用 " +
    (r.mapref || "无");
  say("只读图纸；未加载地图体。");
}
async function goSector(id, sharedController) {
  if (disposed) {
    return;
  }
  const controller = sharedController ?? beginNavigation();
  const token = ++version;
  const r = await loadNavigation("sector/" + id, controller.signal);
  if (!r || disposed || token !== version || controller.signal.aborted) {
    return;
  }
  if (String(r.stage) !== fields.stage.value) {
    fields.filter.value = "";
    fill(rows);
    fields.stage.value = r.stage;
    const s = await loadNavigation("stage/" + r.stage, controller.signal);
    if (!s || disposed || token !== version || controller.signal.aborted) {
      return;
    }
    options(fields.sector, s.sectors, (x) => x.label);
  }
  fields.sector.value = r.id;
  show(r);
  if (navController === controller) {
    navController = null;
  }
}
async function chooseStage() {
  if (disposed) {
    return;
  }
  const controller = beginNavigation();
  const token = ++version;
  const id = fields.stage.value;
  if (!id) {
    fields.sector.replaceChildren();
    clearView("无匹配的原文来源。");
    if (navController === controller) {
      navController = null;
    }
    return;
  }
  const s = await loadNavigation("stage/" + id, controller.signal);
  if (!s || disposed || token !== version || controller.signal.aborted) {
    return;
  }
  options(fields.sector, s.sectors, (x) => x.label);
  if (s.sectors.length) {
    await goSector(s.sectors[0].id, controller);
  } else {
    clearView("该关卡来源行无扇区定义。");
    if (navController === controller) {
      navController = null;
    }
  }
}
function fill(list) {
  options(fields.stage, list, tagged);
}
function tick() {
  if (disposed || !times.length) {
    return;
  }
  const idx = Number(fields.clock.value);
  by("weather").textContent = sky.paint(fields.sky, times[idx]);
}
function dispose() {
  if (disposed) {
    return;
  }
  disposed = true;
  version += 1;
  bootController?.abort();
  bootController = null;
  navController?.abort();
  navController = null;
  window.removeEventListener("pagehide", dispose);
  fields.clock.oninput = null;
  fields.filter.oninput = null;
  fields.stage.onchange = null;
  fields.sector.onchange = null;
  fields.stage.replaceChildren();
  fields.sector.replaceChildren();
  clearView("");
  by("totals").textContent = "";
  by("weather").textContent = "";
  if (typeof sky.dispose === "function") {
    sky.dispose(fields.sky);
  } else if (fields.sky) {
    const ctx = fields.sky.getContext?.("2d");
    ctx?.clearRect?.(0, 0, fields.sky.width, fields.sky.height);
    fields.sky.width = 0;
    fields.sky.height = 0;
  }
  rows = [];
  times = [];
}
async function boot() {
  bootController = new AbortController();
  const signal = bootController.signal;
  const [overview, list, table] = await Promise.all(
    ["summary", "stages", "sky"].map((part) => load(part, signal)),
  );
  if (disposed || signal.aborted) {
    return;
  }
  bootController = null;
  rows = list.rows;
  times = table.rows;
  fill(rows);
  fields.clock.max = times.length - 1;
  by("totals").textContent =
    overview.registry_entries +
    " 条登记引用 · " +
    overview.definitions +
    " 个来源行 · " +
    overview.sectors +
    " 个扇区 · " +
    overview.original_points +
    " 个原文点";
  fields.clock.oninput = tick;
  tick();
  fields.filter.oninput = () => {
    const q = fields.filter.value.toLowerCase();
    fill(rows.filter((r) => tagged(r).toLowerCase().includes(q)));
    chooseStage().catch(reportError);
  };
  fields.stage.onchange = () => chooseStage().catch(reportError);
  fields.sector.onchange = () =>
    goSector(fields.sector.value).catch(reportError);
  await chooseStage();
}
window.addEventListener("pagehide", dispose);
boot().catch(reportError);
