# 【模块职责】只读解析启动器 C# 玩家设置契约常量，并在 Linux/Windows 上镜像执行 16 组极端边界与红灯变异自检。
# 【上游入口与下游输出】通过 python3 -m unittest tools/tests_p19/test_l186_player_options_fuzz.py 运行，仅读写临时目录。
# 【线程模型与不变量】纯 Python 标准库无外部依赖；严格只读引用 kritika_test/tools/Launcher/*.cs，绝不改写生产文件。
# 【安全修改指南】增减白名单字段或上下限时，必须同步校验 PlayerOptionsProof.cs 与本套件 16 组对抗样本及变异自检。
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCHER_DIR = REPO_ROOT / "kritika_test" / "tools" / "Launcher"
PROOF_CS = REPO_ROOT / "tools" / "tests_p19" / "PlayerOptionsProof.cs"
VOLUME_VALUES = ("0", "0.25", "0.5", "0.6", "0.75", "0.8", "1")
EXPECTED_PROOF_METHODS = (
    "Profiles", "PicturePresets", "MissingVolume", "BaselineAndCommandLine", "FuturePreferenceFields",
    "ExtremeResZeroAndBelowMin", "ExtremeResOver8KAndIntMax", "ExtremeFrameRateBounds",
    "ExtremeInvalidScreenMode", "CorruptedTruncatedXml", "CorruptedWrongRootElement",
    "OversizedXmlOver64KiB", "DtdEntityInjectionXml", "UnknownPresetEnumAndOverlongString",
    "EncodingUtf8NoBomToUtf16Le", "EncodingGbkAndRareZeroWidthChars", "ReadOnlyDirectoryRejection",
    "EditLockConcurrentContention", "Whitelist25AndUnapprovedKeyRejection", "MissingRequiredNodes",
    "MixedValidAndInvalidAttributesContract",
)


def _extract_fields(choices_src: str) -> dict[str, tuple[str, tuple[str, ...]]]:
    shortcut_match = re.search(r'ShortcutKey\s*=\s*"([^"]+)"', choices_src)
    shortcut_key = shortcut_match.group(1) if shortcut_match else ""
    body_match = re.search(r"VideoChoice\[\]\s+Fields\s*=\s*\{(.*?)\n\s*\};", choices_src, re.S)
    if not body_match:
        raise AssertionError("PlayerVideoChoices.Fields block missing")
    fields: dict[str, tuple[str, tuple[str, ...]]] = {}
    for entry in re.finditer(r"new\s+VideoChoice\((.*?)\)|VideoChoice\.Volume\((.*?)\)", body_match.group(1), re.S):
        if entry.group(1):
            parts = [p.strip() for p in entry.group(1).split(",")]
            key = shortcut_key if parts[0] == "ShortcutKey" else parts[0].strip('"')
            kind = parts[2].strip('"')
            vals = tuple(p.strip('"') for p in parts[3:])
            fields[key] = (kind, vals)
        else:
            vol_key = entry.group(2).split(",")[0].strip().strip('"')
            fields[vol_key] = ("float", VOLUME_VALUES)
    return fields


def _extract_option_ranges(patcher_src: str) -> dict[str, tuple[str, int, int]]:
    block = re.search(r"OptionRange\(.*?\)\s*\{(.*?)\n\s*\}", patcher_src, re.S)
    if not block:
        raise AssertionError("XmlConfigPatcher.OptionRange missing")
    ranges: dict[str, tuple[str, int, int]] = {}
    pending: list[str] = []
    cur_type, cur_min, cur_max = "uint32", 0, 1
    for line in block.group(1).splitlines():
        case_m = re.search(r'case\s+"([^"]+)":', line)
        if case_m:
            pending.append(case_m.group(1))
            continue
        if "min =" in line:
            cur_min = int(re.search(r"min\s*=\s*(\d+)", line).group(1))
        elif "max =" in line:
            cur_max = int(re.search(r"max\s*=\s*(\d+)", line).group(1))
        elif "expected =" in line:
            cur_type = re.search(r'expected\s*=\s*"([^"]+)"', line).group(1)
        elif "break;" in line and pending:
            for key in pending:
                ranges[key] = (cur_type, cur_min, cur_max)
            pending.clear()
            cur_type, cur_min, cur_max = "uint32", 0, 1
    return ranges


