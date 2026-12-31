"""【模块职责】提供零外部二进制依赖的 config/ 与 kritika_test/profiles/ 离线全量 Schema 与防篡改门禁。
【上游入口与下游输出】读取 docs/ENGINE_CONFIG_CATALOG.json、8 份 config/ 文件与 41 份 XML 及硬件矩阵，输出 unittest 判定。
【线程模型与不变量】纯只读离线校验，不依赖 JFZR.exe/第三方库，对未知键、重复节点、越界值与 DTD/XXE 严格抛 ValueError。
【安全修改指南】仅维护本单测门禁，不放宽断言；若上游新增配置或收敛 p9 遗留键，同步更新白名单与基线测试并复跑验证。
"""

import json, math, re, unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR, PROFILES_DIR, CATALOG_PATH = ROOT / "config", ROOT / "kritika_test" / "profiles", ROOT / "docs" / "ENGINE_CONFIG_CATALOG.json"

SHA256_RE, RES_RE = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^\s*(\d+)\s*[xX,]\s*(\d+)\s*$")
BOOL_STRINGS, FLAG_STRINGS = frozenset({"true", "false"}), frozenset({"0", "1", "true", "false"})
P18_IDS = frozenset(f"T{i:02d}" for i in range(1, 17))
P18_APIS = frozenset({"d3d9", "vulkan1.2", "vulkan1.3", "gles3.0", "gles3.2", "metal", "metal3"})
P18_VOLUMES = frozenset({"off", "low", "medium", "high"})
OPTION_RANGES = {"ForegroundMaxFrameRate": (15, 360), "BackgroundMaxFrameRate": (1, 240), "RenderingDistance": (100, 5000)}
OPTION_TOGGLES = frozenset({"FXAAEnable", "ShadowRendering", "BlurEffect", "BackGlowEffect", "DofEffect", "DynamicLight", "ClimateEffect", "BillboardRendering", "RefreshRateLock", "TextureSize"})
OPTION_QUALITIES = frozenset({"LightMapQuality", "ObjectQuantity", "EffectPerformance", "StarFilterQuality", "BloomQuality"})
PHYSX_BOUNDS = {"timestepinverse": (15, 240), "interation": (1, 32), "gpuheapsize": (1, 512), "hwpagemax": (1, 4096), "hwconvexmax": (1, 16384)}
LEGACY_FLAGS = frozenset({"useparticlethread", "usethread", "usematerialpreload", "fmodeventpreload"})
P9_LEGACY_KEYS = frozenset({
    ("cache", "animationmeshcachememory"), ("cache", "blendingformatcachememory"), ("cache", "meshformatcachememory"),
    ("cache", "sample2dcachememory"), ("cache", "sample3dcachememory"), ("cache", "skeletonformatcachememory"),
    ("cache", "staticmeshcachememory"), ("effect", "debugging"), ("effect", "useparticlethread"),
    ("preload", "fmodeventpreload"), ("preload", "usematerialpreload"), ("preload", "usethread"), ("shadow", "distance"),
})
EXPECTED_CONFIG_FILES = frozenset({
    "combat-feel-hit-freeze.lua", "combat-feel-rules.json", "p18_language_catalog.json", "p6-combat-feel-rules.json",
    "p6-vfx-presets.json", "p6_preview.hlsl", "p9-combat-impact-matrix.json", "p9-hit-response.lua",
})
TEXT_CONTRACTS = {
    "combat-feel-hit-freeze.lua": ("HitFreezeForProjectile_OnUpdate", "__DURATION_CAPS__", "__SPEED_MIN__", "__COOLDOWN__"),
    "p9-hit-response.lua": ("Impact.confirmed", "presentationHold", "isLocallyVisible", "return Impact"),
    "p6_preview.hlsl": ("PreviewVS", "PreviewPS", "SoftKnee", "SafeUnit"),
}


def require_keys(obj, expected, ctx, optional=frozenset()):
    if not isinstance(obj, dict):
        raise ValueError(f"{ctx}: expected JSON object")
    missing = expected - obj.keys()
    extra = obj.keys() - expected - optional
    if missing or extra:
        raise ValueError(f"{ctx}: key mismatch missing={sorted(missing)} extra={sorted(extra)}")


