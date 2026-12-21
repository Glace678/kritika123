/* 【模块职责】在 Node 中用最小 DOM 边界验证工坊快门按钮与异步路径。
 * 【上游入口与下游输出】读取实际 zenith_view.js；验证按钮事件调用固定本机路由。
 * 【线程模型与不变量】点击前固定选帧，不伪装为真实浏览器或 WebGL 验收。
 * 【安全修改指南】保持不使用外部包或网络，真正 PNG 由 HTTP 回归另外验证。
 */
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function documentFixture() {
  const values = new Map();
  function getElementById(id) {
    if (!values.has(id)) {
      const callbacks = new Map();
      values.set(id, {callbacks, addEventListener(type, callback) {
        callbacks.set(type, callback);
      }});
    }
    return values.get(id);
  }
  return {getElementById, addEventListener() {}};
}

function loadControls(document, fetch) {
  const file = path.join(__dirname, '..', 'model_viewer_upgrade', 'zenith_view.js');
  const source = fs.readFileSync(file, 'utf8')
    .replace(/^import .*;\r?\n/gm, '')
    .replace(/\r?\nstart\(\);\s*$/, '\n');
  const context = vm.createContext({
    document, fetch, window: {addEventListener() {}}, setTimeout: resolve => resolve(),
    OKLAB_SHADER: '', DAYLIGHT_SHADER: '', DAYLIGHT_UNIFORMS: [], bindShadow: () => ({}),
    PreviewFrameLoop: class { constructor() {} }, PreviewSparks: class { constructor() {} },
    DemoMeshlets: class { constructor() {} }, FacePass: class { constructor() {} },
  });
  const bootstrap = source + '\ncontrols();\nglobalThis.motionState = state;';
  vm.runInContext(bootstrap, context);
  return context.motionState;
}

function response(data, ok = true) {
  return {ok, json: async () => data};
}

async function main() {
  const document = documentFixture();
  const get = id => document.getElementById(id);
  const requests = [];
  let state;
  const first = {token: '0123456789abcdef0123456789abcdef', frame: 2, method: 'dqs'};
  const fetch = async (url, options) => {
    requests.push({url, options});
    if (options) {
      state.motion = null;
      return response({id: first.token});
    }
    return response({state: 'ready'});
  };
  state = loadControls(document, fetch);
  state.motion = first;
  get('motion-frame').value = '2';
  get('motion-method').value = 'dqs';
  get('mesh-version').value = 'refined';
  const click = get('shutter-take').callbacks.get('click');
  await click();
  assert.equal(requests[0].url, '/zenith/shutter');
  assert.deepEqual(JSON.parse(requests[0].options.body), {...first, version: 'refined'});
  assert.equal(get('shutter-download').href, '/zenith/shutter/' + first.token + '/download');
  assert.equal(get('shutter-download').hidden, false);
  assert.match(get('shutter-report').value, /授权帧 3/);
  await click();
  assert.deepEqual(JSON.parse(requests[2].options.body), {demo: true});
  assert.match(get('shutter-report').value, /自有示范/);
  state.motion = first;
  get('motion-frame').value = '4';
  await click();
  assert.match(get('shutter-report').value, /等待当前帧核验/);
  assert.equal(requests.length, 4);
  console.log('PASS registered button, frozen verified frame, explicit demo, and pending-frame boundary');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
