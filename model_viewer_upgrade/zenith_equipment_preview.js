// 【模块职责】显示已验证的手动离线普通装备对照。
// 【上游入口与下游输出】固定回环 GET；只输出 11 槽和动作说明。
// 【线程模型与不变量】记录在页面中只读，切换不会应用预设或请求新文件。
// 【安全修改指南】定义只用 textContent，缺失目标不映射成空槽或可装备。
const status = document.querySelector("#equipment-preview-status");
const record = document.querySelector("#equipment-preview-record");
const table = document.querySelector("#equipment-preview-table");
const rows = document.querySelector("#equipment-preview-rows");
const meanings = {KEEP: "保持", CLEAR: "拟清空", EQUIP: "拟装备", MISSING: "目标缺失"};
const names = {MAIN_WEAPON: "主武器", HEAD: "头部", UPPER: "上装", LOWER: "下装", HAND: "手部",
    FOOT: "脚部", NECK: "项链", EAR: "耳饰", FINGER: "戒指", BELT: "腰带", BELTACC: "腰饰"};

function render(entries) {
    const content = [];
    for (const entry of entries) {
        const row = document.createElement("tr");
        row.dataset.slot = entry.slot;
        row.dataset.action = entry.action;
        const target = entry.action === "MISSING" ? "未找到目标" : entry.desired;
        const fields = [names[entry.slot] + " · " + entry.slot, entry.current, target,
            entry.action + " · " + meanings[entry.action]];
        for (const text of fields) {
            const cell = document.createElement("td");
            cell.textContent = text;
            row.append(cell);
        }
        content.push(row);
    }
    rows.replaceChildren(...content);
    table.hidden = false;
}

async function load() {
    try {
        const result = await fetch("/zenith/equipment-preview/data", {cache: "no-store"});
        if (result.status === 404) {
            status.textContent = "启动时未配置装备预设记录。";
            return;
        }
        if (!result.ok) {
            throw new Error("unavailable");
        }
        const views = await result.json();
        for (const [index] of views.entries()) {
            record.add(new Option("离线记录 " + (index + 1), index));
        }
        document.querySelector("#equipment-preview-choice").hidden = views.length < 2;
        record.addEventListener("change", () => render(views[Number(record.value)]));
        render(views[0]);
        status.textContent = "已加载 " + views.length + " 份已固定的离线记录；未更改装备。";
    } catch {
        rows.replaceChildren();
        table.hidden = true;
        status.textContent = "离线记录无法显示。";
    }
}

const panelNames = {AttackPower: "攻击力", AttackSpeed: "攻击速度",
    CriticalDamageRatePlusToMonster: "对怪物暴伤加成", CriticalRating: "暴击值", DamagePlusRate: "伤害加成"};

function renderPanel(summary) {
    const content = [];
    for (const line of summary) {
        const row = document.createElement("tr");
        row.dataset.status = line.status;
        const known = Object.hasOwn(panelNames, line.status);
        const title = known ? panelNames[line.status] + " · " + line.status : line.status;
        for (const value of [title, line.before, line.after, line.delta ?? "无法计算（有缺失）"]) {
            const cell = document.createElement("td");
            cell.textContent = value;
            row.append(cell);
        }
        content.push(row);
    }
    document.querySelector("#equipment-panel-rows").replaceChildren(...content);
    document.querySelector("#equipment-panel-empty").hidden = summary.length !== 0;
    document.querySelector("#equipment-panel").hidden = false;
}

async function loadPanel() {
    const panel = document.querySelector("#equipment-panel");
    panel.hidden = true;
    try {
        const response = await fetch("/zenith/equipment-preview/panel-data", {cache: "no-store"});
        if (!response.ok) {
            return;
        }
        renderPanel(await response.json());
    } catch {
        document.querySelector("#equipment-panel-rows").replaceChildren();
        panel.hidden = true;
    }
}

load();
loadPanel();
