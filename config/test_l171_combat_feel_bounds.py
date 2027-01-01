"""L171 config/ 打击感、卡肉顿帧与语言目录防篡改门禁测试。

职责：校验 config/ 下全部打击感 JSON/Lua 配置的安全区间、强 Schema 与跨文件一致性。
上下游：上游为 config/ 生产规则与 Lua 模板；下游服务 tools/ 编译器离线校验与 CI 门禁。
线程不变量：纯只读加载与内存深拷贝断言，无共享可变状态，不改写任何生产配置文件。
验证方法：python3 -m unittest config/test_l171_combat_feel_bounds.py
"""

import copy
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import unittest

CONFIG_DIR = Path(__file__).resolve().parent
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PRESET_RE = re.compile(r"^[a-z0-9_-]+$")
P9_TIERS = ("light", "heavy", "break", "ex")
P9_TOLERANCE = 1e-6


def _require_keys(obj, expected, label):
    if not isinstance(obj, dict):
        raise ValueError(f"{label} must be an object")
    if set(obj.keys()) != expected:
        raise ValueError(f"{label} keys mismatch: got {sorted(obj.keys())}, expected {sorted(expected)}")


def _parse_decimal(value, label):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} must be numeric, got {value!r}")
    try:
        num = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{label} invalid decimal: {value!r}") from exc
    if not num.is_finite():
        raise ValueError(f"{label} must be finite: {value!r}")
    return num


def _bound_decimal(value, low, high, label):
    num = _parse_decimal(value, label)
    lo, hi = Decimal(low), Decimal(high)
    if not lo <= num <= hi:
        raise ValueError(f"{label}={num} outside safe envelope [{lo}, {hi}]")
    return num


