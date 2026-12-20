// 【模块职责】把已完整验证的地图摆件和 8 米环境体素画成本机双视图。
// 【上游入口与下游输出】仅固定回环 JSON；默认只画标记，显式选项绘制作者网格。
// 【线程模型与不变量】浏览器只持有当前快照；换图先清屏，过时响应不能恢复旧布局。
// 【安全修改指南】禁止路径表单、HTML 注入与地图几何授权；标记本身不代表资产可运行。
"use strict";
import {authoredWeather, percent} from "/zenith-authored-weather.js";
import {daylight, photometry} from "/zenith-daylight.js";

const canvas = document.querySelector("#stream-canvas");
const ctx = canvas.getContext("2d");
const view = document.querySelector("#stream-view");
const mapSelect = document.querySelector("#stream-map");
const preloadButton = document.querySelector("#stream-preload");
const preloadClear = document.querySelector("#stream-preload-clear");
const preloadStatus = document.querySelector("#stream-preload-status");
const PRELOAD_MAX = 4 * 1024 ** 2;
const PRELOAD_MS = 10000;
let warmed = null;
const item = document.querySelector("#stream-item");
const status = document.querySelector("#stream-status");
const position = document.querySelector("#stream-position");
const fxSwitch = document.querySelector("#stream-fx");
const fxStatus = document.querySelector("#stream-fx-status");
const meshSwitch = document.querySelector("#stream-mesh");
const warningSwitch = document.querySelector("#stream-warning");
const climateSwitch = document.querySelector("#stream-climate");
const ddsStatus = document.querySelector("#stream-dds-status");
const textureBudget = document.querySelector("#stream-texture-budget");
const textureBudgetStatus = document.querySelector("#stream-texture-budget-status");
const reflectionSwitch = document.querySelector("#stream-reflection");
const climateStatus = document.querySelector("#stream-climate-status");
const meshCanvas = document.querySelector("#stream-mesh-canvas");
const meshColors = [[.98, .58, .22], [.24, .76, .99], [.65, .8, .35]];
const groundProbe = document.querySelector("#stream-ground-probe");
const scarSwitch = document.querySelector("#stream-scar");
let groundScar = null;
const mudSwitch = document.querySelector("#stream-mud");
const mudStatus = document.querySelector("#stream-mud-status");
const mudSpots = [];
const MUD_LIMIT = 8;
let mudMeshes = [];
let probeCurrent = null;
let meshSurface = null;
const liveTextures = new Map();
let residentMaterialBytes = 0;

const walkPanel = document.querySelector("#stream-author-walk");
const walkOpen = document.querySelector("#stream-walk-open");
const ascentSwitch = document.querySelector("#stream-walk-ascent");
let ascentBranches = [];
const surfaceOptions = document.querySelector("#stream-surface-options");
const surfaceSwitch = document.querySelector("#stream-surface-step");
let surfaceFrame = 0;
let surfacePosition = null;
const walkControls = document.querySelector("#stream-walk-directions");
const walkStatus = document.querySelector("#stream-walk-status");
const warpWarm = document.querySelector("#stream-warp-warm");
const warpOptions = document.querySelector("#stream-warp-options");
const splashSwitch = document.querySelector("#stream-walk-splash");
const splashCanvas = document.querySelector("#stream-splash-canvas");
let splashGpu = null;
let splashFrame = null;
let walkProjection = null;
let walkProfile = null;
let walkActor = null;
let walkEpoch = 0;
let walkBusy = false;
let usedWarpWarm = false;

function resetSurface() {
    cancelAnimationFrame(surfaceFrame);
    surfaceFrame = 0;
    surfacePosition = null;
}

function stopWalk() {
    resetSurface();
    surfaceSwitch.checked = false;
    surfaceSwitch.disabled = true;
    stopWalkSplash();
    splashSwitch.checked = false;
    splashSwitch.disabled = true;
    walkEpoch++;
    warpWarm.checked = false;
    warpWarm.disabled = true;
    usedWarpWarm = false;
    if (warmed?.automatic) {
        clearPreload();
    }
    walkBusy = false;
    walkActor = null;
    ascentBranches = [];
    ascentSwitch.checked = false;
    ascentSwitch.disabled = true;
    walkOpen.checked = false;
    walkOpen.disabled = true;
    walkControls.hidden = true;
    walkStatus.textContent = "";
    delete walkStatus.dataset.cell;
    redraw?.();
}

