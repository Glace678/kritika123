// 【模块职责】执行角色在已验布局中的步进、表面与攀升显示。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {clearPreload, warmOnApproach} from '/zenith-stream-catalog.js';
import {trackMudStep} from '/zenith-stream-ground.js';
import {projection} from '/zenith-stream-project.js';
import {
  ascentSwitch, ctx, meshSwitch, splashSwitch, streamSession, surfaceOptions, surfaceSwitch,
  view, walkControls, walkOpen, walkPanel, walkStatus, warpOptions, warpWarm
} from '/zenith-stream-session.js';
import {stopWalkSplash, triggerWalkSplash} from '/zenith-stream-splash.js';

function resetSurface() {
    cancelAnimationFrame(streamSession.surfaceFrame);
    streamSession.surfaceFrame = 0;
    streamSession.surfacePosition = null;
}

function stopWalk() {
    resetSurface();
    surfaceSwitch.checked = false;
    surfaceSwitch.disabled = true;
    stopWalkSplash();
    splashSwitch.checked = false;
    splashSwitch.disabled = true;
    streamSession.walkEpoch++;
    warpWarm.checked = false;
    warpWarm.disabled = true;
    streamSession.usedWarpWarm = false;
    if (streamSession.warmed?.automatic) {
        clearPreload();
    }
    streamSession.walkBusy = false;
    streamSession.walkActor = null;
    streamSession.ascentBranches = [];
    ascentSwitch.checked = false;
    ascentSwitch.disabled = true;
    walkOpen.checked = false;
    walkOpen.disabled = true;
    walkControls.hidden = true;
    walkStatus.textContent = "";
    delete walkStatus.dataset.cell;
    streamSession.redraw?.();
}

function showWalkActor(actor) {
    streamSession.walkActor = actor;
    walkControls.hidden = false;
    walkStatus.dataset.cell = actor.cell;
    walkStatus.textContent = actor.status + " · XYZ mm [" + actor.xyzMm.join(", ") + "]";
    streamSession.redraw?.();
}

async function walkRequest(path) {
    const response = await fetch("/zenith/author-walk" + path, {cache: "no-store"});
    if (!response.ok) {
        throw new Error("author walk unavailable");
    }
    return response.json();
}

async function startWalk(mode) {
    const enabled = splashSwitch.checked;
    stopWalk();
    if (!streamSession.walkProfile || (mode && !streamSession.walkProfile.opened)) {
        return;
    }
    const ticket = streamSession.walkEpoch;
    streamSession.walkBusy = true;
    try {
        const data = await walkRequest(mode ? "/layout/open" : "/layout");
        if (ticket !== streamSession.walkEpoch) {
            return;
        }
        const digest = mode ? streamSession.walkProfile.opened : streamSession.walkProfile.closed;
        if (data.sourceSha256 !== streamSession.walkProfile.sourceSha256 || data.layoutSha256 !== digest ||
                data.start !== streamSession.walkProfile.cell ||
                data.xyzMm.some((value, i) => value !== streamSession.walkProfile.xyzMm[i])) {
            throw new Error("author walk map identity");
        }
        surfaceSwitch.disabled = !streamSession.walkProfile.surface;
        streamSession.ascentBranches = streamSession.walkProfile.dualAscent?.[mode ? "open" : "closed"] ?? [];
        ascentSwitch.disabled = streamSession.ascentBranches.length === 0;
        splashSwitch.disabled = Object.keys(streamSession.walkProfile.water).length === 0;
        warpWarm.disabled = !streamSession.walkProfile.warpWarm;
        splashSwitch.checked = enabled && !splashSwitch.disabled;
        walkOpen.disabled = !streamSession.walkProfile.opened;
        walkOpen.checked = mode;
        showWalkActor({cell: data.start, xyzMm: data.xyzMm, status: "ready"});
    } catch {
        if (ticket === streamSession.walkEpoch) {
            stopWalk();
        }
    } finally {
        if (ticket === streamSession.walkEpoch) {
            streamSession.walkBusy = false;
        }
    }
}

