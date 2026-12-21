// 【模块职责】投影探测地面、泥痕与局部倒影。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {materialTexture} from '/zenith-stream-material.js';
import {meshTriangles} from '/zenith-stream-mesh.js';
import {cross, delta} from '/zenith-stream-project.js';
import {
  MUD_LIMIT, groundProbe, meshCanvas, meshColors, meshSwitch, mudSpots, mudStatus, mudSwitch,
  scarSwitch, streamSession, view
} from '/zenith-stream-session.js';

function bindMud(target, entry) {
    const spots = mudSpots.filter(mark => mark.mesh === entry);
    target.gl.uniform1i(target.mudCount, spots.length);
    if (spots.length) {
        target.gl.uniform2fv(target.mudSpots, spots.flatMap(mark => mark.point));
    }
}

function terrainTriangleContains(a, b, c, point) {
    const signs = [[a, b], [b, c], [c, a]].map(([first, second]) =>
        (second[0] - first[0]) * (point[2] - first[2]) -
        (second[2] - first[2]) * (point[0] - first[0]));
    return signs.every(value => value <= 1e-8) || signs.every(value => value >= -1e-8);
}

function mudAt(mesh, point) {
    if (Math.fround(point[1]) !== mesh.mudY) {
        return false;
    }
    for (let offset = 0; offset < mesh.indices.length; offset += 3) {
        const [a, b, c] = mesh.indices.slice(offset, offset + 3).map(index => mesh.vertices[index]);
        if (terrainTriangleContains(a, b, c, point)) {
            return true;
        }
    }
    return false;
}

function updateMud(clear = false) {
    if (clear) {
        mudSpots.length = 0;
    }
    mudStatus.textContent = mudSwitch.checked ? "作者面足迹 " + mudSpots.length + " / " + MUD_LIMIT : "";
}

function trackMudStep(step) {
    if (!mudSwitch.checked || !meshSwitch.checked || step.status !== "moved" || step.pathMm.length !== 3) {
        return;
    }
    const point = step.xyzMm.map(value => value / 1000);
    const candidates = streamSession.mudMeshes.filter(mesh => mudAt(mesh, point));
    if (candidates.length !== 1) {
        return;
    }
    const mesh = candidates[0];
    const [x, , z] = delta(point, mesh.position);
    if (!mudSpots.some(mark => mark.mesh === mesh && mark.point[0] === x && mark.point[1] === z)) {
        mudSpots.push({mesh, point: [x, z]});
        if (mudSpots.length > MUD_LIMIT) {
            mudSpots.shift();
        }
        updateMud();
        streamSession.redrawMeshes?.();
    }
}

function mirrorEntries(meshes, floor) {
    return meshes.filter(entry => entry !== floor && entry.vertices.every(point => point[1] >= floor.reflectorY)
        && entry.vertices.some(point => point[1] > floor.reflectorY));
}

function drawMirrors(target, instances, eye) {
    const {gl, color, textured, objectToEye} = target;
    for (const {entry, vertices, tint, image} of instances) {
        gl.uniform3fv(objectToEye, delta(eye, entry.position));
        gl.uniform3fv(color, tint);
        gl.uniform1i(textured, Number(image !== null));
        gl.bindTexture(gl.TEXTURE_2D, image);
        gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STREAM_DRAW);
        gl.drawArrays(gl.TRIANGLES, 0, vertices.length / 10);
    }
}

function visibleFloorStencil(gl, points) {
    gl.clear(gl.STENCIL_BUFFER_BIT);
    gl.enable(gl.STENCIL_TEST);
    gl.stencilFunc(gl.ALWAYS, 1, 0xff);
    gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
    gl.colorMask(false, false, false, false);
    gl.depthMask(false);
    gl.depthFunc(gl.EQUAL);
    gl.bufferData(gl.ARRAY_BUFFER, points, gl.STREAM_DRAW);
    gl.drawArrays(gl.TRIANGLES, 0, points.length / 10);
    gl.stencilFunc(gl.EQUAL, 1, 0xff);
    gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
}

