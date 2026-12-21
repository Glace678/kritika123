// 【模块职责】装配和清除当前地图画面及其数据集。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {atmosphere, stopClimate} from '/zenith-stream-climate.js';
import {bindPreviewEffects, drawEffects, stopEffects} from '/zenith-stream-effects.js';
import {mirrorEntries, probeVisibleGround, resetScar, updateMud} from '/zenith-stream-ground.js';
import {checkedMesh} from '/zenith-stream-material.js';
import {clearMeshes, drawMeshes, meshSetup} from '/zenith-stream-mesh.js';
import {
  bounds, marker, perspectiveEye, pointsOf, projection, region, regionsOf
} from '/zenith-stream-project.js';
import {
  canvas, climateSwitch, ctx, fxStatus, fxSwitch, groundProbe, item, meshSwitch, mudSwitch,
  position, preloadButton, reflectionSwitch, scarSwitch, status, streamSession, textureBudget,
  view, walkPanel, warningSwitch, warpOptions
} from '/zenith-stream-session.js';
import {bindWalkPreview, drawWalkActor, drawWalkAscent, stopWalk} from '/zenith-stream-walk.js';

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
    drawWalkAscent(project);
    drawWalkActor(project);
    const chosen = item.value === "" ? null : marks[Number(item.value)];
    position.textContent = "";
    if (chosen) {
        const xyz = chosen.position.join(", ");
        position.textContent = `${chosen.kind} · ${chosen.resource} · XYZ [${xyz}]`;
    }
}

function clearView() {
    warpOptions.hidden = true;
    streamSession.mudMeshes = [];
    mudSwitch.checked = false;
    mudSwitch.disabled = true;
    updateMud(true);
    preloadButton.disabled = true;
    streamSession.redraw = null;
    stopWalk();
    streamSession.walkProfile = null;
    streamSession.walkProjection = null;
    walkPanel.hidden = true;
    reflectionSwitch.checked = false;
    reflectionSwitch.disabled = true;
    resetScar();
    streamSession.probeCurrent = null;
    groundProbe.textContent = "";
    clearMeshes();
    stopClimate();
    climateSwitch.checked = false;
    climateSwitch.disabled = true;
    warningSwitch.checked = false;
    warningSwitch.disabled = true;
    meshSwitch.checked = false;
    meshSwitch.disabled = true;
    stopEffects();
    streamSession.redraw = null;
    streamSession.redrawMeshes = null;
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

function layoutIdentity(doc, [key, expected]) {
    return doc?.schema === "zenith-streamed-map-layout-v1" && doc.installed === false &&
        doc.map === key && doc.sourceSha256 === expected;
}

function redrawLayoutMeshes(marks, meshes, area) {
    const picked = item.value === "" ? null : marks[Number(item.value)];
    const index = picked?.kind === "模型位置" ? picked.index : -1;
    warningSwitch.disabled = !meshSwitch.checked || !meshes.some(mesh => mesh.index === index);
    if (warningSwitch.disabled) {
        warningSwitch.checked = false;
    }
    scarSwitch.disabled = !meshSwitch.checked || !meshes.length;
    if (scarSwitch.disabled) {
        resetScar();
    }
    if (meshSwitch.checked && meshes.length) {
        streamSession.meshSurface ??= meshSetup();
    }
    const dxt1 = streamSession.meshSurface?.gl.getExtension("WEBGL_compressed_texture_s3tc");
    const textures = meshes.some(mesh => mesh.texture?.rgba || (dxt1 && mesh.texture?.dxt1));
    textureBudget.disabled = !meshSwitch.checked || !textures;
    climateSwitch.disabled = textureBudget.disabled || textureBudget.value === "0";
    if (climateSwitch.disabled) {
        climateSwitch.checked = false;
        stopClimate();
    }
    const eye = view.value === "perspective" ? perspectiveEye(area) : null;
    const floor = meshes.find(entry => Number.isFinite(entry.reflectorY));
    reflectionSwitch.disabled = !eye || !climateSwitch.checked || !floor ||
        !streamSession.meshSurface?.gl.getContextAttributes()?.stencil || !mirrorEntries(meshes, floor).length;
    if (reflectionSwitch.disabled) {
        reflectionSwitch.checked = false;
    }
    drawMeshes(meshes, projection(area), index, atmosphere(), eye);
}

function show(doc, [key, expected]) {
    if (!layoutIdentity(doc, [key, expected])) {
        throw new Error("map layout schema");
    }
    const marks = pointsOf(doc);
    const regions = regionsOf(doc);
    if (doc.environmentCoverage.instances !== doc.environment.length ||
            doc.environmentCoverage.occupied !== regions.length) {
        throw new Error("coverage identity");
    }
    const area = bounds(marks, regions);
    bindWalkPreview(doc, area);
    for (const [id, entry] of marks.entries()) {
        item.add(new Option(`${entry.kind} ${entry.index + 1} · ${entry.resource}`, id));
    }
    item.disabled = marks.length === 0;
    view.disabled = false;
    const effects = bindPreviewEffects(doc);
    const meshes = doc.authoredMeshes ?? [];
    if (!Array.isArray(meshes) || meshes.length > 8 || meshes.some(mesh => !checkedMesh(mesh, doc.objects))) {
        throw new Error("invalid author meshes");
    }
    meshSwitch.disabled = !meshes.length;
    streamSession.mudMeshes = meshes.filter(mesh => mesh.texture && Number.isFinite(mesh.mudY));
    streamSession.probeCurrent = (x, y) => probeVisibleGround(meshes, projection(area), x, y);
    streamSession.redraw = (seconds = 0) => draw(marks, regions, area, fxSwitch.checked ? effects : [], seconds);
    streamSession.redrawMeshes = () => redrawLayoutMeshes(marks, meshes, area);
    streamSession.redraw();
    status.textContent = `${doc.map} · 模型 ${doc.objects.length}` +
        ` · 环境 ${doc.environment.length} · 覆盖 ${regions.length}`;
    status.dataset.sourceSha256 = doc.sourceSha256;
    preloadButton.disabled = streamSession.catalogue.length !== 2;
}

export {clearView, layoutIdentity, show};
