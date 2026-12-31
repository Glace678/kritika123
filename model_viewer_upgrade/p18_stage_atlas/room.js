// 【模块职责】让玩家浏览原文图册并翻到唯一的相邻图纸。
// 【上游入口与下游输出】固定只读端点返回序列化原文行。
// 【线程模型与不变量】异步保留最后一次选择，无传送或写接口。
// 【安全修改指南】不擅自闭合点列，不把模糊引用当唯一。
import { createSkyRenderer, RENDERER_STATES } from "./sky.js";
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
  skyRenderer = null;
function say(t) {
  by("status").textContent = t;
}
function onSkyStatus(state, detail) {
  if (state === RENDERER_STATES.LOST) {
    say("天色 WebGL 上下文已丢失，已暂停绘制并等待驱动恢复。");
    return;
  }
  if (state === RENDERER_STATES.READY && detail && detail.restored) {
    say("天色 WebGL 上下文已恢复，已重绘最新天象。");
  }
}
function ensureSkyRenderer() {
  if (!skyRenderer || skyRenderer.getState() === RENDERER_STATES.DISPOSED) {
    skyRenderer = createSkyRenderer(fields.sky, { onStatusChange: onSkyStatus });
  }
  return skyRenderer;
}
async function load(part) {
  const res = await fetch(part, { cache: "no-store" });
  if (!res.ok) {
    throw Error("未绑定这份本地图册或找不到来源行");
  }
  return res.json();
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
          goSector(d.matching_sector_rows[0]).catch((e) => say(e.message));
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
async function goSector(id) {
  const token = ++version,
    r = await load("sector/" + id);
  if (token !== version) {
    return;
  }
  if (String(r.stage) !== fields.stage.value) {
    fields.filter.value = "";
    fill(rows);
    fields.stage.value = r.stage;
    const s = await load("stage/" + r.stage);
    if (token !== version) {
      return;
    }
    options(fields.sector, s.sectors, (x) => x.label);
  }
  fields.sector.value = r.id;
  show(r);
}
async function chooseStage() {
  const token = ++version,
    id = fields.stage.value;
  if (!id) {
    fields.sector.replaceChildren();
    by("drawing").replaceChildren();
    by("links").replaceChildren();
    by("source").textContent = "";
    by("detail").textContent = "";
    say("无匹配的原文来源。");
    return;
  }
  const s = await load("stage/" + id);
  if (token !== version) {
    return;
  }
  options(fields.sector, s.sectors, (x) => x.label);
  if (s.sectors.length) {
    await goSector(s.sectors[0].id);
  }
}
function fill(list) {
  options(fields.stage, list, tagged);
}
function tick() {
  const idx = Number(fields.clock.value);
  by("weather").textContent = ensureSkyRenderer().render(times[idx]);
}
window.addEventListener("pagehide", () => {
  if (skyRenderer) {
    skyRenderer.dispose();
    skyRenderer = null;
  }
});
async function boot() {
  const [overview, list, table] = await Promise.all(
    ["summary", "stages", "sky"].map(load),
  );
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
    chooseStage().catch((e) => say(e.message));
  };
  fields.stage.onchange = () => chooseStage().catch((e) => say(e.message));
  fields.sector.onchange = () =>
    goSector(fields.sector.value).catch((e) => say(e.message));
  await chooseStage();
}
boot().catch((e) => say(e.message));
