// 【模块职责】作者工坊封闭训练场的二维 64 圆盘 ORCA 与同帧绘制。
// 【上游入口与下游输出】既有 /zenith 主工坊的开始按钮；输出作者场位置、最小间距和抵达数。
// 【线程模型与不变量】每步只读同一旧快照，全部求解完成后同时提交；墙是硬约束。
// 【安全修改指南】仅虚拟、本机、无原版或服务端接线；不可行停步，不把冲突隐藏成成功。
// 算法来源：van den Berg 等，Reciprocal n-body Collision Avoidance，https://gamma-web.iacs.umd.edu/ORCA/
const SIZE = 9;
const COUNT = 64;
const RADIUS = .15;
const SPACE = 2 * RADIUS + .035;
const STEP = 1 / 30;
const HORIZON = 1.15;
const SPEED = 1.8;
const EPSILON = 1e-8;
const EDGE = SIZE - RADIUS - .02;
const BAFFLE = [.72, 2.40];
const INFLATED = BAFFLE.map(axis => axis + RADIUS + .02);

const sum = (a, b) => [a[0] + b[0], a[1] + b[1]];
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
const scale = (v, k) => [v[0] * k, v[1] * k];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1];
const cross = (a, b) => a[0] * b[1] - a[1] * b[0];
const length = v => Math.hypot(...v);
const norm = v => scale(v, 1 / length(v));
const turn = v => [-v[1], v[0]];
const clamp = (x, low, high) => Math.max(low, Math.min(high, x));

function speedBound(v) {
    if (length(v) > SPEED) {
        return scale(norm(v), SPEED);
    }
    return v;
}

function legNormal(position, w) {
    const squared = dot(position, position);
    const leg = Math.sqrt(Math.max(0, squared - SPACE * SPACE));
    const side = cross(position, w) > 0 ? 1 : -1;
    const d = scale(sum(scale(position, side * leg), scale(turn(position), SPACE)), 1 / squared);
    return turn(d);
}

function pairPlane(a, b) {
    const position = sub(b.p, a.p);
    const distance2 = dot(position, position);
    const relative = sub(a.v, b.v);
    const overlapping = distance2 < SPACE * SPACE;
    const inverse = 1 / (overlapping ? STEP : HORIZON);
    const w = sub(relative, scale(position, inverse));
    const projection = dot(w, position);
    const cap = projection < 0 && projection * projection > SPACE * SPACE * dot(w, w);
    let normal;
    let correction;
    if (overlapping || cap) {
        normal = length(w) > EPSILON ? norm(w) : norm(scale(position, -1));
        correction = SPACE * inverse - length(w);
    } else {
        normal = legNormal(position, w);
        correction = -dot(relative, normal);
    }
    // The two agents each take half of the relative correction.
    return {normal, bound: dot(normal, a.v) + correction / 2};
}

function wallPlanes(p) {
    return [
        {normal: [1, 0], bound: (-EDGE - p[0]) / STEP},
        {normal: [-1, 0], bound: (p[0] - EDGE) / STEP},
        {normal: [0, 1], bound: (-EDGE - p[1]) / STEP},
        {normal: [0, -1], bound: (p[1] - EDGE) / STEP}
    ];
}

function bafflePlane(point) {
    const gaps = point.map((value, axis) => Math.abs(value) - INFLATED[axis]);
    const axis = gaps[0] >= gaps[1] ? 0 : 1;
    const normal = [0, 0];
    normal[axis] = Math.sign(point[axis]);
    return {normal, bound: -gaps[axis] / STEP};
}

// Independent slab clipping rejects even a path that enters and leaves the obstacle within one step.
function hitsBaffle(before, after) {
    let enter = 0;
    let leave = 1;
    for (const [axis, start] of before.entries()) {
        const half = BAFFLE[axis] + RADIUS;
        const delta = after[axis] - start;
        if (Math.abs(delta) <= EPSILON) {
            if (Math.abs(start) > half) {
                return false;
            }
            continue;
        }
        const left = (-half - start) / delta;
        const right = (half - start) / delta;
        enter = Math.max(enter, Math.min(left, right));
        leave = Math.min(leave, Math.max(left, right));
    }
    return enter <= leave;
}

