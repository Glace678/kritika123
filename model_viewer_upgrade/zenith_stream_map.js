// 【模块职责】按原有顺序绑定地图浏览器的交互和初始请求。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {clearPreload, preloadOther, readJson, selectMap} from '/zenith-stream-catalog.js';
import {pauseClimate, resumeClimate, stopClimate} from '/zenith-stream-climate.js';
import {toggleEffects} from '/zenith-stream-effects.js';
import {readGroundAtClick, updateMud} from '/zenith-stream-ground.js';
import {clearMaterialTextures} from '/zenith-stream-material.js';
import {
  ascentSwitch, climateSwitch, fxSwitch, groundProbe, item, mapSelect, meshCanvas, meshSwitch,
  mudSwitch, preloadButton, preloadClear, reflectionSwitch, scarSwitch, splashSwitch, status,
  streamSession, surfaceSwitch, textureBudget, view, walkControls, walkOpen, warningSwitch,
  warpWarm
} from '/zenith-stream-session.js';
import {stopWalkSplash} from '/zenith-stream-splash.js';
import {requestStride, resetSurface, startWalk, stopWalk} from '/zenith-stream-walk.js';

async function start() {
    try {
        streamSession.catalogue = await readJson("/zenith/stream-map/maps");
        for (const [slot, [key]] of streamSession.catalogue.entries()) {
            mapSelect.add(new Option(key, slot));
        }
        mapSelect.disabled = streamSession.catalogue.length < 2;
        await selectMap();
    } catch {
        status.textContent = "没有可显示的已验证缓存布局";
    }
}

document.querySelector("#stream-walk-start").addEventListener("click", () => startWalk(false));

document.querySelector("#stream-walk-stop").addEventListener("click", stopWalk);

surfaceSwitch.addEventListener("change", () => {
    resetSurface();
    streamSession.redraw?.();
});

meshSwitch.addEventListener("change", () => {
    if (!meshSwitch.checked && surfaceSwitch.checked) {
        surfaceSwitch.checked = false;
        resetSurface();
        streamSession.redraw?.();
    }
});

ascentSwitch.addEventListener("change", () => streamSession.redraw?.());

walkOpen.addEventListener("change", () => startWalk(walkOpen.checked));

walkControls.querySelectorAll("button").forEach(
    button => button.addEventListener("click", () => requestStride(button.value)));

splashSwitch.addEventListener("change", stopWalkSplash);

document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
        stopWalkSplash();
    }
});

window.addEventListener("pagehide", stopWalkSplash);

preloadButton.addEventListener("click", () => preloadOther());

warpWarm.addEventListener("change", () => {
    if (!warpWarm.checked && streamSession.warmed?.automatic) {
        clearPreload();
    }
});

preloadClear.addEventListener("click", () => clearPreload("预读已清除"));

window.addEventListener("pagehide", () => clearPreload());

mapSelect.addEventListener("change", selectMap);

fxSwitch.addEventListener("change", toggleEffects);

item.addEventListener("change", () => streamSession.redraw?.());

mudSwitch.addEventListener("change", () => {
    updateMud(!mudSwitch.checked);
    streamSession.redrawMeshes?.();
});

meshSwitch.addEventListener("change", () => {
    groundProbe.textContent = "";
    mudSwitch.disabled = !meshSwitch.checked || !streamSession.mudMeshes.length || !streamSession.walkProfile;
    if (mudSwitch.disabled) {
        mudSwitch.checked = false;
        updateMud(true);
    }
    streamSession.redrawMeshes?.();
});

meshCanvas.addEventListener("click", readGroundAtClick);

scarSwitch.addEventListener("change", () => {
    if (!scarSwitch.checked) {
        streamSession.groundScar = null;
        streamSession.redrawMeshes?.();
    }
});

warningSwitch.addEventListener("change", () => streamSession.redrawMeshes?.());

item.addEventListener("change", () => streamSession.redrawMeshes?.());

view.addEventListener("change", () => {
    groundProbe.textContent = "";
    streamSession.redraw?.();
    streamSession.redrawMeshes?.();
});

textureBudget.addEventListener("change", () => {
    clearMaterialTextures();
    streamSession.redrawMeshes?.();
});

reflectionSwitch.addEventListener("change", () => streamSession.redrawMeshes?.());

climateSwitch.addEventListener("change", () => {
    stopClimate();
    streamSession.redrawMeshes?.();
    resumeClimate();
});

document.addEventListener("visibilitychange", () => {
    pauseClimate();
    resumeClimate();
});

window.addEventListener("pagehide", pauseClimate);

window.addEventListener("pageshow", resumeClimate);

start();