def parse_finite(val, ctx, lo=None, hi=None, strict_lo=False):
    if isinstance(val, bool):
        raise ValueError(f"{ctx}: boolean is not a valid number")
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{ctx}: invalid float {val!r}") from exc
    bad_lo = lo is not None and (num <= lo if strict_lo else num < lo)
    if not math.isfinite(num) or bad_lo or (hi is not None and num > hi):
        raise ValueError(f"{ctx}: float {val!r} out of range [{lo}, {hi}]")
    return num


def parse_int(val, ctx, lo=None, hi=None):
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise ValueError(f"{ctx}: invalid integer {val!r}")
    if isinstance(val, str) and not re.fullmatch(r"[+-]?\d+", val.strip()):
        raise ValueError(f"{ctx}: invalid integer literal {val!r}")
    num = int(val)
    if (lo is not None and num < lo) or (hi is not None and num > hi):
        raise ValueError(f"{ctx}: integer {num} out of [{lo}, {hi}]")
    return num


def parse_safe_xml(raw: bytes, source: str) -> ET.Element:
    collapsed = raw.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in collapsed or b"<!ENTITY" in collapsed:
        raise ValueError(f"{source}: forbidden DTD/XXE declaration in byte stream")
    parser, stack = expat.ParserCreate(), []

    def reject_dtd(*_args):
        raise ValueError(f"{source}: forbidden DTD/XXE handler triggered")

    def on_start(name, _attrs):
        if not stack:
            stack.append((name, set()))
            return
        parent_path, seen = stack[-1]
        if name in seen:
            raise ValueError(f"{source}: duplicate XML child <{name}> under {parent_path}")
        seen.add(name)
        stack.append((f"{parent_path}/{name}", set()))

    for handler in ("StartDoctypeDeclHandler", "EntityDeclHandler", "UnparsedEntityDeclHandler", "ExternalEntityRefHandler"):
        setattr(parser, handler, reject_dtd)
    parser.StartElementHandler, parser.EndElementHandler = on_start, (lambda _name: stack.pop())
    try:
        parser.Parse(raw, True)
        return ET.fromstring(raw)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise ValueError(f"{source}: malformed XML ({exc})") from exc


def load_catalog(path: Path = CATALOG_PATH) -> dict:
    data = json.loads(path.read_text("utf-8-sig"))
    regs, nonreg, opts = data["registrations"], data["nonregistrar_reader_evidence"], data["option_reader_evidence"]
    if len(regs) != 490 or len(nonreg) != 7 or len(opts) != 28:
        raise ValueError(f"catalog baseline drift: {len(regs)}/{len(nonreg)}/{len(opts)}")
    return {"system": {(r["section"].casefold(), r["key"].casefold()) for r in regs + nonreg}, "options": {k.casefold() for k in opts}}


def validate_physx_value(key: str, raw_val: str, ctx: str):
    kl = key.casefold()
    if kl in PHYSX_BOUNDS:
        parse_int(raw_val, ctx, *PHYSX_BOUNDS[kl])
    elif kl in {"loadstaticobject", "enablevisualization"} and raw_val not in BOOL_STRINGS:
        raise ValueError(f"{ctx}: expected bool string, got {raw_val!r}")
    elif kl not in {"loadstaticobject", "enablevisualization"}:
        parse_finite(raw_val, ctx, lo=0.0)


def validate_system_value(sec: str, key: str, raw_val: str, ctx: str):
    sl, kl = sec.casefold(), key.casefold()
    if sl == "physx":
        validate_physx_value(key, raw_val, ctx)
    elif sl == "cache":
        parse_int(raw_val, ctx, 1, 512 << 20)
    elif sl == "shadow" and kl == "distance":
        parse_finite(raw_val, ctx, lo=1.0, hi=1000.0)
    elif not (raw_val in BOOL_STRINGS or (kl in LEGACY_FLAGS and raw_val in FLAG_STRINGS)):
        parse_finite(raw_val, ctx, lo=0.0)


