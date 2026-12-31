// 【模块职责】前端 GPU 贴图预算账本：探测 MAX_TEXTURE_SIZE、精确核算 Mip 链字节、安全降采样/纯色拒载与零泄漏释放。
// 【上游入口与下游输出】供 p18_prop_room/room.js 与 Node 测试套件直接导入，不依赖外部包或修改游戏判定。
// 【线程模型与不变量】主线程单账本持有活跃句柄；每次切图先释放旧句柄再分配，residentBytes 恒 <= budgetBytes，离页归零。
// 【验证方法】运行 node model_viewer_upgrade/p18_prop_room/test_l182_texture_budget.mjs 核对封顶、降采样与 20 轮零泄漏。

export const HARD_MAX_DIM = 4096;
export const FALLBACK_MAX_TEXTURE_SIZE = 2048;
export const DEFAULT_BUDGET_BYTES = 16 * 1024 * 1024;
export const MIN_READABLE_DIM = 4;

const BLOCK_FORMATS = new Map([
  ["dxt1", 8],
  ["bc1", 8],
  ["ati1", 8],
  ["bc4u", 8],
  ["bc4s", 8],
  ["dxt2", 16],
  ["dxt3", 16],
  ["dxt4", 16],
  ["dxt5", 16],
  ["bc2", 16],
  ["bc3", 16],
  ["ati2", 16],
  ["bc5u", 16],
  ["bc5s", 16],
  ["bc7", 16],
]);

const UNCOMPRESSED_FORMATS = new Map([
  ["rgba", [4, 1]],
  ["rgba8", [4, 1]],
  ["raw", [4, 1]],
  ["rgb", [3, 1]],
  ["rgb8", [3, 1]],
  ["rg8", [2, 1]],
  ["r8", [1, 1]],
  ["l16", [1, 2]],
  ["dds_l16", [1, 2]],
  ["r16", [1, 2]],
  ["rgba16f", [4, 2]],
  ["rgba32f", [4, 4]],
]);

function isPositiveInt(value) {
  return Number.isInteger(value) && value > 0;
}

export function probeMaxTextureSize(gl = null, hardCap = HARD_MAX_DIM) {
  const cap = isPositiveInt(hardCap) ? hardCap : HARD_MAX_DIM;
  if (gl && typeof gl.getParameter === "function" && gl.MAX_TEXTURE_SIZE !== undefined) {
    const reported = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    if (isPositiveInt(reported)) {
      return Math.min(reported, cap);
    }
  }
  if (!gl && typeof document !== "undefined" && typeof document.createElement === "function") {
    const probeCanvas = document.createElement("canvas");
    const ctx =
      probeCanvas.getContext?.("webgl2") || probeCanvas.getContext?.("webgl") || null;
    if (ctx && typeof ctx.getParameter === "function") {
      const reported = ctx.getParameter(ctx.MAX_TEXTURE_SIZE);
      ctx.getExtension?.("WEBGL_lose_context")?.loseContext?.();
      if (isPositiveInt(reported)) {
        return Math.min(reported, cap);
      }
    }
  }
  return Math.min(FALLBACK_MAX_TEXTURE_SIZE, cap);
}

export function parseTextureDescriptor(descriptor) {
  if (!descriptor || typeof descriptor !== "object") {
    return { error: "invalid_descriptor" };
  }
  const { width, height } = descriptor;
  if (!isPositiveInt(width) || !isPositiveInt(height)) {
    return { error: "invalid_dimensions" };
  }
  const rawFormat = descriptor.format ?? "rgba8";
  if (typeof rawFormat !== "string" || !rawFormat.trim()) {
    return { error: "invalid_format" };
  }
  const format = rawFormat.trim().toLowerCase();
  const rawMips = descriptor.mip_levels ?? descriptor.mipLevels ?? 1;
  const maxMips = Math.floor(Math.log2(Math.max(width, height))) + 1;
  if (!isPositiveInt(rawMips) || rawMips > maxMips) {
    return { error: "invalid_mip_levels" };
  }
  if (descriptor.channels !== undefined && descriptor.channels !== null) {
    if (!isPositiveInt(descriptor.channels) || descriptor.channels > 4) {
      return { error: "invalid_channels" };
    }
  }
  if (BLOCK_FORMATS.has(format)) {
    return {
      width,
      height,
      mipLevels: rawMips,
      format,
      blockBytes: BLOCK_FORMATS.get(format),
      channels: 0,
      bytesPerChannel: 0,
    };
  }
  if (!UNCOMPRESSED_FORMATS.has(format)) {
    return { error: "unsupported_format" };
  }
  const [defaultChannels, defaultBpc] = UNCOMPRESSED_FORMATS.get(format);
  const channels = descriptor.channels ?? defaultChannels;
  const bpc = descriptor.bytes_per_channel ?? descriptor.bytesPerChannel ?? defaultBpc;
  if (!isPositiveInt(bpc) || ![1, 2, 4].includes(bpc)) {
    return { error: "invalid_bytes_per_channel" };
  }
  return {
    width,
    height,
    mipLevels: rawMips,
    format,
    blockBytes: 0,
    channels,
    bytesPerChannel: bpc,
  };
}

