// 【模块职责】按地图目录选择、预加载或抛弃陈旧响应。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {clearView, layoutIdentity, show} from '/zenith-stream-display.js';
import {
  PRELOAD_MAX, PRELOAD_MS, mapSelect, preloadButton, preloadClear, preloadStatus, status,
  streamSession, warpWarm
} from '/zenith-stream-session.js';

async function readJson(path) {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) {
        throw new Error("no pinned layout");
    }
    return response.json();
}

function clearPreload(note = "") {
    const last = streamSession.warmed;
    streamSession.warmed = null;
    if (last) {
        last.controller.abort();
        clearTimeout(last.timer);
    }
    preloadClear.disabled = true;
    preloadButton.disabled = streamSession.catalogue.length !== 2 || !status.dataset.sourceSha256;
    preloadStatus.textContent = note;
}

async function fetchWarmLayout(entry) {
    const request = {cache: "no-store", signal: entry.controller.signal};
    const response = await fetch(`/zenith/stream-map/layout/${entry.slot}`, request);
    const textLength = response.headers.get("Content-Length") ?? "";
    const length = Number(textLength);
    if (!response.ok || !/^[0-9]+$/.test(textLength) || length <= 0 || length > PRELOAD_MAX) {
        throw new Error("preview snapshot size or verification");
    }
    const payload = await response.arrayBuffer();
    if (payload.byteLength !== length) {
        throw new Error("truncated preview snapshot");
    }
    return JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(payload));
}

function warmOnApproach(before, step) {
    const plan = streamSession.walkProfile?.warpWarm;
    if (!plan || !warpWarm.checked || streamSession.usedWarpWarm || streamSession.warmed ||
            step.status !== "moved" ||
            before.cell === step.cell || step.cell !== plan.cell || step.pathMm.length !== 3) {
        return;
    }
    const expected = streamSession.catalogue[plan.slot];
    if (plan.slot !== 1 - Number(mapSelect.value) || !expected || expected[0] !== plan.key ||
            expected[1] !== plan.sha256) {
        return;
    }
    streamSession.usedWarpWarm = true;
    preloadOther(true);
}

async function preloadOther(automatic = false) {
    if (streamSession.warmed || streamSession.catalogue.length !== 2 || !status.dataset.sourceSha256) {
        return;
    }
    const slot = 1 - Number(mapSelect.value);
    const entry = {slot, identity: streamSession.catalogue[slot], generation: streamSession.generation,
        automatic, controller: new AbortController(),
        expires: performance.now() + PRELOAD_MS, timer: null, layout: null};
    streamSession.warmed = entry;
    entry.timer = setTimeout(() => {
        if (streamSession.warmed === entry) {
            clearPreload("预读快照已到期");
        }
    }, PRELOAD_MS);
    preloadButton.disabled = true;
    preloadClear.disabled = false;
    preloadStatus.textContent = "正在预读另一地图（未激活）";
    try {
        const layout = await fetchWarmLayout(entry);
        if (streamSession.warmed !== entry || entry.generation !== streamSession.generation) {
            return;
        }
        if (!layoutIdentity(layout, entry.identity)) {
            throw new Error("preview snapshot identity mismatch");
        }
        entry.layout = layout;
        preloadStatus.textContent = "另一地图已校验；选择它可使用一次";
    } catch {
        if (streamSession.warmed === entry) {
            clearPreload("预读未通过；选择地图时正常校验");
        }
    }
}

function takePreload(slot, selected) {
    let layout = null;
    const cached = streamSession.warmed;
    if (cached && cached.slot === slot && cached.generation === streamSession.generation &&
            performance.now() < cached.expires && layoutIdentity(cached.layout, selected)) {
        layout = cached.layout;
    }
    clearPreload();
    return layout;
}

async function selectMap() {
    const slot = Number(mapSelect.value);
    const selected = streamSession.catalogue[slot];
    const snapshot = takePreload(slot, selected);
    const current = ++streamSession.generation;
    clearView();
    status.textContent = "正在从本机缓存读取";
    try {
        const doc = snapshot ?? await readJson(`/zenith/stream-map/layout/${slot}`);
        if (current === streamSession.generation) {
            show(doc, selected);
            if (snapshot) {
                preloadStatus.textContent = "已使用一次预读快照";
            }
        }
    } catch {
        if (current === streamSession.generation) {
            clearView();
            status.textContent = "此地图不可用：缓存缺失或校验失败";
        }
    }
}

export {clearPreload, preloadOther, readJson, selectMap, warmOnApproach};