def validate_option_node(node: ET.Element, catalog: dict, source: str):
    tag, ctx = node.tag, f"{source}:Option/{node.tag}"
    if tag.casefold() not in catalog["options"]:
        raise ValueError(f"{ctx}: unknown Option key")
    dtype, raw_val = node.get("type"), node.get("value")
    if dtype not in {"uint32", "int32", "float", "bool"} or raw_val is None:
        raise ValueError(f"{ctx}: invalid type={dtype!r} or missing value")
    if dtype == "bool":
        if raw_val not in BOOL_STRINGS:
            raise ValueError(f"{ctx}: invalid bool value {raw_val!r}")
        return
    if tag == "Resolution":
        match = RES_RE.fullmatch(raw_val)
        if not match:
            raise ValueError(f"{ctx}: invalid resolution format {raw_val!r}")
        parse_int(match.group(1), ctx, 320, 7680)
        parse_int(match.group(2), ctx, 240, 4320)
        return
    if dtype == "uint32":
        num = parse_int(raw_val, ctx, 0, 0xFFFFFFFF)
    elif dtype == "int32":
        num = parse_int(raw_val, ctx, -0x80000000, 0x7FFFFFFF)
    else:
        num = parse_finite(raw_val, ctx)
    check_option_bounds(tag, num, ctx)


def check_option_bounds(tag: str, num: float, ctx: str):
    if tag in OPTION_RANGES:
        lo, hi = OPTION_RANGES[tag]
        if not lo <= num <= hi:
            raise ValueError(f"{ctx}: value {num} out of [{lo}, {hi}]")
    if tag in OPTION_TOGGLES and num not in (0, 1):
        raise ValueError(f"{ctx}: toggle {num} must be 0 or 1")
    if tag in OPTION_QUALITIES and not 0 <= num <= 4:
        raise ValueError(f"{ctx}: quality {num} out of [0, 4]")


def validate_p18_xml(root: ET.Element, source: str, expected_id: str | None = None):
    ident = root.get("id")
    if root.get("version") != "1" or root.get("targetOnly") != "true" or ident not in P18_IDS:
        raise ValueError(f"{source}: invalid P18RenderPolicy header")
    if (expected_id and ident != expected_id) or not (root.get("label") or "").strip():
        raise ValueError(f"{source}: invalid id or empty label")
    children = {c.tag: c for c in root}
    if set(children) != {"Display", "Render", "Memory", "Goals"}:
        raise ValueError(f"{source}: unexpected P18 children {sorted(children)}")
    for attr in ("caps", "physicsHints"):
        if not [parse_int(v, f"{source}:Display.{attr}", 1, 360) for v in children["Display"].attrib[attr].split(",")]:
            raise ValueError(f"{source}: empty Display.{attr}")
    r, m, g = children["Render"].attrib, children["Memory"].attrib, children["Goals"].attrib
    apis = [a.strip() for a in r["apiPreferences"].split(",") if a.strip()]
    if not apis or not set(apis) <= P18_APIS or r["volume"] not in P18_VOLUMES or g["measured"] not in BOOL_STRINGS:
        raise ValueError(f"{source}: invalid Render/Goals enum")
    lo = parse_int(r["scaleLowPct"], f"{source}:scaleLowPct", 1, 200)
    int_specs = (
        (r, "scaleHighPct", lo, 200), (r, "particles", 1, 1024), (r, "giCascades", 0, 8),
        (r, "mipCut", 0, 4), (m, "targetBytes", 0, 64 << 30), (m, "hostPercent", 0, 100),
        (m, "ownedMotionCacheKiB", 1, 65536),
    )
    for tbl, key, low, high in int_specs:
        parse_int(tbl[key], f"{source}:{key}", low, high)
    parse_finite(g["temperatureC"], f"{source}:temperatureC", 0.0, 120.0)
    parse_finite(g["powerW"], f"{source}:powerW", 0.0, 500.0)


