// 【模块职责】持有本地浏览器当前地图、DOM 控件和可释放显示资源。
// 【上游入口与下游输出】由同源工坊入口或相邻 ES 模块调用，不改游戏协议。
// 【线程模型与不变量】同页主线程持有会话；异步请求必须遵守当前选择的代次。
// 【安全修改指南】保留现有固定路由、资源所有权、取消旧请求语义和观测顺序。

const streamSession = {
  warmed: null,
  groundScar: null,
  mudMeshes: [],
  probeCurrent: null,
  meshSurface: null,
  residentMaterialBytes: 0,
  ascentBranches: [],
  surfaceFrame: 0,
  surfacePosition: null,
  splashGpu: null,
  splashFrame: null,
  walkProjection: null,
  walkProfile: null,
  walkActor: null,
  walkEpoch: 0,
  walkBusy: false,
  usedWarpWarm: false,
  climateFrame: 0,
  climateStep: null,
  climateElapsed: 0,
  climateMinute: -1,
  climateLux: 0,
  redraw: null,
  redrawMeshes: null,
  fxFrame: 0,
  fxStart: 0,
  generation: 0,
  catalogue: [],
};

const canvas = document.querySelector("#stream-canvas");

const ctx = canvas.getContext("2d");

const view = document.querySelector("#stream-view");

const mapSelect = document.querySelector("#stream-map");

const preloadButton = document.querySelector("#stream-preload");

const preloadClear = document.querySelector("#stream-preload-clear");

const preloadStatus = document.querySelector("#stream-preload-status");

const PRELOAD_MAX = 4 * 1024 ** 2;

const PRELOAD_MS = 10000;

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

const mudSwitch = document.querySelector("#stream-mud");

const mudStatus = document.querySelector("#stream-mud-status");

const mudSpots = [];

const MUD_LIMIT = 8;

const liveTextures = new Map();

const walkPanel = document.querySelector("#stream-author-walk");

const walkOpen = document.querySelector("#stream-walk-open");

const ascentSwitch = document.querySelector("#stream-walk-ascent");

const surfaceOptions = document.querySelector("#stream-surface-options");

const surfaceSwitch = document.querySelector("#stream-surface-step");

const walkControls = document.querySelector("#stream-walk-directions");

const walkStatus = document.querySelector("#stream-walk-status");

const warpWarm = document.querySelector("#stream-warp-warm");

const warpOptions = document.querySelector("#stream-warp-options");

const splashSwitch = document.querySelector("#stream-walk-splash");

const splashCanvas = document.querySelector("#stream-splash-canvas");

export {
  MUD_LIMIT, PRELOAD_MAX, PRELOAD_MS, ascentSwitch, canvas, climateStatus, climateSwitch, ctx,
  ddsStatus, fxStatus, fxSwitch, groundProbe, item, liveTextures, mapSelect, meshCanvas,
  meshColors, meshSwitch, mudSpots, mudStatus, mudSwitch, position, preloadButton, preloadClear,
  preloadStatus, reflectionSwitch, scarSwitch, splashCanvas, splashSwitch, status,
  streamSession, surfaceOptions, surfaceSwitch, textureBudget, textureBudgetStatus, view,
  walkControls, walkOpen, walkPanel, walkStatus, warningSwitch, warpOptions, warpWarm
};