function showWalkActor(actor) {
    walkActor = actor;
    walkControls.hidden = false;
    walkStatus.dataset.cell = actor.cell;
    walkStatus.textContent = actor.status + " · XYZ mm [" + actor.xyzMm.join(", ") + "]";
    redraw?.();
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
    if (!walkProfile || (mode && !walkProfile.opened)) {
        return;
    }
    const ticket = walkEpoch;
    walkBusy = true;
    try {
        const data = await walkRequest(mode ? "/layout/open" : "/layout");
        if (ticket !== walkEpoch) {
            return;
        }
        const digest = mode ? walkProfile.opened : walkProfile.closed;
        if (data.sourceSha256 !== walkProfile.sourceSha256 || data.layoutSha256 !== digest ||
                data.start !== walkProfile.cell || data.xyzMm.some((value, i) => value !== walkProfile.xyzMm[i])) {
            throw new Error("author walk map identity");
        }
        surfaceSwitch.disabled = !walkProfile.surface;
        ascentBranches = walkProfile.dualAscent?.[mode ? "open" : "closed"] ?? [];
        ascentSwitch.disabled = ascentBranches.length === 0;
        splashSwitch.disabled = Object.keys(walkProfile.water).length === 0;
        warpWarm.disabled = !walkProfile.warpWarm;
        splashSwitch.checked = enabled && !splashSwitch.disabled;
        walkOpen.disabled = !walkProfile.opened;
        walkOpen.checked = mode;
        showWalkActor({cell: data.start, xyzMm: data.xyzMm, status: "ready"});
    } catch {
        if (ticket === walkEpoch) {
            stopWalk();
        }
    } finally {
        if (ticket === walkEpoch) {
            walkBusy = false;
        }
    }
}

async function requestStride(direction) {
    if (!walkActor || walkBusy || surfaceFrame) {
        return;
    }
    stopWalkSplash();
    const ticket = walkEpoch;
    const before = walkActor;
    const mode = walkOpen.checked ? "/open" : "";
    walkBusy = true;
    try {
        const step = await walkRequest(`/step${mode}/${walkActor.cell}/${direction}`);
        if (ticket === walkEpoch) {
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
        if (ticket === walkEpoch) {
            stopWalk();
        }
    } finally {
        if (ticket === walkEpoch) {
            walkBusy = false;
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
    for (const branch of ascentBranches) {
        drawAscentBranch(project, branch);
    }
    ctx.restore();
}

function surfacePath(before, step) {
    const { cells, pointsMm } = walkProfile.surface;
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
    surfacePosition = path[0];
    const start = performance.now();
    const animate = (now) => {
        const progress = Math.min(2, Math.max(0, (now - start) / 160));
        if (progress < 2) {
            const leg = Math.floor(progress);
            const fraction = progress - leg;
            surfacePosition = path[leg].map((value, i) => value + fraction * (path[leg + 1][i] - value));
            surfaceFrame = requestAnimationFrame(animate);
        } else {
            resetSurface();
        }
        redraw?.();
    };
    surfaceFrame = requestAnimationFrame(animate);
    return true;
}

function drawWalkActor(project) {
    if (!walkActor) {
        return;
    }
    const [x, y, depth] = project((surfacePosition ?? walkActor.xyzMm).map(value => value / 1000));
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

function startSplashGpu() {
    const gl = splashCanvas.getContext("webgl2", {alpha: true, preserveDrawingBuffer: true});
    if (!gl) {
        return null;
    }
    const program = gl.createProgram();
    const vertex = `#version 300 es
layout(location=0) in vec3 point;
out float opacity;
void main(){gl_Position=vec4(point.xy,0.,1.);gl_PointSize=4.;opacity=point.z;}`;
    const fragment = `#version 300 es
precision mediump float;
in float opacity;
out vec4 color;
void main(){if(length(gl_PointCoord-.5)>.5)discard;color=vec4(.17,.87,1.,opacity);}`;
    gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, vertex));
    gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, fragment));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        return null;
    }
    const buffer = gl.createBuffer();
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    gl.clearColor(0, 0, 0, 0);
    return {gl, buffer};
}

function stopWalkSplash() {
    if (splashFrame !== null) {
        cancelAnimationFrame(splashFrame);
    }
    splashFrame = null;
    splashCanvas.hidden = true;
    if (splashGpu) {
        const {gl} = splashGpu;
        gl.clear(gl.COLOR_BUFFER_BIT);
    }
}