def validate_system_section(system: ET.Element, catalog: dict, source: str, allow_p9_legacy: bool, legacy_seen: set):
    for sub in system:
        for child in sub:
            pair = (sub.tag.casefold(), child.tag.casefold())
            ctx = f"{source}:System/{sub.tag}/{child.tag}"
            if pair not in catalog["system"] and not (allow_p9_legacy and pair in P9_LEGACY_KEYS):
                raise ValueError(f"{ctx}: unknown System key")
            if pair not in catalog["system"]:
                legacy_seen.add(pair)
            raw_val = child.get("value")
            if raw_val is None:
                raise ValueError(f"{ctx}: missing value attribute")
            validate_system_value(sub.tag, child.tag, raw_val, ctx)


def validate_xml_bytes(raw: bytes, source: str, catalog: dict, allow_p9_legacy: bool = False) -> set:
    root, legacy_seen = parse_safe_xml(raw, source), set()
    if root.tag == "P18RenderPolicy":
        validate_p18_xml(root, source, Path(source).stem if source.endswith(".xml") else None)
        return legacy_seen
    if root.tag == "Physx":
        for child in root:
            if ("physx", child.tag.casefold()) not in catalog["system"]:
                raise ValueError(f"{source}:Physx/{child.tag}: unknown Physx key")
            validate_physx_value(child.tag, child.get("value", ""), f"{source}:Physx/{child.tag}")
        return legacy_seen
    if root.tag != "KritikaProfile" or not (root.get("name") or "").strip():
        raise ValueError(f"{source}: unsupported root <{root.tag}> or missing name")
    if "warmupMiB" in root.attrib:
        parse_int(root.attrib["warmupMiB"], f"{source}:warmupMiB", 1, 4096)
    for top in root:
        if top.tag == "Option":
            for opt in top:
                validate_option_node(opt, catalog, source)
        elif top.tag == "System":
            validate_system_section(top, catalog, source, allow_p9_legacy, legacy_seen)
        else:
            raise ValueError(f"{source}: unexpected top-level section <{top.tag}>")
    return legacy_seen


def validate_combat_feel_rules(data: dict, ctx: str):
    require_keys(data, {"version", "preset", "camera", "cancel", "freeze", "ai"}, ctx)
    parse_int(data["version"], f"{ctx}.version", 1, 10)
    if not isinstance(data["preset"], str) or not data["preset"].strip():
        raise ValueError(f"{ctx}.preset: non-empty string required")
    for idx, row in enumerate(data["camera"]):
        require_keys(row, {"maxOriginalAmplitude", "gain", "maxAmplitude", "maxHz"}, f"{ctx}.camera[{idx}]")
        for k, hi in (("maxOriginalAmplitude", None), ("gain", 2.0), ("maxAmplitude", 2.0), ("maxHz", 60.0)):
            parse_finite(row[k], f"{ctx}.camera[{idx}].{k}", 0.0, hi, strict_lo=True)
    for idx, row in enumerate(data["cancel"]):
        require_keys(row, {"file", "action", "command", "nextAction", "oldSeconds", "newSeconds"}, f"{ctx}.cancel[{idx}]")
        old_s = parse_finite(row["oldSeconds"], f"{ctx}.cancel[{idx}].old", 0.0, 10.0, strict_lo=True)
        new_s = parse_finite(row["newSeconds"], f"{ctx}.cancel[{idx}].new", 0.0, old_s, strict_lo=True)
        if old_s - new_s > 0.15:
            raise ValueError(f"{ctx}.cancel[{idx}]: illegal cancel acceleration delta={old_s - new_s:.3f}s")
    frz, ai = data["freeze"], data["ai"]
    require_keys(frz, {"maxRetriggerCooldownSeconds", "durationCaps", "minimumPlaySpeed"}, f"{ctx}.freeze")
    parse_finite(frz["maxRetriggerCooldownSeconds"], f"{ctx}.freeze.cooldown", 0.0, 2.0, strict_lo=True)
    parse_finite(frz["minimumPlaySpeed"], f"{ctx}.freeze.minSpeed", 0.0, 1.0, strict_lo=True)
    if not frz["durationCaps"]:
        raise ValueError(f"{ctx}.freeze.durationCaps: empty")
    for idx, pair in enumerate(frz["durationCaps"]):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"{ctx}.freeze.durationCaps[{idx}]: expected 2-element list")
        parse_finite(pair[0], f"{ctx}.freeze.caps[{idx}][0]", 0.0, strict_lo=True)
        parse_finite(pair[1], f"{ctx}.freeze.caps[{idx}][1]", 0.0, 1.0, strict_lo=True)
    require_keys(ai, {"AI_ACTIONFAILDELAY", "AI_ATTACKINTERVALREDUCERATE", "AI_CLOSE_ACTIONDELAYBONUS", "AI_CLOSE_IDLEACTIONCHANCE"}, f"{ctx}.ai")
    parse_finite(ai["AI_ACTIONFAILDELAY"], f"{ctx}.ai.delay", 0.0, 10.0, strict_lo=True)
    for k in ("AI_ATTACKINTERVALREDUCERATE", "AI_CLOSE_ACTIONDELAYBONUS", "AI_CLOSE_IDLEACTIONCHANCE"):
        for v in ai[k]:
            parse_finite(v, f"{ctx}.ai.{k}", 0.0, 10.0, strict_lo=True)


