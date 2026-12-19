// 【模块职责】把已完整验证的地图摆件和 8 米环境体素画成本机双视图。
// 【上游入口与下游输出】仅固定回环 JSON；输出实际位置标记与覆盖区域，不发起模型或粒子资源加载。
// 【线程模型与不变量】浏览器只持有当前快照；换图先清屏，过时响应不能恢复旧布局。
// 【安全修改指南】禁止路径表单、HTML 注入与地图几何授权；标记本身不代表资产可运行。
"use strict";

const canvas = document.querySelector("#stream-canvas");
const ctx = canvas.getContext("2d");
const view = document.querySelector("#stream-view");
const mapSelect = document.querySelector("#stream-map");
const item = document.querySelector("#stream-item");
const status = document.querySelector("#stream-status");
const position = document.querySelector("#stream-position");
const fxSwitch = document.querySelector("#stream-fx");
const fxStatus = document.querySelector("#stream-fx-status");

function pointsOf(doc) {
    const marks = [];
    for (const point of doc.objects) {
        marks.push({ ...point, kind: "模型位置", color: "#77d6ff" });
    }
    for (const point of doc.environment) {
        marks.push({ ...point, kind: "环境发射器", color: "#fb935e" });
    }
    return marks;
}

function regionsOf(doc) {
    const origins = new Map();
    const step = doc.environmentVoxelMetres;
    for (const entry of doc.environment) {
        const key = entry.voxel.join(",");
        if (!origins.has(key)) {
            const [x, y, z] = entry.voxel.map((value) => value * step);
            origins.set(key, [[x, y, z], [x + step, y, z], [x + step, y, z + step], [x, y, z + step]]);
        }
    }
    return [...origins.values()];
}

function bounds(marks, regions) {
    const coords = marks.map((row) => row.position).concat(regions.flat());
    if (!coords.length) {
        return { center: [0, 0, 0], span: 1 };
    }
    const range = [[Infinity, Infinity, Infinity], [-Infinity, -Infinity, -Infinity]];
    for (const point of coords) {
        for (let axis = 0; axis < 3; axis++) {
            range[0][axis] = Math.min(point[axis], range[0][axis]);
            range[1][axis] = Math.max(point[axis], range[1][axis]);
        }
    }
    const deltas = range[1].map((value, axis) => value - range[0][axis]);
    return { center: range[0].map((value, axis) => value + deltas[axis] * .5),
             span: Math.max(1, ...deltas) };
}

function delta(first, second) {
    return first.map((value, axis) => value - second[axis]);
}

function unit(point) {
    const length = Math.hypot(...point);
    return point.map((value) => value / length);
}

function dot(first, second) {
    return first.reduce((total, value, axis) => total + value * second[axis], 0);
}