function drawSplash(entry, seconds) {
    const project = walkProjection();
    const points = [];
    for (let i = 0; i < 20; i++) {
        const [world, opacity] = waterParticle(entry, seconds, i);
        const [x, y, depth] = project(world);
        if (view.value !== "perspective" || depth > .01) {
            points.push(2 * x / splashCanvas.width - 1, 1 - 2 * y / splashCanvas.height, opacity);
        }
    }
    const {gl} = splashGpu;
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(points), gl.STREAM_DRAW);
    gl.drawArrays(gl.POINTS, 0, points.length / 3);
}

function triggerWalkSplash(before, step) {
    const water = walkProfile.water[step.cell];
    if (!splashSwitch.checked || !water || walkProfile.water[before.cell] ||
            step.status !== "moved" || step.pathMm.length !== 3 || !walkProjection) {
        return;
    }
    splashGpu ??= startSplashGpu();
    if (!splashGpu || splashGpu.gl.isContextLost()) {
        splashSwitch.checked = false;
        splashSwitch.disabled = true;
        return;
    }
    const entry = {...water, position: step.xyzMm.map(value => value / 1000)};
    const start = performance.now();
    const animate = (now) => {
        const seconds = (now - start) * .001;
        if (seconds > .60 || !walkProjection || document.hidden) {
            stopWalkSplash();
            return;
        }
        drawSplash(entry, seconds);
        splashFrame = requestAnimationFrame(animate);
    };
    splashCanvas.hidden = false;
    splashFrame = requestAnimationFrame(animate);
}

function shader(gl, kind, source) {
    const item = gl.createShader(kind);
    gl.shaderSource(item, source);
    gl.compileShader(item);
    if (!gl.getShaderParameter(item, gl.COMPILE_STATUS)) {
        throw new Error("author mesh shader unavailable");
    }
    return item;
}

function meshSetup() {
    const gl = meshCanvas.getContext("webgl2", {preserveDrawingBuffer: true, stencil: true});
    if (!gl) {
        throw new Error("local WebGL2 unavailable");
    }
    const program = gl.createProgram();
    const vertex = `#version 300 es
layout(location=0) in vec3 p;
layout(location=1) in vec4 local;
layout(location=2) in vec3 uvWeighted;
out vec4 surface;
out vec3 coordinates;
void main() { gl_Position=vec4(p,1.); surface=local; coordinates=uvWeighted; }`;
    const fragment = `#version 300 es
precision highp float;
in vec4 surface;
in vec3 coordinates;
uniform sampler2D skin;
uniform bool textured;
uniform vec3 c;
uniform bool warning;
uniform vec2 scar;
uniform bool climate;
uniform vec3 sky;
uniform vec3 weather;
uniform float illuminance;
uniform bool reflected;
uniform vec3 objectToEye;
uniform float wetness;
uniform vec2 mudSpots[8];
uniform int mudCount;
vec3 dentColor(vec3 color, vec2 point) {
    float depth = 0.;
    float lighting = 0.;
    for (int i=0;i<mudCount;i++) {
        vec2 d = (point-mudSpots[i]) / vec2(.125,.19);
        float radial = length(d);
        float basin = 1.-smoothstep(.4,1.,radial);
        depth = max(depth, basin);
        lighting += .22 * smoothstep(.53,.71,radial) * basin * d.x;
    }
    return color * (1.-.52*depth) + vec3(clamp(lighting,-.07,.07));
}
out vec4 o;
void main() {
    vec3 albedo = textured ? texture(skin,coordinates.xy / coordinates.z).rgb : c;
    if (reflected) {
        vec3 sight = objectToEye - surface.xyz / coordinates.z;
        float facing = clamp(abs(sight.y) / max(length(sight),.001),0.,1.);
        float schlick = .04 + .96 * pow(1.-facing,5.);
        o = vec4(albedo, wetness * schlick);
        return;
    }
    vec3 color = albedo;
    if (warning && surface.w > 0.0) {
        vec2 local = surface.xz / surface.w;
        float ring = abs(length(local)-.58)-.045;
        float aa = clamp(fwidth(ring), .002, .025);
        float alpha = 1.0-smoothstep(-aa,aa,ring);
        color = mix(albedo,vec3(1.,.08,.14),alpha);
    }
    if (surface.y > 0.0) {
        vec2 local = surface.xz / surface.w - scar;
        float edge = abs(local.y - .42 * local.x) + .25 * abs(local.x) - .095;
        float aa = clamp(fwidth(edge), .002, .025);
        color = mix(color,vec3(.24,.027,.014),1.0-smoothstep(-aa,aa,edge));
    }
    if (climate && textured) {
        vec3 diffuse = color * mix(.34,1.10,illuminance) * (1.0-.29*weather.z);
        vec3 sheen = sky * weather.z * (.10 + .18*weather.x);
        color = mix(diffuse + sheen, sky * .62, weather.y * .36);
    }
    if (mudCount > 0 && surface.w > 0.) {
        color = dentColor(color,surface.xz / surface.w);
    }
    o=vec4(color,1.);
}`;
    gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, vertex));
    gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, fragment));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        throw new Error("author mesh WebGL unavailable");
    }
    const buffer = gl.createBuffer();
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 40, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 40, 12);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 3, gl.FLOAT, false, 40, 28);
    gl.enable(gl.DEPTH_TEST);
    gl.clearColor(.063, .094, .141, 1);
    const climate = gl.getUniformLocation(program, "climate");
    const sky = gl.getUniformLocation(program, "sky");
    const weather = gl.getUniformLocation(program, "weather");
    const illuminance = gl.getUniformLocation(program, "illuminance");
    return {gl, buffer, climate, sky, weather, illuminance,
        reflected: gl.getUniformLocation(program, "reflected"),
        objectToEye: gl.getUniformLocation(program, "objectToEye"),
        wetness: gl.getUniformLocation(program, "wetness"),
        mudSpots: gl.getUniformLocation(program, "mudSpots[0]"),
        mudCount: gl.getUniformLocation(program, "mudCount"), color: gl.getUniformLocation(program, "c"),
        warning: gl.getUniformLocation(program, "warning"), scar: gl.getUniformLocation(program, "scar"),
        textured: gl.getUniformLocation(program, "textured")};
}