function feasibleOnLine(planes, index, preferred) {
    const {normal, bound} = planes[index];
    if (Math.abs(bound) > SPEED) {
        return null;
    }
    const base = scale(normal, bound);
    const direction = turn(normal);
    const radius = Math.sqrt(Math.max(0, SPEED * SPEED - bound * bound));
    let low = -radius;
    let high = radius;
    for (let i = 0; i < index; i++) {
        const previous = planes[i];
        const slope = dot(previous.normal, direction);
        const gap = previous.bound - dot(previous.normal, base);
        if (slope > EPSILON) {
            low = Math.max(low, gap / slope);
        } else if (slope < -EPSILON) {
            high = Math.min(high, gap / slope);
        } else if (gap > EPSILON) {
            return null;
        }
    }
    if (low > high + EPSILON) {
        return null;
    }
    return sum(base, scale(direction, clamp(dot(sub(preferred, base), direction), low, high)));
}

function solve(planes, preferred) {
    let velocity = speedBound(preferred);
    for (const [index, plane] of planes.entries()) {
        if (dot(plane.normal, velocity) < plane.bound - EPSILON) {
            velocity = feasibleOnLine(planes, index, preferred);
            if (!velocity) {
                return null;
            }
        }
    }
    return velocity;
}

function preferred(agent) {
    const target = agent.route[agent.waypoint] ?? agent.goal;
    const to = sub(target, agent.p);
    if (length(to) < .05) {
        return [0, 0];
    }
    // Goal damping avoids fixed-step oscillation at slots without changing the ORCA half planes.
    return speedBound(scale(to, 2.4));
}

function velocityFor(agents, index, baffle) {
    const agent = agents[index];
    const planes = wallPlanes(agent.p);
    if (baffle) {
        planes.push(bafflePlane(agent.p));
    }
    const reach = SPACE + 2 * SPEED * HORIZON;
    for (let other = 0; other < agents.length; other++) {
        if (other === index) {
            continue;
        }
        const neighbor = agents[other];
        const distance = Math.hypot(agent.p[0] - neighbor.p[0], agent.p[1] - neighbor.p[1]);
        if (distance <= reach) {
            planes.push(pairPlane(agent, neighbor));
        }
    }
    const best = preferred(agent);
    const velocity = solve(planes, best);
    return {velocity, adjusted: velocity && length(sub(velocity, best)) > 1e-6};
}

function initialAgents(baffle) {
    return Array.from({length: COUNT}, (_, index) => {
        const group = index < COUNT / 2 ? -1 : 1;
        const placement = index % (COUNT / 2);
        const row = placement % 8;
        const column = Math.floor(placement / 8);
        const x = group * (2.5 + column * 1.05);
        const y = (row - 3.5) * 1.15 + group * .13;
        const sign = Math.sign(row - 3.5);
        const lane = sign * (3.05 + Math.abs(row - 3.5) * 1.15) + group * .13;
        const route = baffle ? [[x, lane], [-x, lane]] : [];
        return {group, p: [x, y], v: [0, 0], goal: [-x, y], route, waypoint: 0, crossed: false};
    });
}

function pairMinimum(agents, next) {
    let minimum = Infinity;
    for (let i = 0; i < agents.length; i++) {
        for (let j = i + 1; j < agents.length; j++) {
            const beforeX = agents[i].p[0] - agents[j].p[0];
            const beforeY = agents[i].p[1] - agents[j].p[1];
            const deltaX = next[i].p[0] - next[j].p[0] - beforeX;
            const deltaY = next[i].p[1] - next[j].p[1] - beforeY;
            const squared = deltaX * deltaX + deltaY * deltaY;
            let fraction = 0;
            if (squared > EPSILON) {
                fraction = clamp(-(beforeX * deltaX + beforeY * deltaY) / squared, 0, 1);
            }
            const closest = Math.hypot(beforeX + deltaX * fraction, beforeY + deltaY * fraction);
            minimum = Math.min(minimum, closest);
        }
    }
    return minimum;
}

function nextAgent(agent, velocity) {
    const p = sum(agent.p, scale(velocity, STEP));
    const target = agent.route[agent.waypoint];
    const reached = target && length(sub(p, target)) <= .11;
    const waypoint = agent.waypoint + Number(Boolean(reached));
    return {...agent, p, v: velocity, waypoint};
}

function crossingAt(before, after) {
    if (before.crossed || before.group * after.p[0] > 0) {
        return null;
    }
    const fraction = before.p[0] / (before.p[0] - after.p[0]);
    return before.p[1] + fraction * (after.p[1] - before.p[1]);
}

class CrowdRoom {
    constructor(baffle) {
        this.baffle = baffle;
        this.agents = initialAgents(baffle);
        this.upper = 0;
        this.lower = 0;
        this.baffleGap = Infinity;
        this.ticks = 0;
        this.adjusted = 0;
        this.arrived = 0;
        this.minimum = Infinity;
        this.edgeGap = Infinity;
        this.failed = false;
    }

