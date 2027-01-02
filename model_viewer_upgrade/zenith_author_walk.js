// 【模块职责】显示原创导航的服务端确认位置。
// 【上游入口与下游输出】固定布局和步进回执进入画布，不接受玩家地图。
// 【线程模型与不变量】同一时间一个请求；关闭使旧响应失效。
// 【安全修改指南】不可在浏览器推导授权边，不传送本机路径。
"use strict";
const endpoint = "/zenith/author-walk";
const canvas = document.querySelector("#walk");
const pixels = canvas.getContext("2d");
const status = document.querySelector("#status");
const directions = document.querySelector("#directions");
const keys = {ArrowUp:"N", ArrowRight:"E", ArrowDown:"S", ArrowLeft:"W"};
const topologyToggle = document.querySelector("#walk-topology");
const topologyOptions = document.querySelector("#walk-topology-options");
const topologySummary = document.querySelector("#walk-topology-summary");
const basinToggle = document.querySelector("#walk-basin");
const basinNext = document.querySelector("#walk-basin-next");
const basinOptions = document.querySelector("#walk-basin-options");
const basinReport = document.querySelector("#walk-basin-report");
const separatrixToggle = document.querySelector("#walk-separatrix");
const separatrixOptions = document.querySelector("#walk-separatrix-options");
const separatrixReport = document.querySelector("#walk-separatrix-report");
const ascentToggle = document.querySelector("#walk-ascent");
const ascentOptions = document.querySelector("#walk-ascent-options");
const ascentReport = document.querySelector("#walk-ascent-report");
const colors = {gate:"#a72237", warp:"#833eac", drop:"#1e2731", "interior-visual":"#bb5618"};
let mode = "";
let world = null;
let actor = null;
let epoch = 0;
let busy = false;
let basin = null;
let basinEpoch = 0;

function clearBasin() {
    ++basinEpoch;
    basin = null;
    basinNext.disabled = true;
    basinReport.value = "";
}

function clear() {
    ++epoch;
    world = actor = null;
    busy = false;
    directions.hidden = true;
    pixels.clearRect(0, 0, canvas.width, canvas.height);
    status.textContent = "";
    topologyOptions.hidden = true;
    topologyToggle.checked = false;
    topologySummary.textContent = "";
    mode = "";
    clearBasin();
    basinOptions.hidden = true;
    basinToggle.checked = false;
    separatrixToggle.checked = false;
    separatrixOptions.hidden = true;
    separatrixReport.value = "";
    ascentToggle.checked = false;
    ascentOptions.hidden = true;
    ascentReport.value = "";
    delete status.dataset.cell;
    delete status.dataset.layout;
}

async function request(path) {
    const response = await fetch(endpoint + path, {cache:"no-store"});
    if (!response.ok) {
        throw new Error("原创布局不可用");
    }
    return response.json();
}

function tile(id, color) {
    const width = canvas.width / world.width;
    const height = canvas.height / world.height;
    pixels.fillStyle = color;
    pixels.fillRect((id % world.width) * width + 1, Math.floor(id / world.width) * height + 1,
        width - 2, height - 2);
}

function projectedEdge(edge) {
    const sx = canvas.width / world.width;
    const sy = canvas.height / world.height;
    const [left, right] = edge;
    const x = (left % world.width + .5) * sx;
    const y = (Math.floor(left / world.width) + .5) * sy;
    if (right - left === 1) {
        return [x + sx / 2, y - sy / 2, x + sx / 2, y + sy / 2];
    }
    return [x - sx / 2, y + sy / 2, x + sx / 2, y + sy / 2];
}

function drawTopology() {
    const walls = world.topology ?? [];
    for (const wall of walls) {
        if (wall.opened) {
            continue;
        }
        const [x, y, ex, ey] = projectedEdge(wall.edge);
        pixels.strokeStyle = colors[wall.role] ?? "#333e4f";
        pixels.lineWidth = 4;
        pixels.beginPath();
        pixels.moveTo(x, y);
        pixels.lineTo(ex, ey);
        pixels.stroke();
    }
    if (world.topology) {
        const active = walls.filter(wall => wall.opened).length;
        topologySummary.textContent = "同源图层：开放 " + active + "／保留 " + (walls.length - active);
    }
}

function drawCellPath(cells, color, lineWidth) {
    const width = canvas.width / world.width;
    const height = canvas.height / world.height;
    pixels.strokeStyle = color;
    pixels.lineWidth = lineWidth;
    pixels.beginPath();
    for (const [index, cell] of cells.entries()) {
        const x = (cell % world.width + .5) * width;
        const y = (Math.floor(cell / world.width) + .5) * height;
        if (index) {
            pixels.lineTo(x, y);
        } else {
            pixels.moveTo(x, y);
        }
    }
    pixels.stroke();
}

function drawSeparatrices() {
    const layer = world.separatrix;
    if (!layer || !separatrixToggle.checked) {
        separatrixReport.value = "";
        return;
    }
    for (const {edge, branches, roots} of layer.edges) {
        drawCellPath(branches[0], "#245bd6", 4);
        drawCellPath(branches[1], "#a442c4", 4);
        drawCellPath(edge, "#e09e22", 6);
        tile(roots[0], "#245bd6");
        tile(roots[1], "#a442c4");
    }
    separatrixReport.value = "有两个不同临界根的临界边 " + layer.total + " · 显示 " + layer.edges.length;
}

