"""【模块职责】建立覆盖 41 份硬件档位 XML 的分级 PhysX 安全包络与防篡改门禁单测。
【上游入口与下游输出】读取 kritika_test/profiles 下全部 XML 与负向篡改样本，输出 unittest 断言结果。
【线程模型与不变量】只读校验且不改动任何既有 XML 或工具；核心档位锁定 [60, 120] Hz，越界档位必须显式入白名单。
【安全修改指南】运行 python3 -m unittest config/test_l171_physx_envelope.py 复核；新增越界档位须同步审计白名单。
"""

from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

try:
    from config.test_l171_xml_guard import parse_safe_xml_file
except ModuleNotFoundError:
    from test_l171_xml_guard import parse_safe_xml_file

ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / "kritika_test" / "profiles"

MIB = 1024 * 1024
VALID_STEPS = frozenset({30, 45, 60, 90, 120, 144, 240})
CORE_STEPS = frozenset({60, 90, 120})
VALID_REFRESH_RATES = frozenset({30, 45, 60, 90, 120, 144, 240})

ITERATION_MAP = {
    30: frozenset({8}),
    45: frozenset({8}),
    60: frozenset({8, 10}),
    90: frozenset({10}),
    120: frozenset({8, 10, 12}),
    144: frozenset({12}),
    240: frozenset({16}),
}
P9_ITERATION_MAP = dict(ITERATION_MAP)
P9_ITERATION_MAP[120] = frozenset({10, 12})

MAX_GPU_HEAP_SIZE = 64
MAX_HW_PAGE_MAX = 512
MAX_HW_CONVEX_MAX = 4096
ROOT_P6_CACHE_LIMIT_MIB = 256
P9_CACHE_LIMIT_MIB = 512
MIN_ENTRY_CACHE_BYTES = 4 * MIB
MAX_ENTRY_CACHE_BYTES = 128 * MIB
P18_VRR_HEADROOM_HZ = 3

OUT_OF_BAND_WHITELIST = {
    "p9/potato-512mb-720p-30fps.xml": (30,),
    "p9/ultrabook-igpu-cool-45fps.xml": (45,),
    "p9/ultrabook-intel-cool-45fps.xml": (45,),
    "p9/desktop-gpu-balanced-144hz.xml": (144,),
    "p9/desktop-gpu-max-144hz.xml": (144,),
    "p9/desktop-high-144hz.xml": (144,),
    "p9/desktop-ultra-240hz.xml": (240,),
    "p9/physx-30.xml": (30,),
    "p9/physx-45.xml": (45,),
    "p9/physx-144.xml": (144,),
    "p9/physx-240.xml": (240,),
    "p18/T01.xml": (30,),
    "p18/T03.xml": (45,),
    "p18/T16.xml": (60, 120, 240),
}


def profile_tier(rel_path):
    parts = rel_path.split("/")
    if len(parts) == 1:
        return "root"
    return parts[0]


def parse_int(raw, label, rel_path, errors):
    if raw is None:
        errors.append(f"{rel_path}: missing {label}")
        return None
    try:
        return int(raw.strip())
    except ValueError:
        errors.append(f"{rel_path}: non-integer {label}={raw!r}")
        return None


def parse_csv_ints(raw, label, rel_path, errors):
    if not raw or not raw.strip():
        errors.append(f"{rel_path}: missing or empty {label}")
        return []
    values = []
    for token in raw.split(","):
        parsed = parse_int(token, label, rel_path, errors)
        if parsed is not None:
            values.append(parsed)
    return values


def check_step_envelope(rel_path, tier, steps, whitelist, errors):
    for step in steps:
        if step not in VALID_STEPS:
            errors.append(
                f"{rel_path}: step={step} outside valid set {sorted(VALID_STEPS)}"
            )
    if tier in ("root", "p6"):
        bad = [s for s in steps if s not in CORE_STEPS]
        if bad:
            errors.append(
                f"{rel_path}: tier={tier} steps={bad} outside core {sorted(CORE_STEPS)}"
            )
        return
    out_of_band = [s for s in steps if s not in CORE_STEPS]
    if not out_of_band:
        return
    approved = whitelist.get(rel_path)
    if approved is None:
        errors.append(
            f"{rel_path}: unapproved out-of-band steps={out_of_band}; "
            f"core is {sorted(CORE_STEPS)}"
        )
        return
    if tuple(steps) != tuple(approved):
        errors.append(
            f"{rel_path}: steps={tuple(steps)} != whitelisted {tuple(approved)}"
        )


