"""【职责】校验 p9 12 份档位 XML、hardware-matrix.json 与 6 份 physx-*.xml 的跨文件一致性及扩展键受控契约。
【上游】读取 kritika_test/profiles/p9/ 下全部配置与 docs/ENGINE_CONFIG_CATALOG.json 引擎配置目录。
【不变量】纯只读离线校验，不改动任何档位与引擎目录；离线校验不替代 Windows 实机 JFZR.exe 运行验证。
【复核】在仓库根目录运行 `python3 -m unittest config/test_l171_p9_profile_parity.py -v`。
"""

import json
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from config.test_l171_xml_guard import parse_safe_xml, parse_safe_xml_file
except ModuleNotFoundError:
    from test_l171_xml_guard import parse_safe_xml, parse_safe_xml_file

ROOT = Path(__file__).resolve().parents[1]
P9_DIR = ROOT / "kritika_test" / "profiles" / "p9"
CATALOG_PATH = ROOT / "docs" / "ENGINE_CONFIG_CATALOG.json"
MATRIX_PATH = P9_DIR / "hardware-matrix.json"

MIB_BYTES = 1048576
EXPECTED_XML_DECLARATION = '<?xml version="1.0" encoding="utf-8"?>'
EXPECTED_CACHE_KEY_COUNT = 11
EXPECTED_PHYSX_ITERATIONS = {30: 8, 45: 8, 60: 10, 120: 10, 144: 12, 240: 16}

# 提交 9872c3e 引入的 13 个未在 docs/ENGINE_CONFIG_CATALOG.json 登记的 <System> 扩展键。
# 注意：后续更新 docs/ENGINE_CONFIG_CATALOG.json 时，需逐项核验其在 JFZR.exe 中的原生读取器地址（native_reader_vas）；
# 完成登记后应从本受控清单移除，且禁止在未审情况下新增第 14 个未知键。
KNOWN_P9_UNREGISTERED_SYSTEM_KEYS = frozenset(
    {
        "Cache.AnimationMeshCacheMemory",
        "Cache.BlendingFormatCacheMemory",
        "Cache.MeshFormatCacheMemory",
        "Cache.Sample2DCacheMemory",
        "Cache.Sample3DCacheMemory",
        "Cache.SkeletonFormatCacheMemory",
        "Cache.StaticMeshCacheMemory",
        "Effect.Debugging",
        "Effect.UseParticleThread",
        "preload.FmodEventPreload",
        "preload.UseMaterialPreload",
        "preload.UseThread",
        "shadow.distance",
    }
)

# 已在 ENGINE_CONFIG_CATALOG.json 登记但标记为 profile_writable=false 的受控键清单（1 个 System + 8 个 Option）。
KNOWN_P9_NONWRITABLE_SYSTEM_KEYS = frozenset({"dev.useSendBackgroundThread"})
KNOWN_P9_NONWRITABLE_OPTION_KEYS = frozenset(
    {
        "BackGlowEffect",
        "BillboardRendering",
        "ClimateEffect",
        "DofEffect",
        "DynamicLight",
        "EnableOffScreenEffect",
        "LightMapQuality",
        "TextureSize",
    }
)


def load_catalog_indices():
    """加载引擎配置目录并构建 System 登记表与 Option 读取证据索引。"""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8-sig"))
    system_index = {}
    for entry in catalog["registrations"]:
        key = (entry["section"].casefold(), entry["key"].casefold())
        system_index[key] = entry
    for entry in catalog["nonregistrar_reader_evidence"]:
        key = (entry["section"].casefold(), entry["key"].casefold())
        system_index[key] = entry
    return system_index, catalog["option_reader_evidence"]


def list_profile_xml_paths():
    """列出 p9 目录下 12 份硬件档位 XML（排除 physx-*.xml）。"""
    return sorted(p for p in P9_DIR.glob("*.xml") if not p.name.startswith("physx-"))


def first_line(path):
    """读取文件首行（不含换行符）。"""
    text = path.read_text(encoding="utf-8")
    return text.splitlines()[0] if text else ""


def extract_profile_budget(root):
    """从档位 XML 根节点提取前后台限帧、11 键缓存精确 MiB 及 warmupMiB。"""
    cache_nodes = list(root.find("System/Cache"))
    total_bytes = sum(int(node.attrib["value"]) for node in cache_nodes)
    if total_bytes % MIB_BYTES != 0:
        raise ValueError(f"cache total bytes not aligned to MiB: {total_bytes}")
    foreground = int(root.find("Option/ForegroundMaxFrameRate").attrib["value"])
    background = int(root.find("Option/BackgroundMaxFrameRate").attrib["value"])
    warmup_mib = int(root.attrib["warmupMiB"])
    return {
        "cache_key_count": len(cache_nodes),
        "cacheMiB": total_bytes // MIB_BYTES,
        "foreground": foreground,
        "background": background,
        "warmupMiB": warmup_mib,
    }


def iter_system_entries(root):
    """展开 <System> 下两层节点为 (section_tag, key_tag) 二元组。"""
    for section in root.find("System"):
        for item in section:
            yield section.tag, item.tag


def audit_profile_keys(root, system_index, option_evidence):
    """审计单份档位 XML 中的未注册 System 键、不可写键及未知 Option 键。"""
    unregistered_sys = set()
    nonwritable_sys = set()
    for section_tag, key_tag in iter_system_entries(root):
        entry = system_index.get((section_tag.casefold(), key_tag.casefold()))
        label = f"{section_tag}.{key_tag}"
        if entry is None:
            unregistered_sys.add(label)
            continue
        if not entry.get("profile_writable", True):
            nonwritable_sys.add(label)
    unknown_opt = set()
    nonwritable_opt = set()
    for item in root.find("Option"):
        entry = option_evidence.get(item.tag)
        if entry is None:
            unknown_opt.add(item.tag)
            continue
        if not entry.get("profile_writable", False):
            nonwritable_opt.add(item.tag)
    return unregistered_sys, nonwritable_sys, unknown_opt, nonwritable_opt


