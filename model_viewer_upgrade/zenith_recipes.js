// 【模块职责】将已验证的配方清单索引为产物和材料，并展示可展开的依赖。
// 【上游入口与下游输出】读取同源只读固定路由；仅构造安全文本和原生网页控件。
// 【线程模型与不变量】无上传、无异步写入；依赖展开路径有循环、深度和数量限制。
// 【安全修改指南】不导入导出文本作为 HTML 或链接；缺项用明确提示，不猜掉率。
const source = document.querySelector('#recipe-source');
const query = document.querySelector('#recipe-query');
const mode = document.querySelector('#recipe-mode');
const form = document.querySelector('#recipe-search');
const roleFilter = document.querySelector('#recipe-role-filter');
const submit = document.querySelector('#recipe-submit');
const results = document.querySelector('#recipe-results');
const match = document.querySelector('#recipe-match');
const pager = document.querySelector('#recipe-page-controls');
const label = document.querySelector('#recipe-page-label');
const prevPage = document.querySelector('#recipe-prev');
const nextPage = document.querySelector('#recipe-next');
const selection = {rows: [], page: 0};
const RESULT_LIMIT = 60;
const BRANCH_LIMIT = 8;
const DEPTH_LIMIT = 6;
const NODE_LIMIT = 224;

function element(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) {
        node.textContent = String(text);
    }
    return node;
}

const labels = {
    CATALOG_NOT_SUPPLIED: '静态目录未提供',
    DEFINITION_NOT_FOUND: '未解析定义',
    TAB_MAP_NOT_AVAILABLE: '物品栏位映射未提供',
    TAB_NOT_MAPPED: '栏位未匹配',
    MULTIPLE_DEFINITIONS: '定义不唯一',
};

function describe(code, state) {
    return Object.hasOwn(labels, state) ? code + '〔' + labels[state] + '〕' : code;
}

function values(rows, sourceKey) {
    const index = new Map();
    for (const row of rows) {
        for (const id of sourceKey(row)) {
            if (!index.has(id)) {
                index.set(id, []);
            }
            index.get(id).push(row);
        }
    }
    return index;
}

function buildIndex(rows) {
    return {
        product: values(rows, row => [row.product]),
        ingredient: values(rows, row => row.inputs.map(item => item.code)),
    };
}

function summary(row) {
    return describe(row.product, row.productStatus) + ' ×' + row.quantity
        + ' ｜ ' + row.shop + ' · 配方 ' + row.recipeId + ' ｜ 金币 ' + row.gold;
}

const roleLabels = {
    REVIEWED_ROLE: '已核对角色栏位类别',
    ROLE_TAB_UNVERIFIED: '角色栏位未核对',
    DEFINITION_NOT_FOUND: '静态定义缺失',
    MULTIPLE_DEFINITIONS: '静态定义不唯一',
};

function roleLabel(state) {
    return Object.hasOwn(roleLabels, state) ? roleLabels[state] : '';
}

function roleSummary(row) {
    const missing = row.inputs.filter(item => item.roleTab !== 'REVIEWED_ROLE').length;
    return '产物：' + roleLabel(row.roleTab) + '；栏位／定义未核对材料 ' + missing +
        ' 项。仅静态资料，不判断玩家等级、阶位或持有量。';
}

function roleFilterAllows(row) {
    if (roleFilter.value === 'all') {
        return true;
    }
    const verified = row.roleTab === 'REVIEWED_ROLE' && row.inputs.every(item => item.roleTab === 'REVIEWED_ROLE');
    return verified === (roleFilter.value === 'verified');
}

function annotateIngredient(item, lineage, allowance, index) {
    const entry = element('li', describe(item.code, item.status) + ' ×' + item.qty);
    if (item.roleTab) {
        entry.append(element('p', roleLabel(item.roleTab) + '；持有数量未查询。'));
    }
    if (lineage.has(item.code)) {
        entry.append(element('p', '循环依赖；不重复展开'));
        return entry;
    }
    const options = index.get(item.code) || [];
    if (options.length === 0) {
        entry.append(element('p', '此导出中没有可展示的上游配方。'));
        return entry;
    }
    if (lineage.size >= DEPTH_LIMIT) {
        entry.append(element('p', '已到展开深度上限。'));
        return entry;
    }

    const detail = element('details');
    detail.append(element('summary', '展开上游配方（' + options.length + '）'));
    detail.addEventListener('toggle', () => {
        if (!detail.open || detail.children.length !== 1) {
            return;
        }
        const alternatives = element('ul');
        const nextPath = new Set([...lineage, item.code]);
        for (const option of options.slice(0, BRANCH_LIMIT)) {
            if (allowance.remaining === 0) {
                detail.append(element('p', '已到本次展开数量上限。'));
                break;
            }
            allowance.remaining -= 1;
            const node = element('li');
            node.append(element('p', summary(option)));
            node.append(tree(option, nextPath, allowance, index));
            alternatives.append(node);
        }
        if (options.length > BRANCH_LIMIT) {
            detail.append(element('p', '当前分支仅显示前 ' + BRANCH_LIMIT + ' 个配方。'));
        }
        detail.append(alternatives);
    });
    entry.append(detail);
    return entry;
}

