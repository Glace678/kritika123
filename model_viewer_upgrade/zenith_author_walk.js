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
let world = null;
let actor = null;
let epoch = 0;
let busy = false;

function clear() {
    ++epoch;
    world = actor = null;
    busy = false;
    directions.hidden = true;
    pixels.clearRect(0, 0, canvas.width, canvas.height);
    status.textContent = "";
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

function draw(result) {
    pixels.clearRect(0, 0, canvas.width, canvas.height);
    for (const cell of world.cells) {
        tile(cell, "#c6d5d4");
    }
    tile(actor, "#16a077");
    status.dataset.cell = actor;
    status.dataset.layout = world.layoutSha256;
    status.textContent = world.stage + " · " + world.sector + " · " + result.status
        + " · XYZ mm [" + result.xyzMm.join(", ") + "]";
}

async function start() {
    clear();
    const ticket = epoch;
    try {
        const layout = await request("/layout");
        if (ticket === epoch) {
            world = layout;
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
    const ticket = epoch;
    try {
        const result = await request("/step/" + actor + "/" + direction);
        if (ticket === epoch) {
            actor = result.cell;
            draw(result);
        }
    } catch {
        if (ticket === epoch) {
            clear();
            status.textContent = "步行预览中止";
        }
    } finally {
        if (ticket === epoch) {
            busy = false;
        }
    }
}

document.querySelector("#start").addEventListener("click", start);
document.querySelector("#stop").addEventListener("click", clear);
directions.querySelectorAll("button").forEach(
    button => button.addEventListener("click", () => advance(button.value)));
window.addEventListener("keydown", event => {
    if (world && keys[event.key]) {
        event.preventDefault();
        advance(keys[event.key]);
    }
});
window.addEventListener("pagehide", clear);