function clearMaterialTextures() {
    if (meshSurface) {
        for (const {image} of liveTextures.values()) {
            if (image) {
                meshSurface.gl.deleteTexture(image);
            }
        }
    }
    liveTextures.clear();
    residentMaterialBytes = 0;
}

function clearMeshes() {
    ddsStatus.textContent = "";
    textureBudgetStatus.textContent = "";
    textureBudget.disabled = true;
    meshCanvas.hidden = true;
    clearMaterialTextures();
    if (meshSurface) {
        const {gl} = meshSurface;
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    }
}

function meshTriangles(entry, project, markedTriangle, reflectionY = null) {
    const vertices = reflectionY === null ? entry.vertices :
        entry.vertices.map(([x, y, z]) => [x, 2 * reflectionY - y, z]);
    const projected = vertices.map(project);
    const data = [];
    for (let index = 0; index < entry.indices.length; index += 3) {
        const ids = entry.indices.slice(index, index + 3);
        const points = ids.map(i => projected[i]);
        const world = ids.map(i => vertices[i]);
        const normal = cross(delta(world[1], world[0]), delta(world[2], world[0]));
        const ground = normal[1] > .8 * Math.hypot(...normal);
        if (view.value === "perspective" && points.some(point => point[2] <= .01)) {
            continue;
        }
        const marked = ground && index === markedTriangle;
        for (const [i, [x, y, depth]] of points.entries()) {
            const weight = view.value === "perspective" ? 1 / depth : 1;
            const local = delta(world[i], entry.position);
            const uv = entry.texture?.uv[ids[i]] ?? [0, 0];
            const vertical = reflectionY === null ? Number(marked) : local[1];
            data.push(2 * x / canvas.width - 1, 1 - 2 * y / canvas.height, Math.tanh(depth * .03),
                local[0] * weight, vertical * weight, local[2] * weight, ground ? weight : 0,
                uv[0] * weight, uv[1] * weight, weight);
        }
    }
    return new Float32Array(data);
}

function drawMeshes(meshes, project, marksMeshIndex, atmosphere, eye) {
    if (!meshSwitch.checked || !meshes.length) {
        clearMeshes();
        return;
    }
    meshSurface ??= meshSetup();
    const {gl, buffer, color, warning, scar, textured} = meshSurface;
    bindClimate(meshSurface, atmosphere);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    for (const [index, entry] of meshes.entries()) {
        bindMud(meshSurface, entry);
        const mark = groundScar?.entry === entry ? groundScar : null;
        const points = meshTriangles(entry, project, mark?.offset);
        if (mark) {
            gl.uniform2f(scar, mark.xyz[0] - entry.position[0], mark.xyz[2] - entry.position[2]);
        }
        gl.bufferData(gl.ARRAY_BUFFER, points, gl.STREAM_DRAW);
        gl.uniform3fv(color, meshColors[index % meshColors.length]);
        gl.uniform1i(warning, Number(warningSwitch.checked && item.value !== "" &&
            marksMeshIndex === entry.index));
        const image = materialTexture(gl, entry.texture);
        gl.bindTexture(gl.TEXTURE_2D, image);
        gl.uniform1i(textured, Number(image !== null));
        gl.drawArrays(gl.TRIANGLES, 0, points.length / 10);
    }
    if (reflectionSwitch.checked && atmosphere?.wetness > 0 && eye) {
        reflectWetGround(meshSurface, meshes, project, atmosphere.wetness, eye);
    }
    updateTextureStatus(meshes);
    meshCanvas.hidden = false;
}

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
    const candidates = mudMeshes.filter(mesh => mudAt(mesh, point));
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
        redrawMeshes?.();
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