function tree(row, lineage, allowance, index) {
    const items = element('ul');
    for (const ingredient of row.inputs) {
        items.append(annotateIngredient(ingredient, lineage, allowance, index));
    }
    return items;
}

function find(key, rows, index, method) {
    const direct = index[method].get(key);
    if (direct !== undefined) {
        return direct;
    }
    const lower = key.toLowerCase();
    if (method === 'ingredient') {
        return rows.filter(row => row.inputs.some(item => item.code.toLowerCase().includes(lower)));
    }
    return rows.filter(row => [row.product, row.shop, row.recipeId]
        .some(item => String(item).toLowerCase().includes(lower)));
}

function renderPage(index) {
    results.replaceChildren();
    const rows = selection.rows;
    const pages = Math.max(1, Math.ceil(rows.length / RESULT_LIMIT));
    const start = selection.page * RESULT_LIMIT;
    pager.hidden = pages === 1;
    label.textContent = '第 ' + (selection.page + 1) + ' / ' + pages + ' 页';
    prevPage.disabled = selection.page === 0;
    nextPage.disabled = selection.page + 1 >= pages;
    const allowance = {remaining: NODE_LIMIT};
    for (const row of rows.slice(start, start + RESULT_LIMIT)) {
        const entry = element('li');
        entry.dataset.recipeId = String(row.recipeId);
        entry.append(element('h2', summary(row)));
        if (row.roleTab) {
            entry.append(element('p', roleSummary(row)));
        }
        entry.append(element('p', '来源：' + row.source + ' ｜ 等级区间 ' + row.level.join('–')
            + ' ｜ 阶位区间 ' + row.tier.join('–')));
        entry.append(tree(row, new Set([row.product]), allowance, index.product));
        results.append(entry);
    }
}

function search(rows, index) {
    selection.page = 0;
    const key = query.value.trim();
    if (key) {
        selection.rows = find(key, rows, index, mode.value).filter(roleFilterAllows);
        match.textContent = '匹配 ' + selection.rows.length + ' 条。';
    } else {
        selection.rows = [];
        match.textContent = '请输入本地物品 ID 或配方关键字。';
    }
    renderPage(index);
}

function paging(index) {
    prevPage.addEventListener('click', () => {
        if (!prevPage.disabled) {
            selection.page -= 1;
            renderPage(index);
        }
    });
    nextPage.addEventListener('click', () => {
        if (!nextPage.disabled) {
            selection.page += 1;
            renderPage(index);
        }
    });
}

async function load() {
    try {
        const response = await fetch('/zenith/recipes-data', {credentials: 'same-origin', cache: 'no-store'});
        if (response.status === 404) {
            source.textContent = '尚未在工坊启动时提供授权配方导出。';
            return;
        }
        if (!response.ok) {
            throw new Error('recipe catalogue request failed');
        }
        const doc = await response.json();
        const index = buildIndex(doc.recipes);
        source.textContent = '原表导出：' + doc.recipes.length + ' 条；'
            + ' 当前角色是否可制作未评估。';
        form.addEventListener('submit', event => {
            event.preventDefault();
            search(doc.recipes, index);
        });
        const roleAvailable = doc.recipes.some(row => row.roleTab);
        document.querySelector('#recipe-role-filter-wrap').hidden = !roleAvailable;
        roleFilter.addEventListener('change', () => search(doc.recipes, index));
        paging(index);
        submit.disabled = false;
    } catch {
        source.textContent = '授权导出无法读取，未展示任何配方。';
    }
}

function settlementRow(row) {
    return row.stageId + '（推荐 Lv.' + row.stageLevel + '）· ' + row.difficulty + '/' + row.clearRank
        + ' · ' + row.ruleId + ' · 原表权重 ' + row.weight + ' · 数量 ' + row.quantityMin
        + '–' + row.quantityMax + ' · 来源 ' + row.source;
}

function browseSettlement(catalog, output) {
    const by = key => document.querySelector('#settlement-' + key);
    const filter = by('filter');
    const list = by('rows');
    const previous = by('prev');
    const next = by('next');
    const pageSize = 20;
    let current = 0;
    function display() {
        const needle = filter.value.trim().toLowerCase();
        const rows = catalog.entries.filter(row => row.stageId.toLowerCase().includes(needle));
        const pages = Math.max(1, Math.ceil(rows.length / pageSize));
        const start = current * pageSize;
        previous.disabled = current === 0;
        next.disabled = current + 1 >= pages;
        by('page').textContent = '匹配 ' + rows.length + ' 条 · ' + (current + 1) + ' / ' + pages;
        list.replaceChildren(...rows.slice(start, start + pageSize).map(row => element('li', settlementRow(row))));
    }
    filter.addEventListener('input', () => {
        current = 0;
        display();
    });
    previous.addEventListener('click', () => {
        current -= 1;
        display();
    });
    next.addEventListener('click', () => {
        current += 1;
        display();
    });
    output.textContent = catalog.itemId + ' · ' + catalog.difficulty + '/' + catalog.clearRank
        + ' · 原表直接候选 ' + catalog.stageCount + ' 个副本';
    if (catalog.unratedExcluded) {
        output.textContent += '；另有 ' + catalog.unratedExcluded + ' 个副本未核实推荐等级，未纳入。';
    }
    by('browse').hidden = false;
    display();
}