export function calculateMipLevelBytes(width, height, spec) {
  if (spec.blockBytes > 0) {
    return Math.ceil(width / 4) * Math.ceil(height / 4) * spec.blockBytes;
  }
  return width * height * spec.channels * spec.bytesPerChannel;
}

export function buildMipChain(descriptor) {
  const spec = parseTextureDescriptor(descriptor);
  if (spec.error) {
    return { error: spec.error, levels: [], totalBytes: 0 };
  }
  const levels = [];
  let totalBytes = 0;
  for (let level = 0; level < spec.mipLevels; level++) {
    const width = Math.max(1, spec.width >> level);
    const height = Math.max(1, spec.height >> level);
    const bytes = calculateMipLevelBytes(width, height, spec);
    levels.push({ level, width, height, bytes });
    totalBytes += bytes;
  }
  return { spec, levels, totalBytes };
}

function findDownsampledLevel(spec, levels, totalBytes, maxDim, remainingBytes) {
  const reason =
    spec.width > maxDim || spec.height > maxDim ? "max_dim_exceeded" : "budget_exceeded";
  let tailBytes = totalBytes;
  for (let i = 0; i < levels.length; i++) {
    const { level, width, height, bytes } = levels[i];
    const aligned = spec.blockBytes === 0 || (width % 4 === 0 && height % 4 === 0);
    if (aligned && width <= maxDim && height <= maxDim && tailBytes <= remainingBytes) {
      return {
        action: "downsample",
        reason,
        firstLevel: level,
        width,
        height,
        mipLevels: levels.length - i,
        bytes: tailBytes,
        originalBytes: totalBytes,
        downsampled: true,
        fallback: null,
      };
    }
    tailBytes -= bytes;
  }
  if (spec.blockBytes > 0 || levels.length > 1) {
    return null;
  }
  const maxShift = Math.floor(Math.log2(Math.max(spec.width, spec.height)));
  for (let shift = 1; shift <= maxShift; shift++) {
    const width = Math.max(1, spec.width >> shift);
    const height = Math.max(1, spec.height >> shift);
    if (width < MIN_READABLE_DIM && height < MIN_READABLE_DIM) {
      break;
    }
    const bytes = calculateMipLevelBytes(width, height, spec);
    if (width <= maxDim && height <= maxDim && bytes <= remainingBytes) {
      return {
        action: "downsample",
        reason,
        firstLevel: shift,
        width,
        height,
        mipLevels: 1,
        bytes,
        originalBytes: totalBytes,
        downsampled: true,
        fallback: null,
      };
    }
  }
  return null;
}

function releaseSingleHandle(handle, gl) {
  if (!handle) {
    return;
  }
  if (typeof handle.close === "function") {
    handle.close();
    return;
  }
  if (gl && typeof gl.deleteTexture === "function") {
    gl.deleteTexture(handle);
    return;
  }
  if (typeof handle.deleteTexture === "function") {
    handle.deleteTexture();
  }
}

export function formatByteSize(bytes) {
  if (bytes === 0) {
    return "0";
  }
  const mib = 1024 * 1024;
  if (bytes >= mib) {
    const val = bytes / mib;
    return (Number.isInteger(val) ? String(val) : val.toFixed(2)) + " MiB";
  }
  if (bytes >= 1024) {
    const val = bytes / 1024;
    return (Number.isInteger(val) ? String(val) : val.toFixed(1)) + " KiB";
  }
  return bytes + " B";
}

export class TextureBudgetLedger {
  constructor(options = {}) {
    const {
      gl = null,
      maxTextureSize = null,
      hardMaxDim = HARD_MAX_DIM,
      budgetBytes = DEFAULT_BUDGET_BYTES,
    } = options;
    this.gl = gl;
    this.hardMaxDim = isPositiveInt(hardMaxDim) ? hardMaxDim : HARD_MAX_DIM;
    this.deviceMaxTextureSize = isPositiveInt(maxTextureSize)
      ? maxTextureSize
      : probeMaxTextureSize(gl, this.hardMaxDim);
    this.maxDim = Math.min(this.deviceMaxTextureSize, this.hardMaxDim);
    this.budgetBytes =
      Number.isInteger(budgetBytes) && budgetBytes >= 0 ? budgetBytes : DEFAULT_BUDGET_BYTES;
    this.residentBytes = 0;
    this.activeHandles = new Map();
    this.warnings = [];
    this.downsampledCount = 0;
    this.rejectedCount = 0;
  }

  get remainingBytes() {
    return Math.max(0, this.budgetBytes - this.residentBytes);
  }

