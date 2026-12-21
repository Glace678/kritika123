// 【模块职责】保存工坊页面的 DOM 引用、当前模型和本次预览的活状态。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。

const viewSession = {
  painter: undefined,
  dyeSelection: 0,
  clipPlayback: null,
  lodPlayback: null,
  demoMesh: undefined,
  shadows: undefined,
  photoEntries: [],
};

const byId = id => document.getElementById(id);

const STUDIO_ORBIT = 1.6;

const STUDIO_NEAR = .08;

const status = byId('status');

const metrics = byId('metrics');

const scope = byId('scope');

const state = {file: null, view: null, atlas: null, motion: null, generation: 0, scene: 'mesh',
  material: null, materialStatus: '未加载有机主许可的脸部材质。', dyeSlots: null};

const photoMotions = new Map();

export {STUDIO_NEAR, STUDIO_ORBIT, byId, metrics, photoMotions, scope, state, status, viewSession};