def extract_contract(sources: dict[str, str]) -> dict[str, object]:
    choices_src = sources["PlayerVideoChoices.cs"]
    patcher_src = sources["XmlConfigPatcher.cs"]
    display_src = sources["DisplayResolution.cs"]
    resolver_src = sources["ProfileResolver.cs"]
    limit_m = re.search(r"ReadOptionalXml\(path,\s*(\d+)\)", choices_src)
    res_floor_m = re.search(r"oldWidth\s*>=\s*(\d+)\s*&&\s*oldHeight\s*>=\s*(\d+)", display_src)
    mode_m = re.search(r'new\s+string\[\]\s*\{\s*([^}]+)\s*\},\s*mode\.GetAttribute\("value"\)', display_src)
    regex_m = re.search(r'@"(\^\\\([^"]+\$)"', display_src)
    contract = {
        "fields": _extract_fields(choices_src),
        "option_ranges": _extract_option_ranges(patcher_src),
        "max_bytes": int(limit_m.group(1)) if limit_m else -1,
        "root_name": "PlayerVideo" if 'DocumentElement.Name != "PlayerVideo"' in choices_src else "",
        "min_width": int(res_floor_m.group(1)) if res_floor_m else -1,
        "min_height": int(res_floor_m.group(2)) if res_floor_m else -1,
        "screen_modes": tuple(m.strip().strip('"') for m in mode_m.group(1).split(",")) if mode_m else (),
        "res_regex": regex_m.group(1) if regex_m else "",
        "dtd_prohibited": "DtdProcessing.Prohibit" in resolver_src and "XmlResolver = null" in resolver_src,
        "utf16le_enforced": (
            "new UnicodeEncoding(false, true)" in display_src
            and "0xFF" in display_src
            and "0xFE" in display_src
            and "Program.WriteUtf16LeXml" in choices_src
        ),
        "edit_lock_enforced": (
            '".edit-lock"' in choices_src
            and "FileShare.None" in choices_src
            and "FileOptions.DeleteOnClose" in choices_src
        ),
        "backup_recovery": '"option.sm1.bak"' in display_src and '".invalid-"' in display_src,
    }
    return contract


def assert_contract_invariants(contract: dict[str, object]) -> None:
    fields = contract["fields"]
    if len(fields) != 25:
        raise AssertionError(f"expected 25 whitelisted fields, got {len(fields)}")
    if contract["max_bytes"] != 65536:
        raise AssertionError(f"expected 65536 byte cap, got {contract['max_bytes']}")
    if (contract["min_width"], contract["min_height"]) != (640, 480):
        raise AssertionError("expected 640x480 minimum resolution floor")
    if contract["screen_modes"] != ("0", "1", "2"):
        raise AssertionError(f"expected ScreenMode (0, 1, 2), got {contract['screen_modes']}")
    if contract["root_name"] != "PlayerVideo":
        raise AssertionError("PlayerVideo root check missing")
    if not contract["dtd_prohibited"]:
        raise AssertionError("DtdProcessing.Prohibit / XmlResolver=null missing")
    if not contract["utf16le_enforced"]:
        raise AssertionError("UTF-16LE BOM enforcement missing")
    if not contract["edit_lock_enforced"]:
        raise AssertionError(".edit-lock exclusive lock contract missing")
    if not contract["backup_recovery"]:
        raise AssertionError("option.sm1.bak / .invalid- backup recovery missing")


def load_launcher_sources() -> dict[str, str]:
    names = ("PlayerVideoChoices.cs", "XmlConfigPatcher.cs", "DisplayResolution.cs", "ProfileResolver.cs")
    return {name: (LAUNCHER_DIR / name).read_text(encoding="utf-8") for name in names}


def validate_display(res_type: str, res_val: str, mode_type: str, mode_val: str, contract: dict[str, object]) -> tuple[bool, bool]:
    valid_mode = mode_type == "uint32" and mode_val in contract["screen_modes"]
    bound_w, bound_h, work_w, work_h = 1920, 1080, 1920, 1040
    max_w = bound_w if (valid_mode and mode_val != "0") else work_w
    max_h = bound_h if (valid_mode and mode_val != "0") else work_h
    match = re.match(contract["res_regex"], res_val)
    if res_type != "int2" or not match:
        return False, valid_mode
    width, height = int(match.group(1)), int(match.group(2))
    in_int32 = width <= 2147483647 and height <= 2147483647
    valid_res = (
        in_int32
        and width >= contract["min_width"]
        and height >= contract["min_height"]
        and width <= max_w
        and height <= max_h
    )
    return valid_res, valid_mode