  planTexture(descriptor, remainingBytes = this.remainingBytes) {
    const built = buildMipChain(descriptor);
    if (built.error) {
      return {
        action: "reject",
        reason: built.error,
        firstLevel: 0,
        width: 0,
        height: 0,
        mipLevels: 0,
        bytes: 0,
        originalBytes: 0,
        downsampled: false,
        fallback: "solid_color",
      };
    }
    const { spec, levels, totalBytes } = built;
    const withinDim = spec.width <= this.maxDim && spec.height <= this.maxDim;
    if (withinDim && totalBytes <= remainingBytes) {
      return {
        action: "accept",
        reason: "ok",
        firstLevel: 0,
        width: spec.width,
        height: spec.height,
        mipLevels: levels.length,
        bytes: totalBytes,
        originalBytes: totalBytes,
        downsampled: false,
        fallback: null,
      };
    }
    const trimmed = findDownsampledLevel(spec, levels, totalBytes, this.maxDim, remainingBytes);
    if (trimmed) {
      return trimmed;
    }
    return {
      action: "reject",
      reason: "budget_exhausted",
      firstLevel: 0,
      width: 0,
      height: 0,
      mipLevels: 0,
      bytes: 0,
      originalBytes: totalBytes,
      downsampled: false,
      fallback: "solid_color",
    };
  }

  acquire(id, descriptor, createHandle = null) {
    const key = String(id);
    if (this.activeHandles.has(key)) {
      const existing = this.activeHandles.get(key);
      releaseSingleHandle(existing.handle, this.gl);
      this.residentBytes -= existing.bytes;
      this.activeHandles.delete(key);
    }
    const plan = this.planTexture(descriptor, this.remainingBytes);
    if (plan.action === "reject") {
      this.rejectedCount += 1;
      this.warnings.push(`${key}: 已拒载并降级纯色 (${plan.reason})`);
      return { ok: false, handle: null, plan };
    }
    let handle = null;
    if (typeof createHandle === "function") {
      handle = createHandle(plan, descriptor);
    } else if (this.gl && typeof this.gl.createTexture === "function") {
      handle = this.gl.createTexture();
    } else {
      handle = { id: key, closed: false, close() { this.closed = true; } };
    }
    if (!handle) {
      this.rejectedCount += 1;
      const failedPlan = {
        ...plan,
        action: "reject",
        reason: "device_upload_failed",
        bytes: 0,
        fallback: "solid_color",
      };
      this.warnings.push(`${key}: GPU 纹理句柄创建失败，降级纯色`);
      return { ok: false, handle: null, plan: failedPlan };
    }
    this.activeHandles.set(key, { handle, bytes: plan.bytes, plan });
    this.residentBytes += plan.bytes;
    if (plan.downsampled) {
      this.downsampledCount += 1;
      this.warnings.push(`${key}: 已降采样至 ${plan.width}×${plan.height} (${plan.reason})`);
    }
    return { ok: true, handle, plan };
  }

  loadBatch(descriptors, createHandle = null) {
    this.releaseAll();
    const list = Array.isArray(descriptors) ? descriptors : [];
    const results = [];
    for (let i = 0; i < list.length; i++) {
      const item = list[i];
      const id = item && typeof item.id === "string" && item.id ? item.id : `tex_${i}`;
      results.push(this.acquire(id, item, createHandle));
    }
    return {
      results,
      residentBytes: this.residentBytes,
      budgetBytes: this.budgetBytes,
      activeCount: this.activeHandles.size,
      downsampledCount: this.downsampledCount,
      rejectedCount: this.rejectedCount,
      warnings: [...this.warnings],
    };
  }

  releaseAll() {
    for (const entry of this.activeHandles.values()) {
      releaseSingleHandle(entry.handle, this.gl);
    }
    this.activeHandles.clear();
    this.residentBytes = 0;
    this.warnings = [];
    this.downsampledCount = 0;
    this.rejectedCount = 0;
  }

  formatSummary() {
    const base = `贴图预算 ${formatByteSize(this.residentBytes)} / ${formatByteSize(this.budgetBytes)}`;
    const notes = [];
    if (this.downsampledCount > 0) {
      notes.push(`降采样 ${this.downsampledCount}`);
    }
    if (this.rejectedCount > 0) {
      notes.push(`纯色降级 ${this.rejectedCount}`);
    }
    return notes.length ? `${base} · ${notes.join(" · ")}` : base;
  }

  bindLifecycleRelease(target = globalThis) {
    if (!target || typeof target.addEventListener !== "function") {
      return () => {};
    }
    const onUnload = () => {
      this.releaseAll();
    };
    target.addEventListener("pagehide", onUnload);
    target.addEventListener("beforeunload", onUnload);
    return () => {
      target.removeEventListener?.("pagehide", onUnload);
      target.removeEventListener?.("beforeunload", onUnload);
    };
  }
}