def check_physx_hw_limits(rel_path, physx_map, errors):
    bounds = (
        ("gpuheapsize", "gpuHeapSize", MAX_GPU_HEAP_SIZE),
        ("hwpagemax", "hwPageMax", MAX_HW_PAGE_MAX),
        ("hwconvexmax", "hwConvexMax", MAX_HW_CONVEX_MAX),
    )
    for key, label, upper in bounds:
        if key not in physx_map:
            continue
        val = parse_int(physx_map[key], f"Physx/{label}", rel_path, errors)
        if val is not None and not (1 <= val <= upper):
            errors.append(f"{rel_path}: Physx/{label}={val} outside [1, {upper}]")
    if "enablevisualization" in physx_map and physx_map["enablevisualization"] != "false":
        errors.append(
            f"{rel_path}: Physx/enablevisualization={physx_map['enablevisualization']!r} != 'false'"
        )
    if "loadstaticobject" in physx_map and physx_map["loadstaticobject"] != "true":
        errors.append(
            f"{rel_path}: Physx/loadstaticobject={physx_map['loadstaticobject']!r} != 'true'"
        )


def check_physx_section(rel_path, tier, physx_el, whitelist, errors):
    if physx_el is None:
        errors.append(f"{rel_path}: missing Physx element")
        return
    physx_map = {}
    for child in physx_el:
        key = child.tag.casefold()
        if key in physx_map:
            errors.append(f"{rel_path}: duplicate Physx child <{child.tag}>")
            continue
        physx_map[key] = child.get("value")
    step = parse_int(physx_map.get("timestepinverse"), "Physx/timestepinverse", rel_path, errors)
    iters = parse_int(physx_map.get("interation"), "Physx/interation", rel_path, errors)
    if step is not None:
        check_step_envelope(rel_path, tier, [step], whitelist, errors)
    if step is not None and iters is not None:
        mapping = P9_ITERATION_MAP if tier == "p9" else ITERATION_MAP
        allowed = mapping.get(step)
        if allowed is not None and iters not in allowed:
            errors.append(
                f"{rel_path}: interation={iters} invalid for step={step} "
                f"(allowed {sorted(allowed)})"
            )
        if iters <= 0:
            errors.append(f"{rel_path}: interation={iters} must be > 0")
    check_physx_hw_limits(rel_path, physx_map, errors)


def check_cache_section(rel_path, tier, cache_el, errors):
    if cache_el is None:
        errors.append(f"{rel_path}: missing System/Cache element")
        return
    total_bytes = 0
    for child in cache_el:
        val = parse_int(child.get("value"), f"Cache/{child.tag}", rel_path, errors)
        if val is None:
            continue
        if not (MIN_ENTRY_CACHE_BYTES <= val <= MAX_ENTRY_CACHE_BYTES) or val % MIB != 0:
            errors.append(
                f"{rel_path}: Cache/{child.tag}={val} outside [4 MiB, 128 MiB] MiB-aligned"
            )
        total_bytes += val
    limit_mib = ROOT_P6_CACHE_LIMIT_MIB if tier in ("root", "p6") else P9_CACHE_LIMIT_MIB
    total_mib = total_bytes / MIB
    if total_bytes > limit_mib * MIB:
        errors.append(
            f"{rel_path}: total cache={total_mib:.1f} MiB exceeds {limit_mib} MiB limit"
        )


def check_option_rates(rel_path, option_el, errors):
    if option_el is None:
        errors.append(f"{rel_path}: missing Option element")
        return
    fg_node = option_el.find("ForegroundMaxFrameRate")
    bg_node = option_el.find("BackgroundMaxFrameRate")
    fg = parse_int(
        fg_node.get("value") if fg_node is not None else None,
        "Option/ForegroundMaxFrameRate",
        rel_path,
        errors,
    )
    bg = parse_int(
        bg_node.get("value") if bg_node is not None else None,
        "Option/BackgroundMaxFrameRate",
        rel_path,
        errors,
    )
    if fg is not None and fg not in VALID_REFRESH_RATES:
        errors.append(
            f"{rel_path}: ForegroundMaxFrameRate={fg} outside {sorted(VALID_REFRESH_RATES)}"
        )
    if fg is not None and bg is not None and (bg <= 0 or bg > fg):
        errors.append(
            f"{rel_path}: BackgroundMaxFrameRate={bg} must be in [1, {fg}]"
        )