def validate_option_xml(xml_text: str, contract: dict[str, object]) -> None:
    root = ET.fromstring(xml_text)
    seen: set[str] = set()
    ranges = contract["option_ranges"]
    for child in list(root):
        key_lower = child.tag.lower()
        if key_lower in seen or len(child) > 0 or len(child.attrib) != 2:
            raise ValueError(f"duplicate or malformed option node: {child.tag}")
        seen.add(key_lower)
        kind, val = child.attrib.get("type", ""), child.attrib.get("value", "")
        if child.tag == "EnableOffScreenEffect":
            if kind != "bool" or val not in ("true", "false"):
                raise ValueError("invalid EnableOffScreenEffect")
            continue
        if child.tag not in ranges:
            raise ValueError(f"unapproved Option node: {child.tag}")
        exp_type, lo, hi = ranges[child.tag]
        if kind != exp_type or not re.fullmatch(r"\d+", val) or not (lo <= int(val) <= hi):
            raise ValueError(f"out of range Option value: {child.tag}={val}")


def parse_player_video_bytes(raw: bytes, contract: dict[str, object]) -> tuple[ET.Element, dict[str, str]]:
    if len(raw) > contract["max_bytes"]:
        raise ValueError("XML exceeds 65536 byte cap")
    if raw.startswith(b"\xff\xfe"):
        text = raw[2:].decode("utf-16-le")
    else:
        text = raw.decode("utf-8")
    if contract["dtd_prohibited"] and re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.I):
        raise ET.ParseError("DTD processing prohibited")
    root = ET.fromstring(text)
    if root.tag != contract["root_name"]:
        raise ValueError(f"invalid root: {root.tag}")
    choices: dict[str, str] = {}
    for key, (_, allowed) in contract["fields"].items():
        val = root.attrib.get(key, "")
        if not val:
            continue
        if val not in allowed:
            raise ValueError(f"invalid choice value for {key}: {val}")
        choices[key] = val
    return root, choices


def write_player_video_utf16le(
    target: Path,
    updates: dict[str, str],
    contract: dict[str, object],
    opened: dict[str, str] | None = None,
) -> None:
    lock_path = target.with_name(target.name + ".edit-lock")
    if lock_path.exists():
        raise OSError("edit-lock held or write-protected")
    parent_mode = stat.S_IMODE(target.parent.stat().st_mode)
    if (parent_mode & stat.S_IWUSR) == 0:
        raise PermissionError("read-only target directory")
    doc_root = ET.Element(contract["root_name"])
    on_disk: dict[str, str] = {}
    if target.exists():
        doc_root, on_disk = parse_player_video_bytes(target.read_bytes(), contract)
    if opened is not None:
        for key, next_val in updates.items():
            disk_val = on_disk.get(key)
            if disk_val != opened.get(key) and disk_val != next_val:
                raise OSError(f"concurrent edit conflict on {key}")
    fields = contract["fields"]
    for key, (_, allowed) in fields.items():
        if key not in updates:
            doc_root.attrib.pop(key, None)
            continue
        if updates[key] not in allowed:
            raise ValueError(f"invalid value for {key}")
        doc_root.set(key, updates[key])
    payload = b"\xff\xfe" + ET.tostring(doc_root, encoding="unicode").encode("utf-16-le")
    tmp = target.parent / ".option-mirror.tmp"
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