function reflectWetGround(target, meshes, project, wetness, eye) {
    const {gl, reflected, wetness: amount} = target;
    const floor = meshes.find(entry => Number.isFinite(entry.reflectorY));
    if (!floor || eye[1] <= floor.reflectorY || !materialTexture(gl, floor.texture)) {
        return;
    }
    const instances = mirrorEntries(meshes, floor).map(entry => ({
        entry, vertices: meshTriangles(entry, project, null, floor.reflectorY),
        tint: meshColors[meshes.indexOf(entry) % meshColors.length], image: materialTexture(gl, entry.texture)
    }));
    visibleFloorStencil(gl, meshTriangles(floor, project, null));
    gl.depthMask(true);
    gl.depthFunc(gl.LESS);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.uniform1i(reflected, 1);
    gl.uniform1f(amount, wetness);
    drawMirrors(target, instances, eye);
    gl.colorMask(true, true, true, true);
    gl.depthFunc(gl.EQUAL);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    drawMirrors(target, instances, eye);
    gl.disable(gl.BLEND);
    gl.disable(gl.STENCIL_TEST);
    gl.depthFunc(gl.LESS);
    gl.uniform1i(reflected, 0);
}

function probeWeights(vertices, x, y) {
    const [a, b, c] = vertices;
    const denominator = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1]);
    if (Math.abs(denominator) < 1e-8) {
        return null;
    }
    const first = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / denominator;
    const second = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / denominator;
    const weights = [first, second, 1 - first - second];
    return weights.some(weight => weight < 0) ? null : weights;
}

function probeTriangle(world, project, x, y) {
    const screen = world.map(project);
    const perspective = view.value === "perspective";
    if (perspective && screen.some(vertex => vertex[2] <= .01)) {
        return null;
    }
    const weights = probeWeights(screen, x, y);
    if (!weights) {
        return null;
    }
    let depth = 0;
    let total = 0;
    const xyz = [0, 0, 0];
    for (const [index, weight] of weights.entries()) {
        const z = screen[index][2];
        const corrected = perspective ? weight / z : weight;
        depth += weight * Math.tanh(z * .03);
        total += corrected;
        for (const [axis, value] of world[index].entries()) {
            xyz[axis] += corrected * value;
        }
    }
    const normal = cross(delta(world[1], world[0]), delta(world[2], world[0]));
    const up = normal[1] / Math.hypot(...normal);
    return {depth, up, xyz: xyz.map(value => value / total)};
}

function probeVisibleGround(meshes, project, x, y) {
    let closest = null;
    for (const entry of meshes) {
        for (let offset = 0; offset < entry.indices.length; offset += 3) {
            const triangle = entry.indices.slice(offset, offset + 3).map(index => entry.vertices[index]);
            const candidate = probeTriangle(triangle, project, x, y);
            if (candidate && (!closest || candidate.depth < closest.depth)) {
                closest = {...candidate, entry, offset};
            }
        }
    }
    return closest?.up > .8 ? closest : null;
}

function describeGround(contact) {
    if (!contact) {
        return "未命中朝上的可见作者三角面";
    }
    const xyz = contact.xyz.map(value => value.toFixed(3)).join(", ");
    const slope = (Math.acos(Math.min(1, contact.up)) * 180 / Math.PI).toFixed(1);
    return `作者地表 XYZ [${xyz}] · 坡度 ${slope}°`;
}

function readGroundAtClick(event) {
    if (!meshSwitch.checked || meshCanvas.hidden || !streamSession.probeCurrent) {
        return;
    }
    const rect = meshCanvas.getBoundingClientRect();
    const x = event.offsetX * meshCanvas.width / meshCanvas.clientWidth;
    const y = event.offsetY * meshCanvas.height / meshCanvas.clientHeight;
    if (rect.width > 0 && rect.height > 0) {
        const contact = streamSession.probeCurrent(x, y);
        groundProbe.textContent = describeGround(contact);
        if (scarSwitch.checked) {
            streamSession.groundScar = contact;
            streamSession.redrawMeshes?.();
        }
    }
}

function resetScar() {
    streamSession.groundScar = null;
    scarSwitch.checked = false;
    scarSwitch.disabled = true;
}

export {
  bindMud, mirrorEntries, probeVisibleGround, readGroundAtClick, reflectWetGround, resetScar,
  trackMudStep, updateMud
};