def check_p18_policy(rel_path, root, whitelist, errors):
    stem = Path(rel_path).stem
    if root.get("id") != stem:
        errors.append(f"{rel_path}: id={root.get('id')!r} != {stem!r}")
    display = root.find("Display")
    render = root.find("Render")
    if display is None or render is None:
        errors.append(f"{rel_path}: missing Display or Render element")
        return
    caps = parse_csv_ints(display.get("caps"), "Display/caps", rel_path, errors)
    hints = parse_csv_ints(display.get("physicsHints"), "Display/physicsHints", rel_path, errors)
    if hints:
        check_step_envelope(rel_path, "p18", hints, whitelist, errors)
    if caps and hints and max(hints) > max(caps) + P18_VRR_HEADROOM_HZ:
        errors.append(
            f"{rel_path}: max(physicsHints)={max(hints)} exceeds "
            f"max(caps)={max(caps)} + {P18_VRR_HEADROOM_HZ}"
        )
    low = parse_int(render.get("scaleLowPct"), "Render/scaleLowPct", rel_path, errors)
    high = parse_int(render.get("scaleHighPct"), "Render/scaleHighPct", rel_path, errors)
    if low is not None and high is not None and not (0 < low <= high <= 100):
        errors.append(
            f"{rel_path}: scaleLowPct={low}, scaleHighPct={high} violates 0 < low <= high <= 100"
        )
    mip = parse_int(render.get("mipCut"), "Render/mipCut", rel_path, errors)
    if mip is not None and not (0 <= mip <= 2):
        errors.append(f"{rel_path}: mipCut={mip} outside [0, 2]")


def validate_profile_xml(rel_path, root, whitelist=OUT_OF_BAND_WHITELIST):
    errors = []
    tier = profile_tier(rel_path)
    if root.tag == "KritikaProfile":
        stem = Path(rel_path).stem
        if root.get("name") != stem:
            errors.append(f"{rel_path}: name={root.get('name')!r} != {stem!r}")
        system = root.find("System")
        if system is None:
            errors.append(f"{rel_path}: missing System element")
        else:
            check_physx_section(rel_path, tier, system.find("Physx"), whitelist, errors)
            check_cache_section(rel_path, tier, system.find("Cache"), errors)
        check_option_rates(rel_path, root.find("Option"), errors)
        return errors
    if root.tag == "Physx":
        check_physx_section(rel_path, tier, root, whitelist, errors)
        return errors
    if root.tag == "P18RenderPolicy":
        check_p18_policy(rel_path, root, whitelist, errors)
        return errors
    errors.append(f"{rel_path}: unexpected root tag {root.tag!r}")
    return errors


def audit_profiles_dir(profiles_dir, whitelist=OUT_OF_BAND_WHITELIST):
    xml_paths = sorted(profiles_dir.rglob("*.xml"))
    violations = []
    tier_counts = {"root": 0, "p6": 0, "p9": 0, "p18": 0}
    out_of_band_files = set()
    for path in xml_paths:
        rel = path.relative_to(profiles_dir).as_posix()
        tier = profile_tier(rel)
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        try:
            root = parse_safe_xml_file(path, rel)
        except ValueError as exc:
            violations.append(str(exc))
            continue
        violations.extend(validate_profile_xml(rel, root, whitelist))
        if rel in whitelist:
            out_of_band_files.add(rel)
    return len(xml_paths), tier_counts, out_of_band_files, violations


def clone_xml(rel_path):
    return parse_safe_xml_file(PROFILES_DIR / rel_path, rel_path)


