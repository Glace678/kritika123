// 【模块职责】验证前端 TextureBudgetLedger 的 MAX_TEXTURE_SIZE 封顶、Mip 链核算、4 MiB 降采样/拒载与 20 轮切图及离页零泄漏。
// 【上游入口与下游输出】由 node 直接执行，导入同目录 texture_budget.js 并以 node:assert/strict 断言门禁。
// 【线程模型与不变量】无头纯 Node 运行，使用确定性模拟 WebGL/ImageBitmap 句柄核对 100% 释放。
// 【验证方法】运行 node model_viewer_upgrade/p18_prop_room/test_l182_texture_budget.mjs，要求退出码为 0。

import assert from "node:assert/strict";
import {
  FALLBACK_MAX_TEXTURE_SIZE,
  HARD_MAX_DIM,
  TextureBudgetLedger,
  buildMipChain,
  probeMaxTextureSize,
} from "./texture_budget.js";

function expectedMipChainBytes(width, height, mipLevels, blockBytes = 0, stride = 4) {
  let total = 0;
  for (let i = 0; i < mipLevels; i++) {
    const mw = Math.max(1, width >> i);
    const mh = Math.max(1, height >> i);
    const row = blockBytes ? Math.ceil(mw / 4) * blockBytes : mw * stride;
    total += row * (blockBytes ? Math.ceil(mh / 4) : mh);
  }
  return total;
}

function createMockGl(maxTextureSize = 2048) {
  let nextId = 1;
  const created = new Set();
  const deleted = new Set();
  return {
    MAX_TEXTURE_SIZE: 0x0d33,
    getParameter(param) {
      return param === 0x0d33 ? maxTextureSize : 0;
    },
    createTexture() {
      const handle = { glTextureId: nextId++ };
      created.add(handle);
      return handle;
    },
    deleteTexture(handle) {
      assert.ok(created.has(handle), "deleteTexture called with unknown handle");
      assert.ok(!deleted.has(handle), "deleteTexture called twice on same handle");
      deleted.add(handle);
    },
    get stats() {
      return {
        created: created.size,
        deleted: deleted.size,
        live: created.size - deleted.size,
      };
    },
  };
}

function createMockWindow() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) {
      if (!listeners.has(type)) {
        listeners.set(type, new Set());
      }
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatch(type) {
      for (const fn of listeners.get(type) ?? []) {
        fn({ type });
      }
    },
  };
}

// 1. MAX_TEXTURE_SIZE probing and fallback
assert.equal(probeMaxTextureSize(null), FALLBACK_MAX_TEXTURE_SIZE);
assert.equal(probeMaxTextureSize(createMockGl(16384), HARD_MAX_DIM), 4096);
assert.equal(probeMaxTextureSize(createMockGl(1024), HARD_MAX_DIM), 1024);

// 2. Exact mip chain byte parity with tools/p9_texture_budget_auditor.py
const dxt1Chain = buildMipChain({ width: 2048, height: 1024, format: "dxt1", mip_levels: 12 });
assert.equal(dxt1Chain.totalBytes, expectedMipChainBytes(2048, 1024, 12, 8, 0));

const dxt5Chain = buildMipChain({ width: 512, height: 512, format: "dxt5", mip_levels: 10 });
assert.equal(dxt5Chain.totalBytes, expectedMipChainBytes(512, 512, 10, 16, 0));

const rgbaChain = buildMipChain({ width: 512, height: 256, format: "rgba8", channels: 4, mip_levels: 10 });
assert.equal(rgbaChain.totalBytes, expectedMipChainBytes(512, 256, 10, 0, 4));

const l16Chain = buildMipChain({ width: 512, height: 512, format: "l16", mip_levels: 1 });
assert.equal(l16Chain.totalBytes, 512 * 512 * 2);

// 3. Under MAX_TEXTURE_SIZE=2048 & budgetBytes=4 MiB: 16K + multi-2K injection
const BUDGET_4MIB = 4 * 1024 * 1024;
const glCap = createMockGl(2048);
const ledgerCap = new TextureBudgetLedger({ gl: glCap, budgetBytes: BUDGET_4MIB });
assert.equal(ledgerCap.maxDim, 2048);

const batch = ledgerCap.loadBatch([
  { id: "malicious_16k", width: 16384, height: 16384, channels: 4, mip_levels: 15, format: "rgba8" },
  { id: "prop_dxt1_2k_a", width: 2048, height: 2048, mip_levels: 12, format: "dxt1" },
  { id: "prop_dxt1_2k_b", width: 2048, height: 2048, mip_levels: 12, format: "dxt1" },
  { id: "prop_rgba_2k_c", width: 2048, height: 2048, channels: 4, mip_levels: 1, format: "rgba8" },
  { id: "prop_tiny_reject", width: 2048, height: 2048, channels: 4, mip_levels: 1, format: "rgba8" },
]);