def _parse_float(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a JSON number, got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{label} must be finite, got {value!r}")
    return num


def _require_nonempty_str(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")


def _validate_camera_and_ai(rules):
    camera = rules["camera"]
    if not isinstance(camera, list) or len(camera) != 4:
        raise ValueError("camera must have exactly 4 tiers")
    prev_amp = Decimal(0)
    for idx, tier in enumerate(camera):
        _require_keys(tier, {"maxOriginalAmplitude", "gain", "maxAmplitude", "maxHz"}, f"camera[{idx}]")
        amp = _bound_decimal(tier["maxOriginalAmplitude"], "0.01", "2", f"camera[{idx}].maxOriginalAmplitude")
        if amp <= prev_amp:
            raise ValueError(f"camera[{idx}].maxOriginalAmplitude must strictly increase")
        prev_amp = amp
        _bound_decimal(tier["gain"], "0.1", "1", f"camera[{idx}].gain")
        _bound_decimal(tier["maxAmplitude"], "0.005", "1", f"camera[{idx}].maxAmplitude")
        _bound_decimal(tier["maxHz"], "5", "20", f"camera[{idx}].maxHz")

    ai = rules["ai"]
    ai_limits = {
        "AI_ATTACKINTERVALREDUCERATE": ("0.9", "1.5"),
        "AI_CLOSE_ACTIONDELAYBONUS": ("0.9", "1.3"),
        "AI_CLOSE_IDLEACTIONCHANCE": ("0.25", "0.75"),
    }
    _require_keys(ai, {"AI_ACTIONFAILDELAY", *ai_limits.keys()}, "ai")
    _bound_decimal(ai["AI_ACTIONFAILDELAY"], "0.45", "0.8", "ai.AI_ACTIONFAILDELAY")
    for key, (lo, hi) in ai_limits.items():
        row = ai[key]
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError(f"ai.{key} must have 5 difficulty tiers")
        nums = [_bound_decimal(x, lo, hi, f"ai.{key}") for x in row]
        if nums != sorted(nums):
            raise ValueError(f"ai.{key} must be non-decreasing")


def _validate_freeze_and_cancel(rules):
    freeze = rules["freeze"]
    _require_keys(freeze, {"maxRetriggerCooldownSeconds", "durationCaps", "minimumPlaySpeed"}, "freeze")
    _bound_decimal(freeze["maxRetriggerCooldownSeconds"], "0.02", "0.10", "freeze.maxRetriggerCooldownSeconds")
    _bound_decimal(freeze["minimumPlaySpeed"], "0.03", "0.15", "freeze.minimumPlaySpeed")
    caps = freeze["durationCaps"]
    if not isinstance(caps, list) or len(caps) != 4:
        raise ValueError("freeze.durationCaps must contain exactly 4 tiers")
    prev_t = Decimal(0)
    prev_c = Decimal(0)
    for idx, pair in enumerate(caps):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"freeze.durationCaps[{idx}] must be a [threshold, cap] pair")
        threshold = _bound_decimal(pair[0], "0.02", "10", f"freeze.durationCaps[{idx}].threshold")
        cap = _bound_decimal(pair[1], "0.015", "0.090", f"freeze.durationCaps[{idx}].cap")
        if cap > threshold or threshold <= prev_t or cap <= prev_c:
            raise ValueError(f"freeze.durationCaps[{idx}] must be strictly increasing with cap <= threshold")
        prev_t, prev_c = threshold, cap

    cancels = rules["cancel"]
    if not isinstance(cancels, list) or not cancels:
        raise ValueError("cancel must be a non-empty list")
    cancel_keys = {"file", "action", "command", "nextAction", "oldSeconds", "newSeconds"}
    for idx, item in enumerate(cancels):
        _require_keys(item, cancel_keys, f"cancel[{idx}]")
        for field in ("file", "action", "command", "nextAction"):
            _require_nonempty_str(item[field], f"cancel[{idx}].{field}")
        old_s = _parse_decimal(item["oldSeconds"], f"cancel[{idx}].oldSeconds")
        new_s = _parse_decimal(item["newSeconds"], f"cancel[{idx}].newSeconds")
        if not (Decimal(0) < new_s < old_s):
            raise ValueError(f"cancel[{idx}] requires 0 < newSeconds < oldSeconds")
        advance = old_s - new_s
        if advance > Decimal("0.05") or advance / old_s > Decimal("0.10"):
            raise ValueError(
                f"cancel[{idx}] advance {advance}s ({advance / old_s:.1%}) exceeds safe envelope (<=0.05s and <=10%)"
            )


def validate_combat_feel_rules(rules):
    _require_keys(rules, {"version", "preset", "camera", "cancel", "freeze", "ai"}, "combat-feel-rules")
    if isinstance(rules["version"], bool) or rules["version"] != 1:
        raise ValueError("combat-feel-rules.version must be 1")
    if not isinstance(rules["preset"], str) or not PRESET_RE.fullmatch(rules["preset"]):
        raise ValueError("combat-feel-rules.preset is invalid")
    _validate_camera_and_ai(rules)
    _validate_freeze_and_cancel(rules)


def _extract_p9_lua_constants(lua_text):
    hold_match = re.search(r"local\s+hold\s*=\s*\{([^}]+)\}", lua_text)
    if not hold_match:
        raise ValueError("p9-hit-response.lua missing hold table")
    hold_body = hold_match.group(1)
    holds = {}
    for tier in P9_TIERS:
        key_pat = r'\["break"\]' if tier == "break" else rf"\b{tier}\b"
        m = re.search(rf"{key_pat}\s*=\s*([0-9]+(?:\.[0-9]+)?)", hold_body)
        if not m:
            raise ValueError(f"p9-hit-response.lua missing hold.{tier}")
        holds[tier] = float(m.group(1))
    gap_m = re.search(r"gate\[target\]\s*=\s*now\s*\+\s*([0-9]+(?:\.[0-9]+)?)", lua_text)
    decay_m = re.search(r"math\.exp\(\s*-\s*([0-9]+(?:\.[0-9]+)?)\s*\*\s*i\s*/\s*4\s*\)", lua_text)
    lateral_m = re.search(r"magnitude\s*\*\s*([0-9]+(?:\.[0-9]+)?)", lua_text)
    if not (gap_m and decay_m and lateral_m):
        raise ValueError("p9-hit-response.lua missing cooldown, decay, or lateralRatio constant")
    return holds, float(gap_m.group(1)), float(decay_m.group(1)), float(lateral_m.group(1))


def validate_p9_impact_consistency(matrix, lua_text):
    _require_keys(matrix, {"version", "layers", "decay", "lateralRatio", "minimumGapMs", "policy"}, "p9-matrix")
    if isinstance(matrix["version"], bool) or matrix["version"] != 9:
        raise ValueError("p9-matrix.version must be 9")
    _require_nonempty_str(matrix["policy"], "p9-matrix.policy")
    decay = _parse_float(matrix["decay"], "p9-matrix.decay")
    lateral = _parse_float(matrix["lateralRatio"], "p9-matrix.lateralRatio")
    min_gap = _parse_float(matrix["minimumGapMs"], "p9-matrix.minimumGapMs")
    if not (0.5 <= decay <= 10.0 and 0.0 < lateral <= 1.0 and 50.0 <= min_gap <= 500.0):
        raise ValueError("p9-matrix global decay/lateralRatio/minimumGapMs outside safe bounds")

    layers = matrix["layers"]
    _require_keys(layers, set(P9_TIERS), "p9-matrix.layers")
    layer_keys = {"hitStopMs", "shakeMs", "amplitude", "flashMs", "gain", "sparks"}
    prev_stop = 0.0
    for tier in P9_TIERS:
        row = layers[tier]
        _require_keys(row, layer_keys, f"p9-matrix.layers.{tier}")
        stop = _parse_float(row["hitStopMs"], f"{tier}.hitStopMs")
        if not (10.0 <= stop <= 80.0) or stop <= prev_stop:
            raise ValueError(f"{tier}.hitStopMs={stop} must be strictly increasing within [10, 80] ms")
        prev_stop = stop
        if not (0.0 < _parse_float(row["shakeMs"], f"{tier}.shakeMs") <= 500.0):
            raise ValueError(f"{tier}.shakeMs out of bounds")
        if not (0.0 < _parse_float(row["amplitude"], f"{tier}.amplitude") <= 1.0):
            raise ValueError(f"{tier}.amplitude out of bounds")
        if not (0.0 < _parse_float(row["flashMs"], f"{tier}.flashMs") <= 500.0):
            raise ValueError(f"{tier}.flashMs out of bounds")
        if not (0.5 <= _parse_float(row["gain"], f"{tier}.gain") <= 3.0):
            raise ValueError(f"{tier}.gain out of bounds")
        sparks = row["sparks"]
        if isinstance(sparks, bool) or not isinstance(sparks, int) or sparks <= 0:
            raise ValueError(f"{tier}.sparks must be a positive integer")

    lua_holds, lua_gap, lua_decay, lua_lateral = _extract_p9_lua_constants(lua_text)
    for tier in P9_TIERS:
        expected_s = layers[tier]["hitStopMs"] / 1000.0
        if abs(lua_holds[tier] - expected_s) > P9_TOLERANCE:
            raise ValueError(f"p9 drift on {tier}: lua={lua_holds[tier]} vs json={expected_s}")
    if abs(lua_gap - min_gap / 1000.0) > P9_TOLERANCE:
        raise ValueError(f"p9 drift on minimumGapMs: lua={lua_gap} vs json={min_gap / 1000.0}")
    if abs(lua_decay - decay) > P9_TOLERANCE:
        raise ValueError(f"p9 drift on decay: lua={lua_decay} vs json={decay}")
    if abs(lua_lateral - lateral) > P9_TOLERANCE:
        raise ValueError(f"p9 drift on lateralRatio: lua={lua_lateral} vs json={lateral}")


def validate_p6_combat_feel_rules(rules):
    expected = {
        "version", "preset", "tailGuardSeconds", "earliestFraction",
        "heavyPerHitPercent", "entryStateIds", "note", "cancelAdvanceByTierSeconds",
    }
    _require_keys(rules, expected, "p6-combat-feel-rules")
    if isinstance(rules["version"], bool) or rules["version"] != 1:
        raise ValueError("p6-combat-feel-rules.version must be 1")
    _require_nonempty_str(rules["preset"], "p6-combat-feel-rules.preset")
    _require_nonempty_str(rules["note"], "p6-combat-feel-rules.note")
    _bound_decimal(rules["tailGuardSeconds"], "0.06", "0.50", "tailGuardSeconds")
    _bound_decimal(rules["earliestFraction"], "0.55", "0.90", "earliestFraction")
    if _parse_decimal(rules["heavyPerHitPercent"], "heavyPerHitPercent") <= 0:
        raise ValueError("heavyPerHitPercent must be positive")
    states = rules["entryStateIds"]
    if not isinstance(states, list) or not states:
        raise ValueError("entryStateIds must be a non-empty list")
    for idx, state_id in enumerate(states):
        _require_nonempty_str(state_id, f"entryStateIds[{idx}]")
    tiers = rules["cancelAdvanceByTierSeconds"]
    _require_keys(tiers, {"Light", "Heavy", "Core", "Ultimate"}, "cancelAdvanceByTierSeconds")
    for tier, val in tiers.items():
        _bound_decimal(val, "0.010", "0.045", f"cancelAdvanceByTierSeconds.{tier}")


def validate_p6_vfx_presets(data):
    _require_keys(data, {"version", "presets", "approvalFormat"}, "p6-vfx-presets")
    if isinstance(data["version"], bool) or data["version"] != 1:
        raise ValueError("p6-vfx-presets.version must be 1")
    _require_nonempty_str(data["approvalFormat"], "p6-vfx-presets.approvalFormat")
    presets = data["presets"]
    allowed_presets = {"ultra-clarity", "esports-144hz", "cinematic-impact"}
    _require_keys(presets, allowed_presets, "p6-vfx-presets.presets")
    preset_keys = {"amount", "lifetime", "interval", "trail", "blur", "linearMip", "highlightKnee"}
    for name, cfg in presets.items():
        _require_keys(cfg, preset_keys, f"presets.{name}")
        if not isinstance(cfg["linearMip"], bool):
            raise ValueError(f"presets.{name}.linearMip must be a boolean")
        for field in ("amount", "lifetime", "interval", "trail"):
            val = _parse_float(cfg[field], f"presets.{name}.{field}")
            if not (0.0 < val <= 5.0):
                raise ValueError(f"presets.{name}.{field}={val} outside (0, 5]")
        for field in ("blur", "highlightKnee"):
            val = _parse_float(cfg[field], f"presets.{name}.{field}")
            if not (0.0 <= val <= 1.0):
                raise ValueError(f"presets.{name}.{field}={val} outside [0, 1]")


def validate_p18_language_catalog(data):
    _require_keys(data, {"version", "locales"}, "p18-language-catalog")
    if isinstance(data["version"], bool) or data["version"] != 1:
        raise ValueError("p18-language-catalog.version must be 1")
    locales = data["locales"]
    if not isinstance(locales, dict) or len(locales) != 16:
        raise ValueError("p18-language-catalog must contain exactly 16 locales")
    for locale, entry in locales.items():
        _require_nonempty_str(locale, "locale")
        _require_keys(entry, {"archive", "font", "items"}, f"locales.{locale}")
        for part in ("archive", "font", "items"):
            item = entry[part]
            _require_keys(item, {"name", "bytes", "sha256"}, f"locales.{locale}.{part}")
            _require_nonempty_str(item["name"], f"locales.{locale}.{part}.name")
            size = item["bytes"]
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise ValueError(f"locales.{locale}.{part}.bytes must be a positive integer")
            digest = item["sha256"]
            if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
                raise ValueError(f"locales.{locale}.{part}.sha256 must be 64 lowercase hex chars")


def validate_hit_freeze_lua(lua_text):
    lua_text.encode("ascii")
    stamp = "function HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)"
    if lua_text.count(stamp) != 1:
        raise ValueError("combat-feel-hit-freeze.lua must define HitFreezeForProjectile_OnUpdate once")
    for token in ("__DURATION_CAPS__", "__SPEED_MIN__", "__COOLDOWN__"):
        if token not in lua_text:
            raise ValueError(f"combat-feel-hit-freeze.lua missing placeholder {token}")
    if not re.search(r"if\s+dt\s*~=\s*dt\s+then\s+dt\s*=\s*0\s+end", lua_text):
        raise ValueError("combat-feel-hit-freeze.lua missing NaN guard for dt")
    if not re.search(r"math\.min\(\s*0\.0[1-9]\d*\s*,\s*math\.max\(\s*0\s*,\s*dt\s*\)\s*\)", lua_text):
        raise ValueError("combat-feel-hit-freeze.lua missing upper-bound step clamp for dt")
    if not re.search(
        r"if\s+elapsed\s*~=\s*elapsed\s+or\s+elapsed\s*==\s*math\.huge\s+or\s+elapsed\s*==\s*-math\.huge\s+then\s+elapsed\s*=\s*0\s+end",
        lua_text,
    ):
        raise ValueError("combat-feel-hit-freeze.lua missing NaN/inf guard for elapsed")
    if not re.search(r"rawSpeed\s*==\s*math\.huge", lua_text) or not re.search(r"duration\s*==\s*math\.huge", lua_text):
        raise ValueError("combat-feel-hit-freeze.lua missing math.huge guard for rawSpeed/duration")
    if not re.search(r"math\.min\(\s*1(?:\.0)?\s*,\s*math\.max\(\s*__SPEED_MIN__\s*,\s*rawSpeed\s*\)\s*\)", lua_text):
        raise ValueError("combat-feel-hit-freeze.lua missing upper-bound clamp for rawSpeed")


class CombatFeelBoundsGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.combat_rules = json.loads((CONFIG_DIR / "combat-feel-rules.json").read_text("utf-8"))
        cls.p9_matrix = json.loads((CONFIG_DIR / "p9-combat-impact-matrix.json").read_text("utf-8"))
        cls.p9_lua = (CONFIG_DIR / "p9-hit-response.lua").read_text("utf-8")
        cls.p6_rules = json.loads((CONFIG_DIR / "p6-combat-feel-rules.json").read_text("utf-8"))
        cls.p6_vfx = json.loads((CONFIG_DIR / "p6-vfx-presets.json").read_text("utf-8"))
        cls.p18_catalog = json.loads((CONFIG_DIR / "p18_language_catalog.json").read_text("utf-8"))
        cls.freeze_lua = (CONFIG_DIR / "combat-feel-hit-freeze.lua").read_text("ascii")

    def test_production_configs_pass_all_gates(self):
        validate_combat_feel_rules(self.combat_rules)
        validate_p9_impact_consistency(self.p9_matrix, self.p9_lua)
        validate_p6_combat_feel_rules(self.p6_rules)
        validate_p6_vfx_presets(self.p6_vfx)
        validate_p18_language_catalog(self.p18_catalog)
        validate_hit_freeze_lua(self.freeze_lua)

    def test_reject_freeze_and_cancel_tamper_payloads(self):
        tamper_cases = [
            ("negative_cooldown", lambda r: r["freeze"].__setitem__("maxRetriggerCooldownSeconds", "-5")),
            ("play_speed_99", lambda r: r["freeze"].__setitem__("minimumPlaySpeed", "99")),
            ("zero_duration_cap", lambda r: r["freeze"]["durationCaps"][0].__setitem__(1, "0")),
            ("negative_duration_cap", lambda r: r["freeze"]["durationCaps"][0].__setitem__(1, "-0.01")),
            ("non_monotonic_caps", lambda r: r["freeze"]["durationCaps"][2].__setitem__(1, "0.020")),
            ("unknown_freeze_key", lambda r: r["freeze"].__setitem__("bypass", True)),
            ("cancel_speedhack_001", lambda r: r["cancel"][0].__setitem__("newSeconds", "0.01")),
            ("cancel_over_10pct", lambda r: r["cancel"][0].update({"oldSeconds": "0.20", "newSeconds": "0.17"})),
            ("cancel_unknown_key", lambda r: r["cancel"][0].__setitem__("extra", "1")),
        ]
        for name, mutate in tamper_cases:
            with self.subTest(case=name):
                bad = copy.deepcopy(self.combat_rules)
                mutate(bad)
                with self.assertRaises(ValueError):
                    validate_combat_feel_rules(bad)

    def test_reject_p9_json_lua_drift_and_bounds_tamper(self):
        drift_cases = [
            ("hitstop_1ms_drift", lambda m: m["layers"]["light"].__setitem__("hitStopMs", 19)),
            ("gap_drift", lambda m: m.__setitem__("minimumGapMs", 156)),
            ("decay_drift", lambda m: m.__setitem__("decay", 3.2)),
            ("lateral_drift", lambda m: m.__setitem__("lateralRatio", 0.37)),
            ("hitstop_negative", lambda m: m["layers"]["light"].__setitem__("hitStopMs", -5)),
            ("unknown_p9_key", lambda m: m.__setitem__("cheat", 1)),
        ]
        for name, mutate in drift_cases:
            with self.subTest(case=name):
                bad = copy.deepcopy(self.p9_matrix)
                mutate(bad)
                with self.assertRaises(ValueError):
                    validate_p9_impact_consistency(bad, self.p9_lua)
        tampered_lua = self.p9_lua.replace("light=0.018", "light=0.019")
        with self.assertRaises(ValueError):
            validate_p9_impact_consistency(self.p9_matrix, tampered_lua)

    def test_reject_p6_p18_and_lua_template_tamper(self):
        bad_p6 = copy.deepcopy(self.p6_rules)
        bad_p6["tailGuardSeconds"] = "0.020"
        with self.assertRaises(ValueError):
            validate_p6_combat_feel_rules(bad_p6)

        bad_p6_tier = copy.deepcopy(self.p6_rules)
        bad_p6_tier["cancelAdvanceByTierSeconds"]["Light"] = "0.090"
        with self.assertRaises(ValueError):
            validate_p6_combat_feel_rules(bad_p6_tier)

        bad_vfx = copy.deepcopy(self.p6_vfx)
        bad_vfx["presets"]["ultra-clarity"]["linearMip"] = "yes"
        with self.assertRaises(ValueError):
            validate_p6_vfx_presets(bad_vfx)

        bad_vfx_neg = copy.deepcopy(self.p6_vfx)
        bad_vfx_neg["presets"]["esports-144hz"]["blur"] = -0.1
        with self.assertRaises(ValueError):
            validate_p6_vfx_presets(bad_vfx_neg)

        bad_p18_sha = copy.deepcopy(self.p18_catalog)
        bad_p18_sha["locales"]["de-DE"]["archive"]["sha256"] = "ABCDEF"
        with self.assertRaises(ValueError):
            validate_p18_language_catalog(bad_p18_sha)

        bad_p18_bytes = copy.deepcopy(self.p18_catalog)
        bad_p18_bytes["locales"]["en-EN"]["font"]["bytes"] = 0
        with self.assertRaises(ValueError):
            validate_p18_language_catalog(bad_p18_bytes)

        for token in (
            "__DURATION_CAPS__",
            "__SPEED_MIN__",
            "__COOLDOWN__",
            "if dt ~= dt then dt = 0 end",
            "math.min(0.05, math.max(0, dt))",
            "if elapsed ~= elapsed or elapsed == math.huge or elapsed == -math.huge then elapsed = 0 end",
            "rawSpeed == math.huge",
            "duration == math.huge",
            "math.min(1, math.max(__SPEED_MIN__, rawSpeed))",
        ):
            with self.subTest(removed=token):
                with self.assertRaises(ValueError):
                    validate_hit_freeze_lua(self.freeze_lua.replace(token, "-- removed"))


if __name__ == "__main__":
    unittest.main()