function cross(a, b) {
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

function projection(area) {
    const { center, span } = area;
    const ox = canvas.width / 2;
    const oy = canvas.height / 2;
    if (view.value === "plan") {
        const scale = Math.min(canvas.width, canvas.height) * .75 / span;
        return (point) => [ox + (point[0] - center[0]) * scale, oy + (point[2] - center[2]) * scale, point[1]];
    }
    const offset = [1.2, .95, 1.5];
    const eye = center.map((value, axis) => value + span * offset[axis]);
    const ahead = unit(delta(center, eye));
    const right = unit(cross(ahead, [0, 1, 0]));
    const up = unit(cross(right, ahead));
    const focus = canvas.height * 1.07;
    return (point) => {
        const vector = delta(point, eye);
        const depth = dot(vector, ahead);
        return [ox + dot(vector, right) * focus / depth, oy - dot(vector, up) * focus / depth, depth];
    };
}

function region(corners, project) {
    const outline = corners.map(project);
    ctx.beginPath();
    ctx.moveTo(outline[0][0], outline[0][1]);
    for (const [x, y] of outline.slice(1)) {
        ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.fillStyle = "#244d4c";
    ctx.strokeStyle = "#4a9377";
    ctx.lineWidth = 1.5;
    ctx.fill();
    ctx.stroke();
}

function marker({ point, x, y, id }) {
    const highlight = item.value !== "" && Number(item.value) === id;
    ctx.beginPath();
    ctx.arc(x, y, highlight ? 8 : 4.5, 0, 2 * Math.PI);
    ctx.fillStyle = point.color;
    ctx.fill();
    if (highlight) {
        ctx.strokeStyle = "#eaffff";
        ctx.lineWidth = 2;
        ctx.stroke();
    }
}

function emitLight(entry, project, seconds) {
    const [x, y, depth] = project(entry.position);
    if (view.value === "perspective" && depth <= .01) {
        return;
    }
    const offset = [entry.position[0] + entry.radius, entry.position[1], entry.position[2]];
    const radius = Math.min(96, Math.max(4, Math.hypot(...delta(project(offset).slice(0, 2), [x, y]))));
    const light = ctx.createRadialGradient(x, y, 0, x, y, radius);
    const intensity = entry.strength * (.75 + .25 * Math.sin(seconds * 4));
    light.addColorStop(0, "rgba(255,219,76," + intensity + ")");
    light.addColorStop(1, "rgba(255,164,22,0)");
    ctx.fillStyle = light;
    ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
}

function emitWater(entry, project, seconds) {
    const count = 20;
    for (let i = 0; i < count; i++) {
        const age = (seconds * .9 + i / count) % 1;
        const angle = i * 2.3999632;
        const distance = age * entry.radius;
        const [x, y, z] = entry.position;
        const world = [x + Math.cos(angle) * distance, y + 2.8 * entry.radius * age * (1 - age),
                       z + Math.sin(angle) * distance];
        const [a, b, depth] = project(world);
        if (view.value === "perspective" && depth <= .01) {
            continue;
        }
        ctx.fillStyle = "rgba(44,222,255," + ((1 - age) * entry.strength) + ")";
        ctx.beginPath();
        ctx.arc(a, b, 1.8, 0, Math.PI * 2);
        ctx.fill();
    }
}

function drawEffects(effects, project, seconds) {
    for (const entry of effects) {
        if (entry.kind === "warm-light") {
            emitLight(entry, project, seconds);
        } else {
            emitWater(entry, project, seconds);
        }
    }
}

function draw(marks, regions, area, effects, seconds) {
    const project = projection(area);
    ctx.fillStyle = "#101824";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const areas = regions.map((corners) => ({ corners, depth: project(corners[0])[2] }));
    areas.sort((a, b) => b.depth - a.depth);
    for (const polygon of areas) {
        region(polygon.corners, project);
    }
    const projected = marks.map((point, id) => {
        const [x, y, depth] = project(point.position);
        return { point, x, y, id, depth };
    });
    projected.sort((a, b) => b.depth - a.depth);
    for (const placed of projected) {
        marker(placed);
    }
    drawEffects(effects, project, seconds);
    const chosen = item.value === "" ? null : marks[Number(item.value)];
    position.textContent = "";
    if (chosen) {
        const xyz = chosen.position.join(", ");
        position.textContent = `${chosen.kind} · ${chosen.resource} · XYZ [${xyz}]`;
    }
}

let redraw = null;
let fxFrame = 0;
let fxStart = 0;

function stopEffects() {
    cancelAnimationFrame(fxFrame);
    fxFrame = 0;
    fxStart = 0;
}

function animateEffects(now) {
    if (!redraw || !fxSwitch.checked) {
        stopEffects();
        return;
    }
    fxStart ||= now;
    redraw((now - fxStart) * .001);
    fxFrame = requestAnimationFrame(animateEffects);
}

function toggleEffects() {
    stopEffects();
    redraw?.();
    if (redraw && fxSwitch.checked) {
        fxFrame = requestAnimationFrame(animateEffects);
    }
}
let generation = 0;
let catalogue = [];

function clearView() {
    stopEffects();
    redraw = null;
    fxSwitch.checked = false;
    fxSwitch.disabled = true;
    fxStatus.textContent = "";
    item.replaceChildren(new Option("全部", ""));
    item.disabled = true;
    view.disabled = true;
    position.textContent = "";
    delete status.dataset.sourceSha256;
    ctx.fillStyle = "#101824";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
}

function show(doc, [key, expected]) {
    if (doc.schema !== "zenith-streamed-map-layout-v1" || doc.installed !== false ||
            doc.map !== key || doc.sourceSha256 !== expected) {
        throw new Error("map layout schema");
    }
    const marks = pointsOf(doc);
    const regions = regionsOf(doc);
    if (doc.environmentCoverage.instances !== doc.environment.length ||
            doc.environmentCoverage.occupied !== regions.length) {
        throw new Error("coverage identity");
    }
    const area = bounds(marks, regions);
    for (const [id, entry] of marks.entries()) {
        item.add(new Option(`${entry.kind} ${entry.index + 1} · ${entry.resource}`, id));
    }
    item.disabled = marks.length === 0;
    view.disabled = false;
    const effects = doc.authoredEffects ?? [];
    const known = new Map(doc.environment.map(entry => [entry.index, entry]));
    if (!Array.isArray(effects) || effects.length > 16 || effects.some(entry => {
        const original = known.get(entry.index);
        return !original || original.resource !== entry.resource ||
            original.position.some((value, axis) => value !== entry.position[axis]) ||
            !["warm-light", "water-splash"].includes(entry.kind);
    })) {
        throw new Error("invalid author effects");
    }
    fxSwitch.disabled = !effects.length;
    fxStatus.textContent = effects.length + " 个作者特效绑定";
    redraw = (seconds = 0) => draw(marks, regions, area, fxSwitch.checked ? effects : [], seconds);
    redraw();
    status.textContent = `${doc.map} · 模型 ${doc.objects.length}` +
        ` · 环境 ${doc.environment.length} · 覆盖 ${regions.length}`;
    status.dataset.sourceSha256 = doc.sourceSha256;
}

async function readJson(path) {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) {
        throw new Error("no pinned layout");
    }
    return response.json();
}

async function selectMap() {
    const slot = Number(mapSelect.value);
    const selected = catalogue[slot];
    const current = ++generation;
    clearView();
    status.textContent = "正在从本机缓存读取";
    try {
        const doc = await readJson(`/zenith/stream-map/layout/${slot}`);
        if (current === generation) {
            show(doc, selected);
        }
    } catch {
        if (current === generation) {
            clearView();
            status.textContent = "此地图不可用：缓存缺失或校验失败";
        }
    }
}

async function start() {
    try {
        catalogue = await readJson("/zenith/stream-map/maps");
        for (const [slot, [key]] of catalogue.entries()) {
            mapSelect.add(new Option(key, slot));
        }
        mapSelect.disabled = catalogue.length < 2;
        await selectMap();
    } catch {
        status.textContent = "没有可显示的已验证缓存布局";
    }
}

mapSelect.addEventListener("change", selectMap);
fxSwitch.addEventListener("change", toggleEffects);
for (const control of [view, item]) {
    control.addEventListener("change", () => redraw?.());
}
start();
