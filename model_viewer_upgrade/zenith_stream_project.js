// 【模块职责】从地图坐标构造投影、区域、标记与视角。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。
import {canvas, ctx, item, view} from '/zenith-stream-session.js';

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

export {bounds, cross, delta, marker, perspectiveEye, pointsOf, projection, region, regionsOf};