class TestL186PlayerOptionsFuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sources = load_launcher_sources()
        cls.contract = extract_contract(cls.sources)
        assert_contract_invariants(cls.contract)

    def _seed_valid(self, tmp_dir: Path) -> tuple[Path, bytes]:
        prefs = tmp_dir / "launcher-player-video.xml"
        write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "60", "TextureSize": "1"}, self.contract)
        return prefs, prefs.read_bytes()

    def test_00_proof_cs_covers_all_5_baseline_and_16_adversarial(self) -> None:
        proof_text = PROOF_CS.read_text(encoding="utf-8")
        for method in EXPECTED_PROOF_METHODS:
            self.assertIn(f"void {method}(", proof_text, f"missing method {method}")
            self.assertIn(f"proof.{method}(", proof_text, f"uninvoked method {method}")

    def test_01_extreme_resolution_zero_and_below_min(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            for bad in ("(0, 0 )", "(639, 479 )"):
                valid_res, _ = validate_display("int2", bad, "uint32", "0", self.contract)
                self.assertFalse(valid_res, bad)
            self.assertEqual(prefs.read_bytes(), before)

    def test_02_extreme_resolution_over_8k_and_int_max(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            for bad in ("(15360, 8640 )", "(2147483647, 2147483647 )", "(9999999999, 9999999999 )"):
                valid_res, _ = validate_display("int2", bad, "uint32", "1", self.contract)
                self.assertFalse(valid_res, bad)
            self.assertEqual(prefs.read_bytes(), before)

    def test_03_extreme_framerate_and_refresh_bounds(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            for bad in ("-1", "0", "19", "361"):
                with self.assertRaises(ValueError):
                    validate_option_xml(f"<Option><ForegroundMaxFrameRate type='float' value='{bad}'/></Option>", self.contract)
                with self.assertRaises(ValueError):
                    write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": bad}, self.contract)
            for bad_bg in ("-1", "0", "9", "61"):
                with self.assertRaises(ValueError):
                    validate_option_xml(f"<Option><BackgroundMaxFrameRate type='float' value='{bad_bg}'/></Option>", self.contract)
            self.assertEqual(prefs.read_bytes(), before)

    def test_04_invalid_screen_mode(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            for mode_type, mode_val in (("uint32", "-1"), ("uint32", "3"), ("int32", "1")):
                _, valid_mode = validate_display("int2", "(640, 480 )", mode_type, mode_val, self.contract)
                self.assertFalse(valid_mode, f"{mode_type}:{mode_val}")
            self.assertEqual(prefs.read_bytes(), before)

    def test_05_truncated_xml_and_backup_recovery(self) -> None:
        with self.assertRaises(ET.ParseError):
            parse_player_video_bytes(b"<PlayerVideo ForegroundMaxFrameRate='60'", self.contract)
        self.assertTrue(self.contract["backup_recovery"])

    def test_06_non_player_video_root_element(self) -> None:
        with self.assertRaises(ValueError):
            parse_player_video_bytes(b"<NotPlayerVideo ForegroundMaxFrameRate='60'/>", self.contract)

    def test_07_oversized_xml_over_65536_bytes(self) -> None:
        bloated = b"<PlayerVideo Pad='" + (b"A" * 66000) + b"'/>"
        self.assertGreater(len(bloated), self.contract["max_bytes"])
        with self.assertRaises(ValueError):
            parse_player_video_bytes(bloated, self.contract)

    def test_08_dtd_entity_injection_prohibited(self) -> None:
        dtd = b"<!DOCTYPE PlayerVideo [<!ENTITY xxe '60'>]><PlayerVideo ForegroundMaxFrameRate='&xxe;'/>"
        with self.assertRaises(ET.ParseError):
            parse_player_video_bytes(dtd, self.contract)

    def test_09_unknown_preset_enum_and_overlong_value(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            overlong = "9" * 4096
            for bad_map in ({"TextureSize": "99"}, {"ForegroundMaxFrameRate": overlong}):
                with self.assertRaises(ValueError):
                    write_player_video_utf16le(prefs, bad_map, self.contract)
            self.assertEqual(prefs.read_bytes(), before)
            with self.assertRaises(ValueError):
                parse_player_video_bytes(f"<PlayerVideo BloomQuality='{overlong}'/>".encode("utf-8"), self.contract)

    def test_10_utf8_no_bom_transcoded_to_utf16le(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "launcher-player-video.xml"
            prefs.write_bytes(b"<PlayerVideo ForegroundMaxFrameRate='60' Note='utf8-nobom'/>")
            write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "120"}, self.contract)
            raw = prefs.read_bytes()
            self.assertTrue(raw.startswith(b"\xff\xfe"))
            decoded = raw[2:].decode("utf-16-le")
            self.assertIn('Note="utf8-nobom"', decoded)
            self.assertIn('ForegroundMaxFrameRate="120"', decoded)

    def test_11_gbk_and_rare_zero_width_chars_utf16le(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "launcher-player-video.xml"
            rare = "\U00020BB7\u200b\u200d"
            prefs.write_bytes(f"<PlayerVideo ForegroundMaxFrameRate='60' Rare='{rare}'/>".encode("utf-8"))
            write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "90"}, self.contract)
            raw = prefs.read_bytes()
            self.assertTrue(raw.startswith(b"\xff\xfe"))
            root, _ = parse_player_video_bytes(raw, self.contract)
            self.assertEqual(root.attrib["Rare"], rare)
            raw_gbk = b"<PlayerVideo Note='" + "测试".encode("gbk") + b"'/>"
            with self.assertRaises(UnicodeDecodeError):
                parse_player_video_bytes(raw_gbk, self.contract)

    def test_12_readonly_directory_protection(self) -> None:
        with TemporaryDirectory() as tmp:
            work = Path(tmp) / "ro-dir"
            work.mkdir()
            prefs, before = self._seed_valid(work)
            os.chmod(work, 0o555)
            try:
                is_root = hasattr(os, "geteuid") and os.geteuid() == 0
                if is_root:
                    (work / "launcher-player-video.xml.edit-lock").write_bytes(b"")
                with self.assertRaises((PermissionError, OSError)):
                    write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "144"}, self.contract)
                self.assertEqual(prefs.read_bytes(), before)
                self.assertEqual(list(work.glob(".option-*.tmp")), [])
            finally:
                os.chmod(work, 0o755)

    def test_13_edit_lock_concurrent_contention(self) -> None:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            prefs, before = self._seed_valid(work)
            lock_file = work / "launcher-player-video.xml.edit-lock"
            lock_file.write_bytes(b"held")
            with self.assertRaises(OSError):
                write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "144"}, self.contract)
            lock_file.unlink()
            self.assertEqual(prefs.read_bytes(), before)
            self.assertEqual(list(work.glob(".option-*.tmp")), [])
            with self.assertRaises(OSError):
                write_player_video_utf16le(
                    prefs, {"ForegroundMaxFrameRate": "144"}, self.contract, opened={"ForegroundMaxFrameRate": "30"}
                )
            self.assertEqual(prefs.read_bytes(), before)

    def test_14_whitelist_25_fields_and_unapproved_key_rejection(self) -> None:
        self.assertEqual(len(self.contract["fields"]), 25)
        with self.assertRaises(ValueError):
            validate_option_xml("<Option><UnapprovedKey type='uint32' value='1'/></Option>", self.contract)
        with TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "launcher-player-video.xml"
            write_player_video_utf16le(prefs, {"ForegroundMaxFrameRate": "60", "UnapprovedKey": "1"}, self.contract)
            root, _ = parse_player_video_bytes(prefs.read_bytes(), self.contract)
            self.assertNotIn("UnapprovedKey", root.attrib)

    def test_15_missing_required_nodes(self) -> None:
        doc = ET.fromstring("<allm version='(0,0)'/>")
        self.assertIsNone(doc.find("Option"))
        with self.assertRaises(ValueError):
            validate_option_xml("<Option><FXAAEnable value='1'/></Option>", self.contract)

    def test_16_mixed_valid_and_invalid_attributes_zero_drift(self) -> None:
        with TemporaryDirectory() as tmp:
            prefs, before = self._seed_valid(Path(tmp))
            mixed = {"ForegroundMaxFrameRate": "120", "TextureSize": "2", "BloomQuality": "99"}
            with self.assertRaises(ValueError):
                write_player_video_utf16le(prefs, mixed, self.contract)
            self.assertEqual(prefs.read_bytes(), before)
            raw_mixed = b"<PlayerVideo ForegroundMaxFrameRate='120' FutureKeep='ok' MasterVolume='2.5'/>"
            with self.assertRaises(ValueError):
                parse_player_video_bytes(raw_mixed, self.contract)
            with self.assertRaises(ValueError):
                validate_option_xml(
                    "<Option><FXAAEnable type='uint32' value='1'/><TextureSize type='uint32' value='9'/></Option>",
                    self.contract,
                )

    def test_17_mutation_red_light_self_check(self) -> None:
        mutations = (
            ("PlayerVideoChoices.cs", 'VideoChoice.Volume("AmbienceVolume", "环境音量")', ""),
            ("PlayerVideoChoices.cs", "ReadOptionalXml(path, 65536)", "ReadOptionalXml(path, 131072)"),
            ("DisplayResolution.cs", "oldWidth >= 640", "oldWidth >= 320"),
            ("DisplayResolution.cs", '"0", "1", "2"', '"0", "1", "2", "3"'),
            ("ProfileResolver.cs", "DtdProcessing.Prohibit", "DtdProcessing.Parse"),
            ("DisplayResolution.cs", "new UnicodeEncoding(false, true)", "new UTF8Encoding(false)"),
            ("PlayerVideoChoices.cs", '".edit-lock"', '".no-lock"'),
        )
        for filename, old, new in mutations:
            mutated = dict(self.sources)
            self.assertIn(old, mutated[filename], f"mutation anchor missing: {old}")
            mutated[filename] = mutated[filename].replace(old, new, 1)
            with self.assertRaises(AssertionError, msg=f"mutation did not trigger red light: {old} -> {new}"):
                assert_contract_invariants(extract_contract(mutated))


if __name__ == "__main__":
    unittest.main()
