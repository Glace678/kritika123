# 【模块职责】验证 p18_acoustic_room/room.js 的单次迭代峰值扫描、大数组栈安全与触觉幅值有限性钳制。
# 【上游入口与下游输出】通过 Node VM 最小 DOM/Canvas/Gamepad 沙箱加载 room.js，输出结构化 JSON 断言结果。
# 【线程模型与不变量】纯离线单进程确定性执行，不依赖外部音频库或物理手柄，严格验证 [0, 1] 与 [0, 100] 钳制契约。
# 【安全修改指南（供人类与轻量 AI 阅读）】同时支持 pytest 与 unittest；禁止放宽有限性、[0, 1] 幅值区间或 50k/100k 栈安全断言。
import json
from pathlib import Path
import subprocess
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOM_JS = REPO_ROOT / "model_viewer_upgrade" / "p18_acoustic_room" / "room.js"

NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [roomPath, specJson] = process.argv.slice(1);
const spec = JSON.parse(specJson);
const source = fs.readFileSync(roomPath, "utf8");

function buildHaptics(cfg) {
  if (cfg.kind === "large") {
    const rows = new Array(cfg.count);
    for (let i = 0; i < cfg.count; i++) {
      rows[i] = [i * 0.01, 0.05, 0.08, 0.12, 0.4, 0.3];
    }
    return rows;
  }
  if (cfg.kind === "poisoned") {
    return [
      [0.0, NaN, Infinity, -Infinity, 0.2, 0.2],
      [0.5, 0.2, 0.4, 0.5, 0.3, 0.2],
      [1.0, 1e-320, 0.0, 0.0, 0.1, 0.1],
    ];
  }
  if (cfg.kind === "floor") {
    return [
      [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
      [0.5, NaN, Infinity, -Infinity, 0.0, 0.0],
      [1.0, 1e-320, 0.0, 0.0045, 0.0, 0.0],
    ];
  }
  if (cfg.kind === "empty") {
    return [];
  }
  return cfg.rows.map((row) =>
    row.map((v) => {
      if (v === "NaN") return NaN;
      if (v === "Infinity") return Infinity;
      if (v === "-Infinity") return -Infinity;
      return v;
    })
  );
}

function createSandbox(haptics, inputFrames) {
  const drawOps = [];
  const playCalls = [];
  let resetCalls = 0;

  const ctx = {
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    fillRect() {},
    beginPath() {},
    moveTo(x, y) {
      drawOps.push({ op: "moveTo", x, y });
    },
    lineTo(x, y) {
      drawOps.push({ op: "lineTo", x, y });
    },
    stroke() {},
  };

  const elements = {
    audio: {
      src: "",
      currentTime: 0,
      paused: true,
      ended: false,
      load() {},
      pause() {
        this.paused = true;
      },
      play() {
        this.paused = false;
        return Promise.resolve();
      },
    },
    plot: {
      width: 720,
      height: 166,
      dataset: {},
      getContext() {
        return ctx;
      },
    },
    scene: { value: "open" },
    strength: { value: "0", oninput: null },
    pct: { textContent: "0%" },
    device: { textContent: "" },
    geometry: { textContent: "" },
    status: { textContent: "" },
    play: { disabled: true, onclick: null },
    stop: { onclick: null },
  };

  const actuator = {
    playEffect(type, params) {
      playCalls.push({ type, params });
      return Promise.resolve("complete");
    },
    reset() {
      resetCalls += 1;
      return Promise.resolve("complete");
    },
  };

  const recordPayload = {
    sr: 48000,
    input_frames: inputFrames || 48000,
    geometry: { blocked: 0, rays: 8, distance: 2.5, detour: 0, echo_path: 0 },
    haptics,
  };

  const document = {
    hidden: false,
    getElementById(id) {
      return elements[id];
    },
    addEventListener() {},
  };

  const sandbox = {
    document,
    window: { addEventListener() {} },
    navigator: {
      getGamepads() {
        return [{ vibrationActuator: actuator }];
      },
    },
    fetch() {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(recordPayload),
      });
    },
    requestAnimationFrame() {
      return 1;
    },
    cancelAnimationFrame() {},
    Math,
    Number,
    String,
    Array,
    Promise,
    Error,
  };

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: roomPath });
  return {
    sandbox,
    elements,
    drawOps,
    playCalls,
    getResetCalls: () => resetCalls,
  };
}