def validate_p6_combat_feel_rules(data: dict, ctx: str):
    expected = {"version", "preset", "tailGuardSeconds", "earliestFraction", "heavyPerHitPercent", "entryStateIds", "note", "cancelAdvanceByTierSeconds"}
    require_keys(data, expected, ctx)
    parse_int(data["version"], f"{ctx}.version", 1, 10)
    parse_finite(data["tailGuardSeconds"], f"{ctx}.tailGuardSeconds", 0.0, 1.0, strict_lo=True)
    parse_finite(data["earliestFraction"], f"{ctx}.earliestFraction", 0.5, 1.0)
    parse_finite(data["heavyPerHitPercent"], f"{ctx}.heavyPerHitPercent", 1.0, 1000.0)
    tiers = data["cancelAdvanceByTierSeconds"]
    require_keys(tiers, {"Light", "Heavy", "Core", "Ultimate"}, f"{ctx}.cancelAdvanceByTierSeconds")
    for tier, val in tiers.items():
        parse_finite(val, f"{ctx}.cancelAdvance.{tier}", 0.0, 0.10, strict_lo=True)


def validate_p6_vfx_presets(data: dict, ctx: str):
    require_keys(data, {"version", "presets", "approvalFormat"}, ctx)
    parse_int(data["version"], f"{ctx}.version", 1, 10)
    for name, preset in data["presets"].items():
        require_keys(preset, {"amount", "lifetime", "interval", "trail", "blur", "linearMip", "highlightKnee"}, f"{ctx}.{name}")
        for k in ("amount", "lifetime", "interval", "trail", "blur", "highlightKnee"):
            parse_finite(preset[k], f"{ctx}.{name}.{k}", 0.0, 5.0, strict_lo=True)
        if not isinstance(preset["linearMip"], bool):
            raise ValueError(f"{ctx}.{name}.linearMip: expected bool")


def validate_p9_impact_matrix(data: dict, ctx: str):
    require_keys(data, {"version", "layers", "decay", "lateralRatio", "minimumGapMs", "policy"}, ctx)
    parse_int(data["version"], f"{ctx}.version", 1, 100)
    require_keys(data["layers"], {"light", "heavy", "break", "ex"}, f"{ctx}.layers")
    for name, row in data["layers"].items():
        require_keys(row, {"hitStopMs", "shakeMs", "amplitude", "flashMs", "gain", "sparks"}, f"{ctx}.{name}")
        for k, hi in (("hitStopMs", 500), ("shakeMs", 1000), ("flashMs", 1000), ("sparks", 100)):
            parse_int(row[k], f"{ctx}.{name}.{k}", 1, hi)
        for k, hi in (("amplitude", 1.0), ("gain", 5.0)):
            parse_finite(row[k], f"{ctx}.{name}.{k}", 0.0, hi, strict_lo=True)
    parse_finite(data["decay"], f"{ctx}.decay", 0.0, 20.0, strict_lo=True)
    parse_finite(data["lateralRatio"], f"{ctx}.lateralRatio", 0.0, 1.0, strict_lo=True)
    parse_int(data["minimumGapMs"], f"{ctx}.minimumGapMs", 1, 2000)