async function requestStride(direction) {
    if (!streamSession.walkActor || streamSession.walkBusy || streamSession.surfaceFrame) {
        return;
    }
    stopWalkSplash();
    const ticket = streamSession.walkEpoch;
    const before = streamSession.walkActor;
    const mode = walkOpen.checked ? "/open" : "";
    streamSession.walkBusy = true;
    try {
        const step = await walkRequest(`/step${mode}/${streamSession.walkActor.cell}/${direction}`);
        if (ticket === streamSession.walkEpoch) {
            if (surfaceSwitch.checked && step.status === "moved" && !playSurface(before, step)) {
                walkStatus.textContent = "此步不在绑定的作者网格上";
                return;
            }
            showWalkActor(step);
            if (surfaceSwitch.checked) {
                return;
            }
            triggerWalkSplash(before, step);
            warmOnApproach(before, step);
            trackMudStep(step);
        }
    } catch {
        if (ticket === streamSession.walkEpoch) {
            stopWalk();
        }
    } finally {
        if (ticket === streamSession.walkEpoch) {
            streamSession.walkBusy = false;
        }
    }
}

function drawAscentBranch(project, branch) {
    const points = branch.points.map(project);
    if (view.value === "perspective" && points.some(point => point[2] <= .01)) {
        return;
    }
    ctx.strokeStyle = "#00a2ab";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(...points[0].slice(0, 2));
    for (const point of points.slice(1)) {
        ctx.lineTo(...point.slice(0, 2));
    }
    ctx.stroke();
    const [x, y] = points.at(-1);
    ctx.fillStyle = branch.endpoint === "boundary" ? "#eef4fc" : "#df699e";
    ctx.fillRect(x - 2, y - 2, 5, 5);
}

function drawWalkAscent(project) {
    if (!ascentSwitch.checked) {
        return;
    }
    ctx.save();
    for (const branch of streamSession.ascentBranches) {
        drawAscentBranch(project, branch);
    }
    ctx.restore();
}

function surfacePath(before, step) {
    const { cells, pointsMm } = streamSession.walkProfile.surface;
    if (before.cell === cells[0] && step.cell === cells[1]) {
        return pointsMm;
    }
    if (before.cell === cells[1] && step.cell === cells[0]) {
        return [...pointsMm].reverse();
    }
    return null;
}

function playSurface(before, step) {
    const path = surfacePath(before, step);
    if (!path || !meshSwitch.checked) {
        return false;
    }
    streamSession.surfacePosition = path[0];
    const start = performance.now();
    const animate = (now) => {
        const progress = Math.min(2, Math.max(0, (now - start) / 160));
        if (progress < 2) {
            const leg = Math.floor(progress);
            const fraction = progress - leg;
            streamSession.surfacePosition = path[leg].map((value, i) =>
                value + fraction * (path[leg + 1][i] - value));
            streamSession.surfaceFrame = requestAnimationFrame(animate);
        } else {
            resetSurface();
        }
        streamSession.redraw?.();
    };
    streamSession.surfaceFrame = requestAnimationFrame(animate);
    return true;
}

function drawWalkActor(project) {
    if (!streamSession.walkActor) {
        return;
    }
    const positionMm = streamSession.surfacePosition ?? streamSession.walkActor.xyzMm;
    const [x, y, depth] = project(positionMm.map(value => value / 1000));
    if (view.value === "perspective" && depth <= .01) {
        return;
    }
    ctx.fillStyle = "#00f5b8";
    ctx.strokeStyle = "#002f29";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(x, y, 8, 0, 2 * Math.PI);
    ctx.fill();
    ctx.stroke();
}

function bindWalkPreview(doc, area) {
    streamSession.walkProfile = doc.authorWalk ?? null;
    walkPanel.hidden = !streamSession.walkProfile;
    surfaceOptions.hidden = !streamSession.walkProfile?.surface;
    warpOptions.hidden = !streamSession.walkProfile?.warpWarm;
    streamSession.walkProjection = streamSession.walkProfile ? (() => projection(area)) : null;
}

export {
  bindWalkPreview, drawWalkActor, drawWalkAscent, requestStride, resetSurface, startWalk,
  stopWalk
};