assert.ok(batch.residentBytes <= BUDGET_4MIB, `residentBytes ${batch.residentBytes} > 4 MiB`);
assert.equal(ledgerCap.residentBytes, batch.residentBytes);
assert.ok(batch.downsampledCount >= 1, "expected at least one downsampled texture");
assert.ok(batch.warnings.length >= 1, "expected budget warning alerts");

for (const res of batch.results) {
  if (res.ok) {
    assert.ok(res.plan.width <= 2048 && res.plan.height <= 2048);
  } else {
    assert.equal(res.plan.fallback, "solid_color");
  }
}
// Verify DXT1 downsampled start level remains 4x4 aligned
const dxt1Result = batch.results[1];
if (dxt1Result.ok) {
  assert.equal(dxt1Result.plan.width % 4, 0);
  assert.equal(dxt1Result.plan.height % 4, 0);
}

// Verify hard rejection with solid_color fallback when budget is completely exhausted
const tightLedger = new TextureBudgetLedger({ gl: createMockGl(2048), budgetBytes: 32 });
const tightBatch = tightLedger.loadBatch([
  { id: "impossible", width: 1024, height: 1024, channels: 4, mip_levels: 1, format: "rgba8" },
]);
assert.equal(tightBatch.residentBytes, 0);
assert.equal(tightBatch.rejectedCount, 1);
assert.equal(tightBatch.results[0].ok, false);
assert.equal(tightBatch.results[0].plan.fallback, "solid_color");
assert.match(tightLedger.formatSummary(), /纯色降级 1/);

ledgerCap.releaseAll();
assert.equal(glCap.stats.live, 0);
assert.equal(ledgerCap.residentBytes, 0);

// 4. 20 consecutive prop/section switches + pagehide & beforeunload => 100% release, zero leaks
const glLoop = createMockGl(2048);
const win = createMockWindow();
const ledgerLoop = new TextureBudgetLedger({ gl: glLoop, budgetBytes: BUDGET_4MIB });
const unbind = ledgerLoop.bindLifecycleRelease(win);

let bitmapsCreated = 0;
let bitmapsClosed = 0;

for (let round = 0; round < 20; round++) {
  const report = ledgerLoop.loadBatch(
    [
      { id: `gl_dxt1_${round}`, width: 1024, height: 1024, mip_levels: 11, format: "dxt1" },
      { id: `bmp_rgba_${round}`, width: 256, height: 256, channels: 4, mip_levels: 1, format: "rgba8" },
    ],
    (plan, desc) => {
      if (desc.id.startsWith("bmp_")) {
        bitmapsCreated += 1;
        let closed = false;
        return {
          width: plan.width,
          height: plan.height,
          close() {
            assert.equal(closed, false, "ImageBitmap.close() called twice");
            closed = true;
            bitmapsClosed += 1;
          },
        };
      }
      return glLoop.createTexture();
    },
  );
  assert.ok(report.residentBytes > 0 && report.residentBytes <= BUDGET_4MIB);
  assert.equal(report.activeCount, 2);
  assert.equal(glLoop.stats.live, 1, `round ${round}: previous GL texture must be freed`);
  assert.equal(bitmapsCreated - bitmapsClosed, 1, `round ${round}: previous bitmap must be closed`);
}

// Trigger pagehide -> everything must drop to 0
win.dispatch("pagehide");
assert.equal(ledgerLoop.activeHandles.size, 0);
assert.equal(ledgerLoop.residentBytes, 0);
assert.equal(glLoop.stats.created, 20);
assert.equal(glLoop.stats.deleted, 20);
assert.equal(glLoop.stats.live, 0);
assert.equal(bitmapsCreated, 20);
assert.equal(bitmapsClosed, 20);

// Also verify beforeunload releases active handles
ledgerLoop.loadBatch([{ id: "final_gl", width: 512, height: 512, mip_levels: 1, format: "dxt1" }]);
assert.equal(ledgerLoop.activeHandles.size, 1);
assert.ok(ledgerLoop.residentBytes > 0);
win.dispatch("beforeunload");
assert.equal(ledgerLoop.activeHandles.size, 0);
assert.equal(ledgerLoop.residentBytes, 0);
assert.equal(glLoop.stats.created, 21);
assert.equal(glLoop.stats.deleted, 21);
assert.equal(glLoop.stats.live, 0);
unbind();

console.log(
  JSON.stringify(
    {
      status: "PASS",
      gates: "5/5",
      glCreated: glLoop.stats.created,
      glDeleted: glLoop.stats.deleted,
      bitmapsCreated,
      bitmapsClosed,
      finalResidentBytes: ledgerLoop.residentBytes,
    },
    null,
    2,
  ),
);