function dxt1Status(entries) {
    const rows = entries.map(entry => liveTextures.get(entry.texture));
    if (rows.some(row => row.reason === "device")) {
        return "作者 DXT1：设备扩展或上传不可用，缺失贴图以纯色显示";
    }
    const levels = rows.map(row => row.levels ?? 0).join(" / ");
    if (rows.some(row => row.reason === "budget")) {
        return "作者 DXT1：预算限制（各贴图保留级数 " + levels + "）";
    }
    return "作者 DXT1：原压缩块已上传（各贴图保留级数 " + levels + "）";
}

function updateTextureStatus(meshes) {
    const dds = meshes.filter(entry => entry.texture?.dxt1);
    ddsStatus.textContent = dds.length ? dxt1Status(dds) : "";
    textureBudgetStatus.textContent = "";
    if (textureBudget.value !== "") {
        const skipped = [...liveTextures.values()].filter(row => row.reason === "budget").length;
        textureBudgetStatus.textContent = "作者贴图负载 " + residentMaterialBytes + " / " +
            textureBudget.value + " B · 预算不足以纯色显示 " + skipped + " 件";
    }
}

function bindClimate(target, atmosphere) {
    const {gl, climate, sky, weather, illuminance} = target;
    gl.uniform1i(climate, Number(atmosphere !== null));
    if (atmosphere !== null) {
        gl.uniform3fv(sky, atmosphere.tint);
        gl.uniform3f(weather, atmosphere.rain, atmosphere.mist, atmosphere.wetness);
        gl.uniform1f(illuminance, Math.min(1, atmosphere.lux / 28000));
    }
}

let climateFrame = 0;
let climateStep = null;
let climateElapsed = 0;
let climateMinute = -1;
let climateLux = 0;

function pauseClimate() {
    cancelAnimationFrame(climateFrame);
    climateFrame = 0;
    climateStep = null;
}

function stopClimate() {
    pauseClimate();
    climateElapsed = 0;
    climateMinute = -1;
    climateStatus.textContent = "";
}

function atmosphere() {
    if (!climateSwitch.checked) {
        return null;
    }
    const cloud = authoredWeather(climateElapsed);
    const minute = Math.floor(290 + 30 * climateElapsed) % 1440;
    const sampleMinute = minute - minute % 15;
    if (climateMinute !== sampleMinute) {
        climateMinute = sampleMinute;
        climateLux = photometry(sampleMinute).diffuseLux;
    }
    climateStatus.textContent = "降雨 " + percent(cloud.rain) + " · 雾 " + percent(cloud.mist)
        + " · 湿润 " + percent(cloud.wetness) + " · 模型照度 " + Math.round(climateLux) + " lx";
    return {...cloud, tint: daylight(minute).fog, lux: climateLux};
}

function resumeClimate() {
    if (!climateFrame && climateSwitch.checked && !document.hidden) {
        climateFrame = requestAnimationFrame(animateClimate);
    }
}

function animateClimate(now) {
    climateFrame = 0;
    const delta = (now - (climateStep ?? now)) * .001;
    if (climateStep === null || delta >= 1 / 15) {
        climateElapsed += Math.min(.2, delta);
        climateStep = now;
        redrawMeshes?.();
    }
    resumeClimate();
}

function chosenTexture(texture, free) {
    const {width, height, dxt1} = texture;
    if (!dxt1) {
        const bytes = width * height * 4;
        return bytes <= free ? {first: 0, bytes, levels: 1} : null;
    }
    const sizes = dxt1.map((_, level) => mipShape(width, height, level));
    const blocks = sizes.map(([w, h]) => dxt1Bytes(w, h));
    let bytes = blocks.reduce((sum, next) => sum + next, 0);
    for (const [first, [w, h]] of sizes.entries()) {
        // Lower dimensions still work beneath an aligned level 0; a tail must start at an aligned size.
        if (w % 4 === 0 && h % 4 === 0 && bytes <= free) {
            return {first, bytes, levels: blocks.length - first};
        }
        bytes -= blocks[first];
    }
    return null;
}