class PhysxEnvelopeGateTest(unittest.TestCase):
    def test_all_41_shipped_profiles_pass_tiered_envelope(self):
        total, counts, out_of_band, violations = audit_profiles_dir(PROFILES_DIR)
        self.assertEqual(total, 41)
        self.assertEqual(counts, {"root": 3, "p6": 4, "p9": 18, "p18": 16})
        self.assertEqual(out_of_band, set(OUT_OF_BAND_WHITELIST))
        self.assertEqual(violations, [], "\n".join(violations))

    def test_tampered_timestepinverse_is_rejected(self):
        for bad_step in (10, 15, 0, -60, 999, 99999):
            with self.subTest(step=bad_step):
                root = clone_xml("p6/handheld-60hz-eco.xml")
                root.find("System/Physx/timestepinverse").set("value", str(bad_step))
                errors = validate_profile_xml("p6/handheld-60hz-eco.xml", root)
                self.assertTrue(errors, f"expected failure for timestepinverse={bad_step}")
                self.assertTrue(any("outside valid set" in msg for msg in errors))
        standalone = clone_xml("p9/physx-60.xml")
        standalone.find("timestepinverse").set("value", "99999")
        errors = validate_profile_xml("p9/physx-60.xml", standalone)
        self.assertTrue(any("outside valid set" in msg for msg in errors))

    def test_tampered_interation_is_rejected(self):
        for bad_iter in (0, -1, 4, 32):
            with self.subTest(interation=bad_iter):
                root = clone_xml("p9/desktop-ultra-240hz.xml")
                root.find("System/Physx/interation").set("value", str(bad_iter))
                errors = validate_profile_xml("p9/desktop-ultra-240hz.xml", root)
                self.assertTrue(errors, f"expected failure for interation={bad_iter}")
                self.assertTrue(any("interation=" in msg for msg in errors))
        mismatched = clone_xml("p9/desktop-ultra-240hz.xml")
        mismatched.find("System/Physx/interation").set("value", "8")
        errors = validate_profile_xml("p9/desktop-ultra-240hz.xml", mismatched)
        self.assertTrue(any("invalid for step=240" in msg for msg in errors))

    def test_unapproved_out_of_band_240hz_profile_is_rejected(self):
        p9_new = clone_xml("p9/desktop-ultra-240hz.xml")
        p9_new.set("name", "unapproved-240hz")
        p9_errors = validate_profile_xml("p9/unapproved-240hz.xml", p9_new)
        self.assertTrue(any("unapproved out-of-band" in msg for msg in p9_errors))

        p6_new = clone_xml("p6/esports-240hz-lowlatency.xml")
        p6_new.set("name", "unapproved-p6-240hz")
        p6_new.find("System/Physx/timestepinverse").set("value", "240")
        p6_new.find("System/Physx/interation").set("value", "16")
        p6_errors = validate_profile_xml("p6/unapproved-p6-240hz.xml", p6_new)
        self.assertTrue(any("outside core" in msg for msg in p6_errors))

        p18_new = clone_xml("p18/T16.xml")
        p18_new.set("id", "T99")
        p18_errors = validate_profile_xml("p18/T99.xml", p18_new)
        self.assertTrue(any("unapproved out-of-band" in msg for msg in p18_errors))

    def test_hardware_and_cache_overrun_are_rejected(self):
        for tag, value in (
            ("gpuHeapSize", "128"),
            ("hwPageMax", "1024"),
            ("hwConvexMax", "8192"),
            ("enablevisualization", "true"),
            ("loadstaticobject", "false"),
        ):
            with self.subTest(tag=tag, value=value):
                root = clone_xml("balanced-144hz.xml")
                root.find("System/Physx/" + tag).set("value", value)
                errors = validate_profile_xml("balanced-144hz.xml", root)
                self.assertTrue(errors, f"expected failure for Physx/{tag}={value}")

        p6_cache = clone_xml("p6/flagship-144hz-rtx.xml")
        p6_cache.find("System/Cache/SharedTextureCacheMemory").set("value", str(128 * MIB))
        p6_cache.find("System/Cache/AnimationFormatCacheMemory").set("value", str(96 * MIB))
        self.assertTrue(
            any("256 MiB" in msg for msg in validate_profile_xml("p6/flagship-144hz-rtx.xml", p6_cache))
        )

        p9_cache = clone_xml("p9/desktop-ultra-240hz.xml")
        p9_cache.find("System/Cache/SharedTextureCacheMemory").set("value", str(128 * MIB))
        self.assertTrue(
            any("512 MiB" in msg for msg in validate_profile_xml("p9/desktop-ultra-240hz.xml", p9_cache))
        )

    def test_cross_profile_consistency_violations_are_rejected(self):
        bad_bg = clone_xml("p9/ultrabook-intel-60fps.xml")
        bad_bg.find("Option/BackgroundMaxFrameRate").set("value", "144")
        bg_errors = validate_profile_xml("p9/ultrabook-intel-60fps.xml", bad_bg)
        self.assertTrue(any("BackgroundMaxFrameRate=144" in msg for msg in bg_errors))

        bad_fg = clone_xml("p9/ultrabook-intel-60fps.xml")
        bad_fg.find("Option/ForegroundMaxFrameRate").set("value", "75")
        fg_errors = validate_profile_xml("p9/ultrabook-intel-60fps.xml", bad_fg)
        self.assertTrue(any("ForegroundMaxFrameRate=75" in msg for msg in fg_errors))

        bad_hints = clone_xml("p18/T01.xml")
        bad_hints.find("Display").set("physicsHints", "120")
        hint_errors = validate_profile_xml("p18/T01.xml", bad_hints)
        self.assertTrue(any("max(physicsHints)=120" in msg for msg in hint_errors))

        bad_scale = clone_xml("p18/T04.xml")
        bad_scale.find("Render").set("scaleLowPct", "90")
        bad_scale.find("Render").set("scaleHighPct", "60")
        scale_errors = validate_profile_xml("p18/T04.xml", bad_scale)
        self.assertTrue(any("scaleLowPct=90" in msg for msg in scale_errors))

        bad_mip = clone_xml("p18/T04.xml")
        bad_mip.find("Render").set("mipCut", "3")
        mip_errors = validate_profile_xml("p18/T04.xml", bad_mip)
        self.assertTrue(any("mipCut=3" in msg for msg in mip_errors))

    def test_directory_audit_catches_injected_tampered_file(self):
        with tempfile.TemporaryDirectory(prefix="l171-physx-") as tmp:
            root_dir = Path(tmp)
            p9_dir = root_dir / "p9"
            p9_dir.mkdir(parents=True)
            tampered = clone_xml("p9/desktop-ultra-240hz.xml")
            tampered.set("name", "rogue-240hz")
            ET.ElementTree(tampered).write(p9_dir / "rogue-240hz.xml", encoding="utf-8")
            total, _, _, violations = audit_profiles_dir(root_dir)
            self.assertEqual(total, 1)
            self.assertTrue(any("unapproved out-of-band" in msg for msg in violations))

    def test_duplicate_timestepinverse_and_mixed_case_hw_keys_rejected(self):
        dup_root = clone_xml("p9/physx-60.xml")
        ET.SubElement(dup_root, "TimeStepInverse", value="99999")
        self.assertTrue(any("duplicate Physx child" in m for m in validate_profile_xml("p9/physx-60.xml", dup_root)))
        cases = (
            ("gpuHeapSize", "GPUHEAPSIZE", "128"), ("hwPageMax", "HwPageMax", "1024"),
            ("hwConvexMax", "HWCONVEXMAX", "8192"), ("enablevisualization", "EnableVisualization", "true"),
            ("loadstaticobject", "LoadStaticObject", "false"),
        )
        for old_tag, mixed_tag, bad_val in cases:
            with self.subTest(tag=mixed_tag):
                root = clone_xml("balanced-144hz.xml")
                node = root.find("System/Physx/" + old_tag)
                node.tag, node.attrib["value"] = mixed_tag, bad_val
                self.assertTrue(validate_profile_xml("balanced-144hz.xml", root))

    def test_directory_audit_blocks_xxe_and_casefold_duplicate_xml(self):
        xxe = '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><Physx><timestepinverse value="60"/></Physx>'
        dup = b'<Physx><timestepinverse value="99999"/><TimeStepInverse value="60"/><interation value="10"/></Physx>'
        with tempfile.TemporaryDirectory(prefix="l171-physx-sec-") as tmp:
            p9_dir = Path(tmp) / "p9"
            p9_dir.mkdir(parents=True)
            for name, payload in (("xxe-utf8.xml", xxe.encode("utf-8")), ("xxe-utf16.xml", xxe.encode("utf-16")), ("dup-step.xml", dup)):
                (p9_dir / name).write_bytes(payload)
            total, _, _, violations = audit_profiles_dir(Path(tmp))
            self.assertEqual((total, len(violations)), (3, 3))
            self.assertTrue(any("DTD/XXE" in m for m in violations) and any("duplicate XML child" in m for m in violations))


if __name__ == "__main__":
    unittest.main()