class TestP9ProfileParity(unittest.TestCase):
    """验证 p9 12 份档位 XML、hardware-matrix.json 与 6 份 physx-*.xml 的契约一致性。"""

    def test_hardware_matrix_matches_all_12_profile_xmls(self):
        matrix = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
        xml_paths = list_profile_xml_paths()
        self.assertEqual(len(xml_paths), 12)
        self.assertEqual(set(matrix.keys()), {p.stem for p in xml_paths})
        for path in xml_paths:
            with self.subTest(profile=path.stem):
                self.assertEqual(first_line(path), EXPECTED_XML_DECLARATION)
                root = parse_safe_xml_file(path, path.name)
                self.assertEqual(root.attrib.get("name"), path.stem)
                budget = extract_profile_budget(root)
                self.assertEqual(budget["cache_key_count"], EXPECTED_CACHE_KEY_COUNT)
                entry = matrix[path.stem]
                self.assertIn("warmupMiB", entry, f"{path.stem} 缺少 warmupMiB")
                for field in ("foreground", "background", "cacheMiB", "warmupMiB"):
                    self.assertEqual(entry[field], budget[field], f"{path.stem}.{field} 漂移")

    def test_physx_xmls_use_standard_utf8_declaration_and_valid_steps(self):
        physx_paths = sorted(P9_DIR.glob("physx-*.xml"))
        expected_names = {f"physx-{hz}.xml" for hz in EXPECTED_PHYSX_ITERATIONS}
        self.assertEqual({p.name for p in physx_paths}, expected_names)
        for hz, expected_iter in sorted(EXPECTED_PHYSX_ITERATIONS.items()):
            path = P9_DIR / f"physx-{hz}.xml"
            with self.subTest(file=path.name):
                header = first_line(path)
                self.assertEqual(
                    header,
                    EXPECTED_XML_DECLARATION,
                    f"{path.name} 编码声明回归为 {header!r}；若重跑了 tools/p9_profile_builder.py，"
                    "请在写锁释放后同步修复 tools/p9_profile_builder.py:L214 的 encoding='utf8'。",
                )
                root = parse_safe_xml_file(path, path.name)
                self.assertEqual(root.tag, "Physx")
                self.assertEqual(int(root.find("timestepinverse").attrib["value"]), hz)
                self.assertEqual(int(root.find("interation").attrib["value"]), expected_iter)

    def test_p9_extension_and_nonwritable_keys_are_strictly_bounded(self):
        system_index, option_evidence = load_catalog_indices()
        self.assertEqual(len(KNOWN_P9_UNREGISTERED_SYSTEM_KEYS), 13)
        self.assertEqual(len(KNOWN_P9_NONWRITABLE_SYSTEM_KEYS), 1)
        self.assertEqual(len(KNOWN_P9_NONWRITABLE_OPTION_KEYS), 8)
        for path in list_profile_xml_paths():
            with self.subTest(profile=path.stem):
                root = parse_safe_xml_file(path, path.name)
                unreg_sys, nonw_sys, unknown_opt, nonw_opt = audit_profile_keys(
                    root, system_index, option_evidence
                )
                unexpected_sys = unreg_sys - KNOWN_P9_UNREGISTERED_SYSTEM_KEYS
                self.assertEqual(
                    unexpected_sys,
                    set(),
                    f"{path.stem} 引入了未受控的未知 <System> 键: {sorted(unexpected_sys)}",
                )
                self.assertEqual(unreg_sys, KNOWN_P9_UNREGISTERED_SYSTEM_KEYS)
                self.assertEqual(nonw_sys, KNOWN_P9_NONWRITABLE_SYSTEM_KEYS)
                self.assertEqual(unknown_opt, set())
                self.assertEqual(nonw_opt, KNOWN_P9_NONWRITABLE_OPTION_KEYS)

    def test_audit_rejects_14th_unregistered_system_key(self):
        system_index, option_evidence = load_catalog_indices()
        sample = parse_safe_xml_file(P9_DIR / "desktop-ultra-240hz.xml", "desktop-ultra-240hz.xml")
        extra_sec = ET.SubElement(sample.find("System"), "Experimental")
        ET.SubElement(extra_sec, "UndocumentedFlag", value="1")
        unreg_sys, _, _, _ = audit_profile_keys(sample, system_index, option_evidence)
        unexpected = unreg_sys - KNOWN_P9_UNREGISTERED_SYSTEM_KEYS
        self.assertEqual(unexpected, {"Experimental.UndocumentedFlag"})

    def test_p9_xml_loader_rejects_xxe_and_casefold_duplicates(self):
        xxe = '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><Physx><timestepinverse value="60"/></Physx>'
        for enc in ("utf-8", "utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=enc):
                with self.assertRaisesRegex(ValueError, "DTD/XXE"):
                    parse_safe_xml(xxe.encode(enc), f"p9-xxe-{enc}.xml")
        dup = b'<Physx><timestepinverse value="60"/><TimeStepInverse value="240"/><interation value="10"/></Physx>'
        with self.assertRaisesRegex(ValueError, "duplicate XML child"):
            parse_safe_xml(dup, "p9-dup.xml")


if __name__ == "__main__":
    unittest.main()