async function settlementSource() {
    const output = document.querySelector('#settlement-source');
    try {
        const response = await fetch('/zenith/settlement-source-data',
            {credentials: 'same-origin', cache: 'no-store'});
        if (response.status === 404) {
            output.textContent = '未配置本地结算查询。';
            return;
        }
        if (!response.ok) {
            throw new Error('settlement source request failed');
        }
        const data = await response.json();
        if (data.schema === 'zenith.settlement-drop-search.v2') {
            browseSettlement(data, output);
        } else if (data.entries.length) {
            output.textContent = data.itemId + ' · ' + settlementRow(data.entries[0]);
        } else {
            output.textContent = data.itemId + '：此查询没有直接结算候选。';
        }
    } catch {
        output.textContent = '无法读取授权的结算查询。';
    }
}

load();
settlementSource();

function jewelOptions(select, values) {
    select.replaceChildren(...values.map(value => new Option(value, value)));
}

function jewelBrowse(region, entries) {
    const shape = region.querySelector('#jewel-shape');
    const level = region.querySelector('#jewel-level');
    const item = region.querySelector('#jewel-item');
    const output = region.querySelector('output');
    let filtered = [];
    function updateValue() {
        const row = filtered.find(candidate => candidate.itemId === item.value);
        if (!row) {
            output.textContent = '没有符合此形状和等级的宝石。';
            return;
        }
        const {Id, IncreaseType, Value} = row.status;
        output.textContent = row.itemId + ' · ' + Id + ' ' + IncreaseType + ' ' + Value;
    }
    function filter() {
        filtered = entries.filter(row => row.shape === shape.value && row.level === Number(level.value));
        jewelOptions(item, filtered.map(row => row.itemId));
        updateValue();
    }
    jewelOptions(shape, [...new Set(entries.map(row => row.shape))].sort());
    jewelOptions(level, [...new Set(entries.map(row => row.level))].sort((a, b) => a - b));
    shape.addEventListener('change', filter);
    level.addEventListener('change', filter);
    item.addEventListener('change', updateValue);
    filter();
    region.hidden = false;
}

async function jewelPreview() {
    const region = document.querySelector('#jewel-preview');
    try {
        const response = await fetch('/zenith/jewel-preview-data', {cache: 'no-store'});
        if (!response.ok) {
            return;
        }
        const data = await response.json();
        if (data.schema === 'zenith.jewel-catalog.v2' && Array.isArray(data.entries)) {
            jewelBrowse(region, data.entries);
        }
    } catch {
        region.hidden = true;
    }
}

jewelPreview();

async function bossSource() {
    const region = document.querySelector('#boss-source-section');
    region.hidden = true;
    try {
        const response = await fetch('/zenith/boss-source-data', {credentials: 'same-origin', cache: 'no-store'});
        if (!response.ok) {
            return;
        }
        const data = await response.json();
        if (data.schema === 'zenith.boss-drop-search.v2') {
            showBossMatches(data);
            return;
        }
        if (data.schema !== 'zenith.boss-drop-source.v1') {
            return;
        }
        document.querySelector('#boss-source').textContent =
            data.itemId + ' · ' + data.stageId + ' / ' + data.difficulty + ' · ' + data.npcId +
            ' · 原表 ' + data.dropSource + '（物件表 ' + data.itemSource + '）' +
            '；只是静态直接来源，未验证实际掉率或拾取。';
        region.hidden = false;
    } catch {
        document.querySelector('#boss-source').textContent = '';
        region.hidden = true;
    }
}

function showBossMatches(data) {
    const region = document.querySelector('#boss-source-section');
    const status = document.querySelector('#boss-source');
    const summary = data.entries.length ? '已证直接来源 ' + data.entries.length + ' 项' : '在已查范围没有证据';
    status.textContent = data.itemId + ' · ' + summary + ' · 已核关卡 ' + data.stagesInspected +
        ' · 不可读关卡文件 ' + data.stageFilesUnavailable + '；不代表全量，未验证实际掉率或拾取。';
    const list = document.createElement('ol');
    for (const row of data.entries) {
        const text = row.stageId + ' / ' + row.difficulty + ' · ' + row.npcId + ' · 原表 ' + row.dropSource;
        list.append(element('li', text));
    }
    region.append(list);
    region.hidden = false;
}

bossSource();