async function main() {
  const haptics = buildHaptics(spec.haptics);
  const env = createSandbox(haptics, spec.inputFrames);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const results = {
    playDisabled: env.elements.play.disabled,
    status: env.elements.status.textContent,
    hapticFrames: env.elements.plot.dataset.hapticFrames,
    caseName: env.elements.plot.dataset.case,
    drawOps: spec.includeDrawOps ? env.drawOps : env.drawOps.length,
    steps: [],
  };

  for (const step of spec.steps || []) {
    const beforePlay = env.playCalls.length;
    const beforeReset = env.getResetCalls();
    if ("hidden" in step) {
      env.sandbox.document.hidden = Boolean(step.hidden);
    }
    if ("strength" in step) {
      env.elements.strength.value = step.strength;
      if (step.triggerInput !== false) {
        env.elements.strength.oninput();
      }
    }
    if ("pulseIndex" in step) {
      env.sandbox.pulse(step.pulseIndex);
      await new Promise((r) => setImmediate(r));
    }
    results.steps.push({
      pct: env.elements.pct.textContent,
      newPlayCalls: env.playCalls.slice(beforePlay),
      resetDelta: env.getResetCalls() - beforeReset,
      device: env.elements.device.textContent,
    });
  }

  process.stdout.write(JSON.stringify(results));
}