def validate_p18_language_catalog(data: dict, ctx: str):
    require_keys(data, {"version", "locales"}, ctx)
    parse_int(data["version"], f"{ctx}.version", 1, 10)
    locales = data["locales"]
    if not isinstance(locales, dict) or len(locales) != 16:
        raise ValueError(f"{ctx}.locales: expected exactly 16 locales")
    for loc, entry in locales.items():
        require_keys(entry, {"archive", "font", "items"}, f"{ctx}.{loc}")
        for asset_key, asset in entry.items():
            actx = f"{ctx}.{loc}.{asset_key}"
            require_keys(asset, {"name", "bytes", "sha256"}, actx)
            if not isinstance(asset["name"], str) or not asset["name"].strip():
                raise ValueError(f"{actx}.name: non-empty string required")
            if type(asset["bytes"]) is not int or asset["bytes"] <= 0:
                raise ValueError(f"{actx}.bytes: positive integer required")
            if not isinstance(asset["sha256"], str) or not SHA256_RE.fullmatch(asset["sha256"]):
                raise ValueError(f"{actx}.sha256: expected 64-char lowercase hex")


def validate_hardware_matrix(data: dict, ctx: str):
    if not isinstance(data, dict) or len(data) != 12:
        raise ValueError(f"{ctx}: expected 12 hardware matrix profiles")
    req = {"background", "cacheMiB", "foreground", "renderTarget", "shaders"}
    opt = {"faceBudget", "largeTextureCandidates", "mipDrop", "particleFillBudget", "shaderModel", "warmupMiB"}
    for name, row in data.items():
        require_keys(row, req, f"{ctx}.{name}", optional=opt)
        parse_int(row["foreground"], f"{ctx}.{name}.foreground", 15, 360)
        parse_int(row["background"], f"{ctx}.{name}.background", 1, 240)
        parse_int(row["cacheMiB"], f"{ctx}.{name}.cacheMiB", 16, 4096)
        if not (PROFILES_DIR / "p9" / f"{name}.xml").is_file():
            raise ValueError(f"{ctx}.{name}: missing matching p9 XML profile")


def validate_text_contract(raw: bytes, filename: str):
    if b"\x00" in raw or not raw.strip():
        raise ValueError(f"{filename}: null byte or empty file")
    text = raw.decode("utf-8")
    for marker in TEXT_CONTRACTS[filename]:
        if marker not in text:
            raise ValueError(f"{filename}: missing contract marker {marker!r}")


JSON_VALIDATORS = {
    "combat-feel-rules.json": validate_combat_feel_rules, "p6-combat-feel-rules.json": validate_p6_combat_feel_rules,
    "p6-vfx-presets.json": validate_p6_vfx_presets, "p9-combat-impact-matrix.json": validate_p9_impact_matrix,
    "p18_language_catalog.json": validate_p18_language_catalog,
}


class ConfigSchemaGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()

    def _cfg_json(self, name):
        return json.loads((CONFIG_DIR / name).read_text("utf-8"))

    def _reject_xml(self, raw: bytes, regex: str = "."):
        with self.assertRaisesRegex(ValueError, regex):
            validate_xml_bytes(raw, "tamper.xml", self.catalog)

    def test_inventory_and_full_config_coverage(self):
        actual_cfg = {p.name for p in CONFIG_DIR.iterdir() if p.is_file() and not p.name.endswith(".py")}
        self.assertEqual(actual_cfg, EXPECTED_CONFIG_FILES)
        for name, validator in JSON_VALIDATORS.items():
            validator(self._cfg_json(name), name)
        for name in TEXT_CONTRACTS:
            validate_text_contract((CONFIG_DIR / name).read_bytes(), name)
        validate_hardware_matrix(json.loads((PROFILES_DIR / "p9/hardware-matrix.json").read_text("utf-8")), "p9/hardware-matrix.json")

    def test_all_41_profile_xmls_and_p9_legacy_baseline(self):
        xml_files = sorted(PROFILES_DIR.rglob("*.xml"))
        self.assertEqual(len(xml_files), 41)
        seen_p9_legacy = set()
        for path in xml_files:
            rel, raw = path.relative_to(ROOT).as_posix(), path.read_bytes()
            is_p9 = path.parent.name == "p9" and not path.name.startswith("physx-")
            seen_p9_legacy.update(validate_xml_bytes(raw, rel, self.catalog, allow_p9_legacy=is_p9))
            if is_p9:
                self._reject_xml(raw, "unknown System key")
        self.assertEqual(seen_p9_legacy, P9_LEGACY_KEYS)

    def test_tamper_01_unknown_option_and_system_keys(self):
        self._reject_xml(b'<KritikaProfile name="t"><Option><HackSpeedMultiplier type="float" value="99"/></Option></KritikaProfile>', "unknown Option key")
        self._reject_xml(b'<KritikaProfile name="t"><System><Physx><secretBypass value="1"/></Physx></System></KritikaProfile>', "unknown System key")

    def test_tamper_02_negative_huge_and_nan_fps(self):
        for val in ("-60", "99999", "NaN", "inf"):
            self._reject_xml(f'<KritikaProfile name="t"><Option><ForegroundMaxFrameRate type="float" value="{val}"/></Option></KritikaProfile>'.encode())

    def test_tamper_03_negative_and_huge_resolution(self):
        for val in ("-1920x1080", "99999x99999", "0x0"):
            self._reject_xml(f'<KritikaProfile name="t"><Option><Resolution type="uint32" value="{val}"/></Option></KritikaProfile>'.encode())

    def test_tamper_04_duplicate_conflicting_xml_nodes(self):
        self._reject_xml(b'<KritikaProfile name="t"><Option><ForegroundMaxFrameRate type="float" value="60"/><ForegroundMaxFrameRate type="float" value="999"/></Option></KritikaProfile>', "duplicate XML child")

    def test_tamper_05_malicious_physx_parameters(self):
        for key, val in (("timestepinverse", "99999"), ("interation", "-1")):
            self._reject_xml(f'<Physx><{key} value="{val}"/></Physx>'.encode())

    def test_tamper_06_utf8_xxe_doctype(self):
        self._reject_xml(b'<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Physx><timestepinverse value="60"/></Physx>', "DTD/XXE")

    def test_tamper_07_utf16_xxe_doctype(self):
        xml_str = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Physx><timestepinverse value="60"/></Physx>'
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            self._reject_xml(xml_str.encode(enc), "DTD/XXE")

    def test_tamper_08_zero_and_negative_hit_freeze(self):
        rules = self._cfg_json("combat-feel-rules.json")
        rules["freeze"]["durationCaps"][0] = ["0.045", "0"]
        self.assertRaises(ValueError, validate_combat_feel_rules, rules, "combat-feel-rules.json")
        impact = self._cfg_json("p9-combat-impact-matrix.json")
        impact["layers"]["light"]["hitStopMs"] = -5
        self.assertRaises(ValueError, validate_p9_impact_matrix, impact, "p9-combat-impact-matrix.json")

    def test_tamper_09_illegal_accelerated_cancel_window(self):
        rules = self._cfg_json("combat-feel-rules.json")
        rules["cancel"][0]["newSeconds"] = "0.05"
        self.assertRaisesRegex(ValueError, "cancel acceleration", validate_combat_feel_rules, rules, "combat-feel-rules.json")
        p6 = self._cfg_json("p6-combat-feel-rules.json")
        p6["cancelAdvanceByTierSeconds"]["Light"] = "0.450"
        self.assertRaises(ValueError, validate_p6_combat_feel_rules, p6, "p6-combat-feel-rules.json")

    def test_tamper_10_illegal_json_top_level_key_and_bad_sha256(self):
        rules = self._cfg_json("combat-feel-rules.json")
        rules["cheatOverride"] = True
        self.assertRaisesRegex(ValueError, "key mismatch", validate_combat_feel_rules, rules, "combat-feel-rules.json")
        lang = self._cfg_json("p18_language_catalog.json")
        lang["locales"]["en-EN"]["archive"]["sha256"] = "INVALID_SHA256"
        self.assertRaisesRegex(ValueError, "64-char lowercase hex", validate_p18_language_catalog, lang, "p18_language_catalog.json")


if __name__ == "__main__":
    unittest.main()