function allocateMaterial(gl, texture) {
    const limit = textureBudget.value === "" ? Infinity : Number(textureBudget.value);
    const selected = chosenTexture(texture, limit - residentMaterialBytes);
    if (!selected) {
        return {image: null, reason: "budget"};
    }
    const image = uploadAuthorTexture(gl, texture, selected.first);
    if (!image) {
        return {image: null, reason: "device"};
    }
    residentMaterialBytes += selected.bytes;
    return {image, levels: selected.levels};
}

// Draw order owns the allocation order. Redrawing or reflecting the same mesh never reloads a texture.
function materialTexture(gl, texture) {
    if (!texture) {
        return null;
    }
    if (!liveTextures.has(texture)) {
        liveTextures.set(texture, allocateMaterial(gl, texture));
    }
    return liveTextures.get(texture).image;
}

function uploadAuthorTexture(gl, texture, first) {
    const image = gl.createTexture();
    if (!image) {
        return null;
    }
    gl.bindTexture(gl.TEXTURE_2D, image);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    if (texture.dxt1) {
        if (!uploadDxt1(gl, texture, first)) {
            gl.deleteTexture(image);
            return null;
        }
    } else {
        const rgba = textureBytes(texture.rgba);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, texture.width, texture.height,
            0, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
        if (gl.getError() !== gl.NO_ERROR) {
            gl.deleteTexture(image);
            return null;
        }
    }
    return image;
}

function textureBytes(base64) {
    return Uint8Array.from(atob(base64), byte => byte.charCodeAt(0));
}

function uploadDxt1(gl, texture, first) {
    const format = gl.getExtension("WEBGL_compressed_texture_s3tc");
    if (!format) {
        return false;
    }
    const levels = texture.dxt1.slice(first);
    for (const [level, blocks] of levels.entries()) {
        const [width, height] = mipShape(texture.width, texture.height, first + level);
        gl.compressedTexImage2D(gl.TEXTURE_2D, level, format.COMPRESSED_RGB_S3TC_DXT1_EXT,
            width, height, 0, textureBytes(blocks));
        if (gl.getError() !== gl.NO_ERROR) {
            return false;
        }
    }
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, levels.length - 1);
    if (levels.length > 1) {
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST_MIPMAP_NEAREST);
    }
    return gl.getError() === gl.NO_ERROR;
}

function mipShape(width, height, level) {
    return [Math.max(1, width >> level), Math.max(1, height >> level)];
}

function dxt1Bytes(width, height) {
    return Math.ceil(width / 4) * Math.ceil(height / 4) * 8;
}

function checkedMip(blocks, width, height) {
    const size = dxt1Bytes(width, height);
    return [width, height].every(axis => axis <= 2 || axis % 4 === 0) &&
        typeof blocks === "string" && blocks.length <= Math.ceil(size / 3) * 4 &&
        atob(blocks).length === size;
}

function checkedTextureBytes(width, height, rgba, dxt1) {
    if (Array.isArray(dxt1)) {
        const count = Math.floor(Math.log2(Math.max(width, height))) + 1;
        return rgba === undefined && width % 4 === 0 && height % 4 === 0 &&
            dxt1.length >= 1 && dxt1.length <= count &&
            dxt1.every((blocks, level) => checkedMip(blocks, ...mipShape(width, height, level)));
    }
    return dxt1 === undefined && typeof rgba === "string" && rgba.length <= 21848 &&
        atob(rgba).length === width * height * 4;
}

function checkedTexture(entry) {
    if (!entry.texture) {
        return true;
    }
    const {sha256, width, height, uv, rgba, dxt1} = entry.texture;
    return /^[0-9a-f]{64}$/.test(sha256) && [width, height].every(n => Number.isInteger(n) && n >= 1 && n <= 64) &&
        uv.length === entry.vertices.length &&
        uv.every(pair => pair.length === 2 && pair.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) &&
        checkedTextureBytes(width, height, rgba, dxt1);
}

function checkedMesh(entry, source) {
    const exact = source.find(row => row.index === entry.index);
    return exact && exact.position.every((v, i) => v === entry.position[i]) &&
        /^[0-9a-f]{64}$/.test(entry.sha256) && entry.vertices.length <= 1024 &&
        entry.vertices.every(v => v.length === 3 && v.every(Number.isFinite)) &&
        entry.indices.length <= 6144 && entry.indices.length % 3 === 0 &&
        entry.indices.every(i => Number.isInteger(i) && i >= 0 && i < entry.vertices.length) &&
        checkedTexture(entry);
}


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

