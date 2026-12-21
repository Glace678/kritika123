// 【模块职责】根据已验摆件建立 WebGL 网格及绘制批次。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {bindClimate} from '/zenith-stream-climate.js';
import {bindMud, reflectWetGround} from '/zenith-stream-ground.js';
import {
  clearMaterialTextures, materialTexture, updateTextureStatus
} from '/zenith-stream-material.js';
import {cross, delta} from '/zenith-stream-project.js';
import {
  canvas, ddsStatus, item, meshCanvas, meshColors, meshSwitch, reflectionSwitch, streamSession,
  textureBudget, textureBudgetStatus, view, warningSwitch
} from '/zenith-stream-session.js';

function shader(gl, kind, source) {
    const item = gl.createShader(kind);
    gl.shaderSource(item, source);
    gl.compileShader(item);
    if (!gl.getShaderParameter(item, gl.COMPILE_STATUS)) {
        throw new Error("author mesh shader unavailable");
    }
    return item;
}

const STREAM_VERTEX_SHADER = `#version 300 es
layout(location=0) in vec3 p;
layout(location=1) in vec4 local;
layout(location=2) in vec3 uvWeighted;
out vec4 surface;
out vec3 coordinates;
void main() { gl_Position=vec4(p,1.); surface=local; coordinates=uvWeighted; }`;
const STREAM_FRAGMENT_SHADER = `#version 300 es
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

function meshSetup() {
    const gl = meshCanvas.getContext("webgl2", {preserveDrawingBuffer: true, stencil: true});
    if (!gl) {
        throw new Error("local WebGL2 unavailable");
    }
    const program = gl.createProgram();
    gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, STREAM_VERTEX_SHADER));
    gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, STREAM_FRAGMENT_SHADER));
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

function clearMeshes() {
    ddsStatus.textContent = "";
    textureBudgetStatus.textContent = "";
    textureBudget.disabled = true;
    meshCanvas.hidden = true;
    clearMaterialTextures();
    if (streamSession.meshSurface) {
        const {gl} = streamSession.meshSurface;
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
    streamSession.meshSurface ??= meshSetup();
    const {gl, buffer, color, warning, scar, textured} = streamSession.meshSurface;
    bindClimate(streamSession.meshSurface, atmosphere);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    for (const [index, entry] of meshes.entries()) {
        bindMud(streamSession.meshSurface, entry);
        const mark = streamSession.groundScar?.entry === entry ? streamSession.groundScar : null;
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
        reflectWetGround(streamSession.meshSurface, meshes, project, atmosphere.wetness, eye);
    }
    updateTextureStatus(meshes);
    meshCanvas.hidden = false;
}

export {clearMeshes, drawMeshes, meshSetup, meshTriangles, shader};