    advance() {
        const moves = this.agents.map((_, index) => velocityFor(this.agents, index, this.baffle));
        if (moves.some(move => !move.velocity)) {
            this.failed = true;
            return;
        }
        const next = this.agents.map((agent, index) => nextAgent(agent, moves[index].velocity));
        if (this.baffle && !this.checkBaffle(next)) {
            this.failed = true;
            return;
        }
        this.minimum = Math.min(this.minimum, pairMinimum(this.agents, next));
        for (const agent of next) {
            this.edgeGap = Math.min(this.edgeGap, SIZE - RADIUS - Math.max(...agent.p.map(Math.abs)));
        }
        if (this.minimum < 2 * RADIUS - EPSILON || this.edgeGap < -EPSILON) {
            this.failed = true;
            return;
        }
        this.agents = next;
        this.arrived = next.filter(agent => length(sub(agent.p, agent.goal)) <= .07).length;
        this.adjusted += moves.filter(move => move.adjusted).length;
        this.ticks++;
    }

    checkBaffle(next) {
        if (next.some((agent, i) => hitsBaffle(this.agents[i].p, agent.p))) {
            return false;
        }
        for (const [index, agent] of next.entries()) {
            const old = this.agents[index];
            const crossing = crossingAt(old, agent);
            if (crossing === null) {
                continue;
            }
            this.baffleGap = Math.min(this.baffleGap, Math.abs(crossing) - BAFFLE[1] - RADIUS);
            if (crossing > 0) {
                this.upper++;
            } else {
                this.lower++;
            }
            agent.crossed = true;
        }
        return true;
    }
}

function draw(ctx, room) {
    const resolution = Math.min(ctx.canvas.width, ctx.canvas.height) / (2 * SIZE);
    ctx.fillStyle = "#142235";
    ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
    if (room.baffle) {
        ctx.fillStyle = "#57718c";
        ctx.fillRect((SIZE - BAFFLE[0]) * resolution, (SIZE - BAFFLE[1]) * resolution,
            2 * BAFFLE[0] * resolution, 2 * BAFFLE[1] * resolution);
    }
    for (const {group, p, goal} of room.agents) {
        const c = group < 0 ? "#8de4ff" : "#ffc777";
        ctx.strokeStyle = c;
        ctx.strokeRect((SIZE + goal[0]) * resolution - 1, (SIZE - goal[1]) * resolution - 1, 2, 2);
        ctx.fillStyle = c;
        ctx.beginPath();
        ctx.arc((SIZE + p[0]) * resolution, (SIZE - p[1]) * resolution, RADIUS * resolution, 0, 2 * Math.PI);
        ctx.fill();
    }
}

function install() {
    const control = document.querySelector("#zenith-orca-start");
    const status = document.querySelector("#zenith-orca-status");
    const layout = document.querySelector("#zenith-orca-layout");
    const canvas = document.querySelector("#zenith-orca-canvas");
    const panel = control.closest("details");
    let ctx;
    let request = null;
    let room;

    function playing() {
        return room && panel.open && !document.hidden
            && !room.failed && room.arrived !== COUNT && room.ticks < 600;
    }

    function sync() {
        if (!playing()) {
            if (request !== null) {
                cancelAnimationFrame(request);
                request = null;
            }
            return;
        }
        if (request === null) {
            request = requestAnimationFrame(tick);
        }
    }

    function tick() {
        request = null;
        if (!playing()) {
            return;
        }
        room.advance();
        draw(ctx, room);
        const lead = room.failed ? "不可行或检测到冲突；已停止" : "作者二维训练区";
        status.value = lead + " · " + room.ticks + " 步 · 抵达 " + room.arrived + "/64 · ORCA 调整 " +
            room.adjusted + " · 最小圆心距 " + room.minimum.toFixed(4) + " · 最小离墙 " + room.edgeGap.toFixed(4);
        if (room.baffle) {
            status.value += " · 上行 " + room.upper + "／下行 " + room.lower +
                " · 中轴净空 " + room.baffleGap.toFixed(4);
        }
        sync();
    }
    control.addEventListener("click", () => {
        room = new CrowdRoom(layout.value === "baffle");
        ctx = canvas.getContext("2d");
        canvas.hidden = false;
        draw(ctx, room);
        sync();
    });
    panel.addEventListener("toggle", sync);
    document.addEventListener("visibilitychange", sync);
}

install();
