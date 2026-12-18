// 【模块职责】用生成调色板验证工坊真实 Oklab 往返与每切片最优匹配。
// 【上游入口与下游输出】Node 读取生产模块；仅输出合成测试结果。
// 【线程模型与不变量】无窗口、无网络，三点切片以穷举交叉核查。
// 【安全修改指南（供人类与轻量 AI 阅读）】保留反序负控、零强度及同色不漂移对照。
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const original = new URL('../model_viewer_upgrade/zenith_optics.js', import.meta.url);
const source = await readFile(process.argv[2] ?? original, 'utf8');
const api = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));

const first = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
];
const second = [
  [0, .13, .82],
  [.92, 0, .49],
  [.42, .84, 0],
];
const expected = [.6279553606, .2248630611, .1258462985];
const labRed = api.linearToLab(first[0]);
assert.ok(labRed.every((value, index) => Math.abs(value - expected[index]) < 1e-10));
for (const color of [...first, ...second]) {
    const out = api.labToLinear(api.linearToLab(color));
    assert.ok(out.every((value, index) => Math.abs(value - color[index]) < 3e-7));
}
assert.deepEqual(api.previewPalette(first, second, 0), first);
assert.notDeepEqual(api.previewPalette(first, second, .65), first);
const fixed = api.previewPalette(first, first, .8);
assert.ok(fixed.every((row, j) => row.every((value, i) => Math.abs(value - first[j][i]) < 3e-7)));
const permutations = [
    [0, 1, 2],
    [0, 2, 1],
    [1, 0, 2],
    [1, 2, 0],
    [2, 0, 1],
    [2, 1, 0],
];
const left = first.map(api.linearToLab);
const right = second.map(api.linearToLab);
let gaps = 0;
for (const { axis, start, end } of api.slicedCouplings(left, right)) {
    const dot = color => color.reduce((sum, value, i) => sum + value * axis[i], 0);
    const u = left.map(dot);
    const v = right.map(dot);
    const score = perm => u.reduce((sum, value, i) => sum + (value - v[perm[i]]) ** 2, 0);
    const optimum = Math.min(...permutations.map(score));
    const actual = start.reduce((sum, entry, i) => sum + (entry.sample - end[i].sample) ** 2, 0);
    gaps += score([0, 1, 2]) - optimum;
    assert.ok(Math.abs(optimum - actual) < 1e-14);
}
assert.ok(gaps > .01);
assert.throws(() => api.previewPalette(first, second, NaN), RangeError);
assert.throws(() => api.slicedCouplings([], []), RangeError);
console.log('oklab_transport: exact sliced matches, a negative control and production matrix round-trip');