main().catch((err) => {
  process.stderr.write(String(err && err.stack ? err.stack : err));
  process.exit(1);
});
"""


def _run_room_scenario(spec):
    proc = subprocess.run(
        ["node", "-e", NODE_HARNESS, str(ROOM_JS), json.dumps(spec)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Node harness failed ({proc.returncode}): {proc.stderr}")
    return json.loads(proc.stdout)


class RoomPeakAndHapticsClampTests(unittest.TestCase):
    def test_normal_slider_and_haptic_frame_behavior(self):
        res = _run_room_scenario(
            {
                "haptics": {
                    "kind": "custom",
                    "rows": [[0.0, 0.2, 0.3, 0.4, 0.6, 0.4]],
                },
                "steps": [
                    {"strength": "50", "pulseIndex": 0},
                    {"strength": "0", "pulseIndex": 0},
                ],
            }
        )
        self.assertFalse(res["playDisabled"])
        self.assertEqual(res["caseName"], "open")
        self.assertEqual(res["hapticFrames"], "1")

        step_active = res["steps"][0]
        self.assertEqual(step_active["pct"], "50%")
        self.assertEqual(len(step_active["newPlayCalls"]), 1)
        params = step_active["newPlayCalls"][0]["params"]
        self.assertAlmostEqual(params["strongMagnitude"], 0.3, places=6)
        self.assertAlmostEqual(params["weakMagnitude"], 0.2, places=6)
        self.assertEqual(params["duration"], 40)
        self.assertEqual(params["startDelay"], 0)

        step_zero = res["steps"][1]
        self.assertEqual(step_zero["pct"], "0%")
        self.assertEqual(step_zero["resetDelta"], 1)
        self.assertEqual(step_zero["newPlayCalls"], [])

    def test_extreme_slider_values_clamped_and_reset_on_zero(self):
        res = _run_room_scenario(
            {
                "haptics": {
                    "kind": "custom",
                    "rows": [[0.0, 0.2, 0.3, 0.4, 0.9, 0.8]],
                },
                "steps": [
                    {"strength": "500", "pulseIndex": 0},
                    {"strength": "-25", "pulseIndex": 0},
                    {"strength": "50", "pulseIndex": 0},
                    {"strength": "NaN", "pulseIndex": 0},
                    {"strength": "50", "pulseIndex": 0},
                    {"strength": "Infinity", "pulseIndex": 0},
                    {"strength": "50", "pulseIndex": 0},
                    {"strength": "", "pulseIndex": 0},
                ],
            }
        )
        high_step = res["steps"][0]
        self.assertEqual(high_step["pct"], "100%")
        self.assertEqual(len(high_step["newPlayCalls"]), 1)
        high_params = high_step["newPlayCalls"][0]["params"]
        self.assertAlmostEqual(high_params["strongMagnitude"], 0.9, places=6)
        self.assertAlmostEqual(high_params["weakMagnitude"], 0.8, places=6)

        for idx in (1, 3, 5, 7):
            zero_step = res["steps"][idx]
            self.assertEqual(zero_step["pct"], "0%")
            self.assertEqual(zero_step["resetDelta"], 1)
            self.assertEqual(zero_step["newPlayCalls"], [])

    def test_out_of_range_and_non_finite_haptic_frames_clamped(self):
        res = _run_room_scenario(
            {
                "haptics": {
                    "kind": "custom",
                    "rows": [
                        [0.0, 0.1, 0.2, 0.3, 2.5, -0.5],
                        [0.1, 0.1, 0.2, 0.3, "NaN", "Infinity"],
                        [0.2, 0.1, 0.2, 0.3, "-Infinity", 1.8],
                    ],
                },
                "steps": [
                    {"strength": "500", "pulseIndex": 0},
                    {"strength": "100", "pulseIndex": 1},
                    {"strength": "100", "pulseIndex": 2},
                    {"strength": "100", "pulseIndex": 99},
                ],
            }
        )
        expected = [(1.0, 0.0), (0.0, 0.0), (0.0, 1.0)]
        for idx, (exp_strong, exp_weak) in enumerate(expected):
            calls = res["steps"][idx]["newPlayCalls"]
            self.assertEqual(len(calls), 1)
            params = calls[0]["params"]
            self.assertEqual(params["strongMagnitude"], exp_strong)
            self.assertEqual(params["weakMagnitude"], exp_weak)
        self.assertEqual(res["steps"][3]["newPlayCalls"], [])

    def test_large_envelope_50k_and_100k_stack_safety(self):
        for count in (50000, 100000):
            res = _run_room_scenario(
                {
                    "haptics": {"kind": "large", "count": count},
                    "inputFrames": count * 480,
                }
            )
            self.assertFalse(res["playDisabled"])
            self.assertEqual(res["hapticFrames"], str(count))
            self.assertIn(f"{count} 个频谱时刻", res["status"])
            self.assertEqual(res["drawOps"], count * 3)

    def test_peak_poisoning_protection_and_floor_invariant(self):
        poisoned = _run_room_scenario(
            {"haptics": {"kind": "poisoned"}, "includeDrawOps": True}
        )
        self.assertFalse(poisoned["playDisabled"])
        # Row index 1 has finite values [0.2, 0.4, 0.5], so peak must be 0.5 (not NaN/Infinity).
        h = 166
        expected_ys = [h - 16 - ((h - 34) * v) / 0.5 for v in (0.2, 0.4, 0.5)]
        for channel, exp_y in enumerate(expected_ys):
            op = poisoned["drawOps"][channel * 3 + 1]
            self.assertAlmostEqual(op["y"], exp_y, places=6)

        floor_res = _run_room_scenario(
            {"haptics": {"kind": "floor"}, "includeDrawOps": True}
        )
        self.assertFalse(floor_res["playDisabled"])
        # Channel 2 (row[3] = 0.0045) with peak floor 0.009 -> 0.0045 / 0.009 = 0.5
        floor_op = floor_res["drawOps"][2 * 3 + 2]
        self.assertAlmostEqual(floor_op["y"], h - 16 - (h - 34) * 0.5, places=6)

        empty_res = _run_room_scenario({"haptics": {"kind": "empty"}})
        self.assertFalse(empty_res["playDisabled"])
        self.assertEqual(empty_res["hapticFrames"], "0")


if __name__ == "__main__":
    unittest.main()
