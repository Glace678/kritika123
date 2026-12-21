// 【模块职责】绑定和显示原有环境预览特效。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {delta} from '/zenith-stream-project.js';
import {ctx, fxStatus, fxSwitch, streamSession, view} from '/zenith-stream-session.js';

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

function waterParticle(entry, seconds, i) {
    const age = (seconds * .9 + i / 20) % 1;
    const angle = i * 2.3999632;
    const distance = age * entry.radius;
    const [x, y, z] = entry.position;
    const world = [x + Math.cos(angle) * distance, y + 2.8 * entry.radius * age * (1 - age),
                   z + Math.sin(angle) * distance];
    return [world, (1 - age) * entry.strength];
}

function emitWater(entry, project, seconds) {
    for (let i = 0; i < 20; i++) {
        const [world, opacity] = waterParticle(entry, seconds, i);
        const [a, b, depth] = project(world);
        if (view.value === "perspective" && depth <= .01) {
            continue;
        }
        ctx.fillStyle = "rgba(44,222,255," + opacity + ")";
        ctx.beginPath();
        ctx.arc(a, b, 1.8, 0, Math.PI * 2);
        ctx.fill();
    }
}

function emitMissingBeacon(entry, project, seconds) {
    const [x, y, z] = entry.position;
    const ratio = .85 + .15 * Math.sin(seconds * 3);
    const radius = entry.radius * ratio;
    const top = project([x, y + radius * 1.6, z]);
    const foot = project([x, y, z]);
    const ring = [];
    for (let index = 0; index < 16; index++) {
        const angle = index * Math.PI / 8;
        const point = [x + radius * Math.cos(angle), y, z + radius * Math.sin(angle)];
        ring.push(project(point));
    }
    if (view.value === "perspective" && [...ring, top, foot].some(point => point[2] <= .01)) {
        return;
    }
    ctx.strokeStyle = "rgba(243,83,255," + entry.strength + ")";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(ring[0][0], ring[0][1]);
    for (const [px, py] of ring.slice(1)) {
        ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.moveTo(foot[0], foot[1]);
    ctx.lineTo(top[0], top[1]);
    ctx.stroke();
    ctx.fillStyle = "#f353ff";
    ctx.beginPath();
    ctx.arc(top[0], top[1], 3, 0, Math.PI * 2);
    ctx.fill();
}

function bindPreviewEffects(doc) {
    const effects = doc.authoredEffects ?? [];
    const known = new Map(doc.environment.map(entry => [entry.index, entry]));
    if (!Array.isArray(effects) || effects.length > 16 || effects.some(entry => {
        const original = known.get(entry.index);
        return !original || original.resource !== entry.resource ||
            original.position.some((value, axis) => value !== entry.position[axis]) ||
            !validPreviewKind(entry);
    })) {
        throw new Error("invalid author effects");
    }
    fxSwitch.disabled = !effects.length;
    const suppressed = doc.authorFallbackSuppressed ?? 0;
    fxStatus.textContent = effects.length + " 个作者特效绑定";
    if (suppressed) {
        fxStatus.textContent += " · " + suppressed + " 个信标未启用（缓存已有同名资源）";
    }
    return effects;
}

function validPreviewKind(entry) {
    if (entry.kind === "missing-author-beacon") {
        return entry.fallback === "absent-from-local-cache";
    }
    return ["warm-light", "water-splash"].includes(entry.kind);
}

function drawEffects(effects, project, seconds) {
    for (const entry of effects) {
        if (entry.kind === "warm-light") {
            emitLight(entry, project, seconds);
        } else if (entry.kind === "water-splash") {
            emitWater(entry, project, seconds);
        } else {
            emitMissingBeacon(entry, project, seconds);
        }
    }
}

function stopEffects() {
    cancelAnimationFrame(streamSession.fxFrame);
    streamSession.fxFrame = 0;
    streamSession.fxStart = 0;
}

function animateEffects(now) {
    if (!streamSession.redraw || !fxSwitch.checked) {
        stopEffects();
        return;
    }
    streamSession.fxStart ||= now;
    streamSession.redraw((now - streamSession.fxStart) * .001);
    streamSession.fxFrame = requestAnimationFrame(animateEffects);
}

function toggleEffects() {
    stopEffects();
    streamSession.redraw?.();
    if (streamSession.redraw && fxSwitch.checked) {
        streamSession.fxFrame = requestAnimationFrame(animateEffects);
    }
}

export {bindPreviewEffects, drawEffects, stopEffects, toggleEffects, waterParticle};