function perspectiveEye({center, span}) {
    const offset = [1.2, .95, 1.5];
    return center.map((value, axis) => value + span * offset[axis]);
}

function projection(area) {
    const { center, span } = area;
    const ox = canvas.width / 2;
    const oy = canvas.height / 2;
    if (view.value === "plan") {
        const scale = Math.min(canvas.width, canvas.height) * .75 / span;
        return (point) => [ox + (point[0] - center[0]) * scale, oy + (point[2] - center[2]) * scale, point[1]];
    }
    const eye = perspectiveEye(area);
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

let redraw = null;
let redrawMeshes = null;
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
    if (!meshSwitch.checked || meshCanvas.hidden || !probeCurrent) {
        return;
    }
    const rect = meshCanvas.getBoundingClientRect();
    const x = event.offsetX * meshCanvas.width / meshCanvas.clientWidth;
    const y = event.offsetY * meshCanvas.height / meshCanvas.clientHeight;
    if (rect.width > 0 && rect.height > 0) {
        const contact = probeCurrent(x, y);
        groundProbe.textContent = describeGround(contact);
        if (scarSwitch.checked) {
            groundScar = contact;
            redrawMeshes?.();
        }
    }
}

function resetScar() {
    groundScar = null;
    scarSwitch.checked = false;
    scarSwitch.disabled = true;
}

function clearView() {
    warpOptions.hidden = true;
    mudMeshes = [];
    mudSwitch.checked = false;
    mudSwitch.disabled = true;
    updateMud(true);
    preloadButton.disabled = true;
    redraw = null;
    stopWalk();
    walkProfile = null;
    walkProjection = null;
    walkPanel.hidden = true;
    reflectionSwitch.checked = false;
    reflectionSwitch.disabled = true;
    resetScar();
    probeCurrent = null;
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
    redraw = null;
    redrawMeshes = null;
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

function bindWalkPreview(doc, area) {
    walkProfile = doc.authorWalk ?? null;
    walkPanel.hidden = !walkProfile;
    surfaceOptions.hidden = !walkProfile?.surface;
    warpOptions.hidden = !walkProfile?.warpWarm;
    walkProjection = walkProfile ? (() => projection(area)) : null;
}

function layoutIdentity(doc, [key, expected]) {
    return doc?.schema === "zenith-streamed-map-layout-v1" && doc.installed === false &&
        doc.map === key && doc.sourceSha256 === expected;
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
    mudMeshes = meshes.filter(mesh => mesh.texture && Number.isFinite(mesh.mudY));
    probeCurrent = (x, y) => probeVisibleGround(meshes, projection(area), x, y);
    redraw = (seconds = 0) => draw(marks, regions, area, fxSwitch.checked ? effects : [], seconds);
    redrawMeshes = () => {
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
            meshSurface ??= meshSetup();
        }
        const dxt1 = meshSurface?.gl.getExtension("WEBGL_compressed_texture_s3tc");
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
            !meshSurface?.gl.getContextAttributes()?.stencil || !mirrorEntries(meshes, floor).length;
        if (reflectionSwitch.disabled) {
            reflectionSwitch.checked = false;
        }
        drawMeshes(meshes, projection(area), index, atmosphere(), eye);
    };
    redraw();
    status.textContent = `${doc.map} · 模型 ${doc.objects.length}` +
        ` · 环境 ${doc.environment.length} · 覆盖 ${regions.length}`;
    status.dataset.sourceSha256 = doc.sourceSha256;
    preloadButton.disabled = catalogue.length !== 2;
}

async function readJson(path) {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) {
        throw new Error("no pinned layout");
    }
    return response.json();
}

function clearPreload(note = "") {
    const last = warmed;
    warmed = null;
    if (last) {
        last.controller.abort();
        clearTimeout(last.timer);
    }
    preloadClear.disabled = true;
    preloadButton.disabled = catalogue.length !== 2 || !status.dataset.sourceSha256;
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
    const plan = walkProfile?.warpWarm;
    if (!plan || !warpWarm.checked || usedWarpWarm || warmed || step.status !== "moved" ||
            before.cell === step.cell || step.cell !== plan.cell || step.pathMm.length !== 3) {
        return;
    }
    const expected = catalogue[plan.slot];
    if (plan.slot !== 1 - Number(mapSelect.value) || !expected || expected[0] !== plan.key ||
            expected[1] !== plan.sha256) {
        return;
    }
    usedWarpWarm = true;
    preloadOther(true);
}

