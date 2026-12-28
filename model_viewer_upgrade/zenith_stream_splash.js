// 【模块职责】显示并释放表面步进溅水的本地 GPU 资源。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {waterParticle} from '/zenith-stream-effects.js';
import {shader} from '/zenith-stream-mesh.js';
import {splashCanvas, splashSwitch, streamSession, view} from '/zenith-stream-session.js';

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
    if (streamSession.splashFrame !== null) {
        cancelAnimationFrame(streamSession.splashFrame);
    }
    streamSession.splashFrame = null;
    splashCanvas.hidden = true;
    if (streamSession.splashGpu) {
        const {gl} = streamSession.splashGpu;
        gl.clear(gl.COLOR_BUFFER_BIT);
    }
}

const SPLASH_POINTS = new Float32Array(60);

function drawSplash(entry, seconds) {
    const project = streamSession.walkProjection();
    let count = 0;
    for (let i = 0; i < 20; i++) {
        const [world, opacity] = waterParticle(entry, seconds, i);
        const [x, y, depth] = project(world);
        if (view.value !== "perspective" || depth > .01) {
            SPLASH_POINTS[count++] = 2 * x / splashCanvas.width - 1;
            SPLASH_POINTS[count++] = 1 - 2 * y / splashCanvas.height;
            SPLASH_POINTS[count++] = opacity;
        }
    }
    const {gl} = streamSession.splashGpu;
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bufferData(gl.ARRAY_BUFFER, SPLASH_POINTS.subarray(0, count), gl.STREAM_DRAW);
    gl.drawArrays(gl.POINTS, 0, count / 3);
}

function triggerWalkSplash(before, step) {
    const water = streamSession.walkProfile.water[step.cell];
    if (!splashSwitch.checked || !water || streamSession.walkProfile.water[before.cell] ||
            step.status !== "moved" || step.pathMm.length !== 3 || !streamSession.walkProjection) {
        return;
    }
    streamSession.splashGpu ??= startSplashGpu();
    if (!streamSession.splashGpu || streamSession.splashGpu.gl.isContextLost()) {
        splashSwitch.checked = false;
        splashSwitch.disabled = true;
        return;
    }
    const entry = {...water, position: step.xyzMm.map(value => value / 1000)};
    const start = performance.now();
    const animate = (now) => {
        const seconds = (now - start) * .001;
        if (seconds > .60 || !streamSession.walkProjection || document.hidden) {
            stopWalkSplash();
            return;
        }
        drawSplash(entry, seconds);
        streamSession.splashFrame = requestAnimationFrame(animate);
    };
    splashCanvas.hidden = false;
    streamSession.splashFrame = requestAnimationFrame(animate);
}

export {stopWalkSplash, triggerWalkSplash};