function dualPoint(cells) {
    const x = cells.reduce((sum, cell) => sum + cell % world.width + .5, 0);
    const y = cells.reduce((sum, cell) => sum + Math.floor(cell / world.width) + .5, 0);
    return [x * canvas.width / (world.width * cells.length),
        y * canvas.height / (world.height * cells.length)];
}

function drawAscentBranch(branch) {
    const route = branch.points.map(dualPoint);
    pixels.strokeStyle = "#00a2ab";
    pixels.lineWidth = 4;
    pixels.beginPath();
    pixels.moveTo(...route[0]);
    for (const point of route.slice(1)) {
        pixels.lineTo(...point);
    }
    pixels.stroke();
    const [x, y] = route.at(-1);
    pixels.fillStyle = branch.endpoint === "critical-face" ? "#df699e" : "#eef4fc";
    pixels.fillRect(x - 3, y - 3, 6, 6);
}

function drawAscent() {
    const layer = world.dualAscent;
    if (!layer || !ascentToggle.checked) {
        ascentReport.value = "";
        return;
    }
    let maxima = 0;
    let boundaries = 0;
    for (const {branches, boundarySides} of layer.edges) {
        boundaries += boundarySides;
        for (const branch of branches) {
            drawAscentBranch(branch);
            if (branch.endpoint === "critical-face") {
                ++maxima;
            } else {
                ++boundaries;
            }
        }
    }
    ascentReport.value = "临界边 " + layer.total + "（显示 " + layer.edges.length + "） · 临界面终点 "
        + maxima + "／边界终点或缺侧 " + boundaries;
}

function draw(result) {
    pixels.clearRect(0, 0, canvas.width, canvas.height);
    for (const cell of world.cells) {
        tile(cell, "#c6d5d4");
    }
    if (basin) {
        for (const cell of basin.route) {
            tile(cell, "#529ac4");
        }
        tile(basin.root, "#3159ad");
    }
    drawSeparatrices();
    drawAscent();
    tile(actor, "#16a077");
    drawTopology();
    status.dataset.cell = actor;
    status.dataset.layout = world.layoutSha256;
    status.textContent = world.stage + " · " + world.sector + " · " + result.status
        + " · XYZ mm [" + result.xyzMm.join(", ") + "]";
}

async function requestBasin() {
    const hadBasin = basin !== null;
    clearBasin();
    if (!world) {
        return;
    }
    if (hadBasin) {
        repaintBasin();
    }
    if (!basinToggle.checked) {
        return;
    }
    const ticket = basinEpoch;
    try {
        const found = await request("/basin" + mode + "/" + actor);
        if (ticket !== basinEpoch || !world || found.start !== actor ||
            found.layoutSha256 !== world.layoutSha256) {
            return;
        }
        basin = found;
        basinNext.disabled = !found.next || busy;
        basinReport.value = "临界格 " + found.root + " · " + (found.route.length - 1) + " 步";
        repaintBasin();
    } catch {
        if (ticket === basinEpoch) {
            basinReport.value = "当前布局没有可用的盆地路线。";
        }
    }
}

function repaintBasin() {
    const actorLabel = status.textContent;
    draw({status:"ready", xyzMm:world.xyzMm});
    status.textContent = actorLabel;
}

async function start(requested = "") {
    clear();
    const ticket = epoch;
    try {
        const layout = await request("/layout" + requested);
        if (ticket === epoch) {
            world = layout;
            mode = requested;
            topologyOptions.hidden = !layout.canOpen;
            basinOptions.hidden = !layout.canBasin;
            separatrixOptions.hidden = !layout.separatrix;
            ascentOptions.hidden = !layout.dualAscent;
            topologyToggle.checked = mode === "/open";
            actor = layout.start;
            directions.hidden = false;
            draw({status:"ready", xyzMm:layout.xyzMm});
        }
    } catch {
        if (ticket === epoch) {
            status.textContent = "原创布局不可用";
        }
    }
}

async function advance(direction) {
    if (!world || busy) {
        return;
    }
    busy = true;
    clearBasin();
    const ticket = epoch;
    try {
        const result = await request("/step" + mode + "/" + actor + "/" + direction);
        if (ticket === epoch) {
            actor = result.cell;
            draw(result);
            requestBasin();
        }
    } catch {
        if (ticket === epoch) {
            clear();
            status.textContent = "步行预览中止";
        }
    } finally {
        if (ticket === epoch) {
            busy = false;
            basinNext.disabled = !basin?.next;
        }
    }
}

document.querySelector("#start").addEventListener("click", () => start());
topologyToggle.addEventListener("change", () => start(topologyToggle.checked ? "/open" : ""));
document.querySelector("#stop").addEventListener("click", clear);
basinToggle.addEventListener("change", requestBasin);
separatrixToggle.addEventListener("change", () => {
    if (world) {
        repaintBasin();
    }
});
ascentToggle.addEventListener("change", () => {
    if (world) {
        repaintBasin();
    }
});
basinNext.addEventListener("click", () => {
    if (basin?.next) {
        advance(basin.next);
    }
});
directions.querySelectorAll("button").forEach(
    button => button.addEventListener("click", () => advance(button.value)));
window.addEventListener("keydown", event => {
    if (world && keys[event.key]) {
        event.preventDefault();
        advance(keys[event.key]);
    }
});
window.addEventListener("pagehide", clear);