async function preloadOther(automatic = false) {
    if (warmed || catalogue.length !== 2 || !status.dataset.sourceSha256) {
        return;
    }
    const slot = 1 - Number(mapSelect.value);
    const entry = {slot, identity: catalogue[slot], generation, automatic, controller: new AbortController(),
        expires: performance.now() + PRELOAD_MS, timer: null, layout: null};
    warmed = entry;
    entry.timer = setTimeout(() => {
        if (warmed === entry) {
            clearPreload("预读快照已到期");
        }
    }, PRELOAD_MS);
    preloadButton.disabled = true;
    preloadClear.disabled = false;
    preloadStatus.textContent = "正在预读另一地图（未激活）";
    try {
        const layout = await fetchWarmLayout(entry);
        if (warmed !== entry || entry.generation !== generation) {
            return;
        }
        if (!layoutIdentity(layout, entry.identity)) {
            throw new Error("preview snapshot identity mismatch");
        }
        entry.layout = layout;
        preloadStatus.textContent = "另一地图已校验；选择它可使用一次";
    } catch {
        if (warmed === entry) {
            clearPreload("预读未通过；选择地图时正常校验");
        }
    }
}

function takePreload(slot, selected) {
    let layout = null;
    if (warmed && warmed.slot === slot && warmed.generation === generation &&
            performance.now() < warmed.expires && layoutIdentity(warmed.layout, selected)) {
        layout = warmed.layout;
    }
    clearPreload();
    return layout;
}

async function selectMap() {
    const slot = Number(mapSelect.value);
    const selected = catalogue[slot];
    const snapshot = takePreload(slot, selected);
    const current = ++generation;
    clearView();
    status.textContent = "正在从本机缓存读取";
    try {
        const doc = snapshot ?? await readJson(`/zenith/stream-map/layout/${slot}`);
        if (current === generation) {
            show(doc, selected);
            if (snapshot) {
                preloadStatus.textContent = "已使用一次预读快照";
            }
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

document.querySelector("#stream-walk-start").addEventListener("click", () => startWalk(false));
document.querySelector("#stream-walk-stop").addEventListener("click", stopWalk);
surfaceSwitch.addEventListener("change", () => {
    resetSurface();
    redraw?.();
});
meshSwitch.addEventListener("change", () => {
    if (!meshSwitch.checked && surfaceSwitch.checked) {
        surfaceSwitch.checked = false;
        resetSurface();
        redraw?.();
    }
});
ascentSwitch.addEventListener("change", () => redraw?.());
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
    if (!warpWarm.checked && warmed?.automatic) {
        clearPreload();
    }
});
preloadClear.addEventListener("click", () => clearPreload("预读已清除"));
window.addEventListener("pagehide", () => clearPreload());
mapSelect.addEventListener("change", selectMap);
fxSwitch.addEventListener("change", toggleEffects);
item.addEventListener("change", () => redraw?.());
mudSwitch.addEventListener("change", () => {
    updateMud(!mudSwitch.checked);
    redrawMeshes?.();
});
meshSwitch.addEventListener("change", () => {
    groundProbe.textContent = "";
    mudSwitch.disabled = !meshSwitch.checked || !mudMeshes.length || !walkProfile;
    if (mudSwitch.disabled) {
        mudSwitch.checked = false;
        updateMud(true);
    }
    redrawMeshes?.();
});
meshCanvas.addEventListener("click", readGroundAtClick);
scarSwitch.addEventListener("change", () => {
    if (!scarSwitch.checked) {
        groundScar = null;
        redrawMeshes?.();
    }
});
warningSwitch.addEventListener("change", () => redrawMeshes?.());
item.addEventListener("change", () => redrawMeshes?.());
view.addEventListener("change", () => {
    groundProbe.textContent = "";
    redraw?.();
    redrawMeshes?.();
});
textureBudget.addEventListener("change", () => {
    clearMaterialTextures();
    redrawMeshes?.();
});
reflectionSwitch.addEventListener("change", () => redrawMeshes?.());
climateSwitch.addEventListener("change", () => {
    stopClimate();
    redrawMeshes?.();
    resumeClimate();
});
document.addEventListener("visibilitychange", () => {
    pauseClimate();
    resumeClimate();
});
window.addEventListener("pagehide", pauseClimate);
window.addEventListener("pageshow", resumeClimate);
start();
