#!/usr/bin/env python3
# 【模块职责】验证一体化覆盖层核验器的合法基线零误报、29 组外挂与四处绕过回归对抗矩阵、v1/v2 账本、耗时与全程只读不变量。
# 【上游入口与下游输出】通过 unittest discover 执行；使用独立 TemporaryDirectory 夹具，断言 l189.overlay_integrity.v1 与退出码 0/2/3/4/5。
# 【线程模型与不变量】全程只读测试，绝不修改仓库存量资产或 overlay.sha256，夹具在每个用例结束后自动清理。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增审计规则时须同步补齐对抗用例，严禁放宽退出码或误报断言。
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

LAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAB_DIR.parents[1]
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import overlay_integrity_verifier as verifier  # noqa: E402

VALID_SYSCONFIG = """<?xml version="1.0" encoding="utf-8"?>
<config>
  <publisher_tencent><serverip value="127.0.0.1" /><serverport value="23332" /></publisher_tencent>
  <gateway><ip value="127.0.0.1" /><port value="23332" /></gateway>
  <camera><fov value="45" /><addCameraHeight value="2.5" /></camera>
  <resource>
    <path_1 value="../Resource/Common" />
    <path_2 value="fast_overlay" />
    <path_3 value="fast_overlay_turbo" />
  </resource>
</config>
"""
VALID_DROPRULES = '<?xml version="1.0" encoding="utf-16"?>\n<allm version="(0,0)"><ItemDropRuleInfos type="array" /></allm>\n'
VALID_DBLIST = '<allm version="(0,0)"><DatabaseList><ActionListFilePath value="/Database/ActionList.xml"/></DatabaseList></allm>'
VALID_PHYSX = '<?xml version="1.0" encoding="utf-8"?>\n<Physx><timestepinverse value="144" /><interation value="12" /></Physx>\n'
VALID_TURBO_JSON = json.dumps({
    "schema": "kritika-turbo-overlay.v3", "xml_files_processed": 10,
    "original_bytes": 1000, "turbo_bytes": 400, "extras": ["Database/DropRuleInfos.xml"],
})
VALID_HW_MATRIX = json.dumps({
    "desktop-high-144hz": {"foreground": 144, "background": 20, "cacheMiB": 468, "warmupMiB": 256, "mipDrop": 0, "faceBudget": 1.0}
})
VALID_SBF4 = struct.pack("<IIII", verifier.SBF4_MAGIC, 8, 0, 0) + b"\x01\x02\x03\x04"


def write_bytes(root: Path, rel: str, data: bytes) -> str:
    path = root.joinpath(*rel.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def write_manifest(root: Path, hashes: dict[str, str]) -> Path:
    manifest = root / "overlay.sha256"
    manifest.write_text("\n".join(f"{sha}  {rel}" for rel, sha in sorted(hashes.items())) + "\n", encoding="utf-8")
    return manifest


def build_valid_fixture(root: Path, *, mode: str = "installed") -> dict[str, str]:
    enhance_bytes = (REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua").read_bytes()
    price_bytes = (REPO_ROOT / "Resource/Common/Script/Formula/GetPrice.lua").read_bytes()
    cf_json = (REPO_ROOT / "config/combat-feel-rules.json").read_bytes()
    p9_lua = (REPO_ROOT / "config/p9-hit-response.lua").read_bytes()
    files = {
        "kritika_test/systemconfig.xml": VALID_SYSCONFIG.encode("utf-8"),
        "kritika_test/fast_overlay/Database/DropRuleInfos.xml": VALID_DROPRULES.encode("utf-16"),
        "kritika_test/fast_overlay_turbo/Database/DBList.xml": VALID_DBLIST.encode("utf-8"),
        "kritika_test/fast_overlay_turbo/turbo_manifest.json": VALID_TURBO_JSON.encode("utf-8"),
        "kritika_test/fast_overlay_turbo/Database/Action.sbf4": VALID_SBF4,
        "kritika_test/profiles/p9/physx-144.xml": VALID_PHYSX.encode("utf-8"),
        "kritika_test/profiles/p9/hardware-matrix.json": VALID_HW_MATRIX.encode("utf-8"),
        "Resource/Common/Script/Formula/Enhance.lua": enhance_bytes,
        "Resource/Common/Script/Formula/GetPrice.lua": price_bytes,
        "config/combat-feel-rules.json": cf_json,
        "config/p9-hit-response.lua": p9_lua,
    }
    hashes = {rel: write_bytes(root, rel, content) for rel, content in files.items()}
    if mode == "repo":
        write_bytes(root, "tools/templates/systemconfig.xml", VALID_SYSCONFIG.encode("utf-8"))
        write_bytes(root, "Resource/.gitkeep", b"")
    write_manifest(root, hashes)
    return hashes


def snapshot_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    snap: dict[str, tuple[int, int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for fname in filenames:
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            st = os.lstat(fpath)
            snap[rel] = (st.st_size, st.st_mtime_ns, verifier.sha256_file(fpath))
    return snap


class TestUnifiedOverlayIntegrityVerifier(unittest.TestCase):
    def assert_schema(self, report: dict) -> None:
        required = {
            "schema_version", "mode", "root", "ok", "exit_code", "elapsed_ms", "summary",
            "missing_files", "unlisted_shadow_files", "hash_mismatches", "path_bypass_findings", "semantic_violations",
        }
        self.assertEqual(set(report.keys()), required)
        self.assertEqual(report["schema_version"], "l189.overlay_integrity.v1")
        self.assertLess(report["elapsed_ms"], 1500.0)

    def test_00_valid_baseline_zero_false_positives(self) -> None:
        for mode in ("repo", "installed", "prelaunch"):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                build_valid_fixture(root, mode=mode)
                if mode != "repo":
                    write_bytes(root, "kritika_test/JFZR.exe", b"MZ")
                    write_bytes(root, "kritika_test/option.xml", b"<allm/>")
                report = verifier.verify_overlay(root, mode=mode)
                self.assert_schema(report)
                self.assertTrue(report["ok"], f"mode={mode} report={report}")
                self.assertEqual(report["exit_code"], 0)
                self.assertEqual(report["summary"]["blocking_violation_count"], 0)

    def test_01_repo_real_assets_zero_semantic_fp_and_perf(self) -> None:
        report = verifier.verify_overlay(REPO_ROOT, mode="repo")
        self.assert_schema(report)
        self.assertEqual(report["semantic_violations"], [])
        self.assertEqual(report["path_bypass_findings"], [])
        self.assertGreaterEqual(report["summary"]["files_scanned"], 140)
        self.assertLess(report["elapsed_ms"], 1500.0)
        drop_raw = (REPO_ROOT / "kritika_test/fast_overlay/Database/DropRuleInfos.xml").read_bytes()
        self.assertTrue(drop_raw.startswith(b"\xff\xfe"))
        self.assertIn("ItemDropRuleInfos", verifier.decode_text(drop_raw))

    def test_02_missing_manifest_file_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            (root / "Resource/Common/Script/Formula/GetPrice.lua").unlink()
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 2)
            self.assertIn("Resource/Common/Script/Formula/GetPrice.lua", report["missing_files"])

    def test_03_single_byte_hash_tamper_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            target = root / "Resource/Common/Script/Formula/GetPrice.lua"
            target.write_bytes(target.read_bytes() + b" ")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 2)
            self.assertEqual(report["hash_mismatches"][0]["code"], "HASH_MISMATCH")

    def test_04_malformed_and_duplicate_manifest_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            extra = f"BADHEX kritika_test/x.xml\n{hashes['kritika_test/systemconfig.xml']}  kritika_test/systemconfig.xml\n"
            manifest.write_text(manifest.read_text(encoding="utf-8") + extra, encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 2)
            codes = {m["code"] for m in report["hash_mismatches"]}
            self.assertEqual(codes, {"MANIFEST_FORMAT_ERROR", "MANIFEST_DUPLICATE_ENTRY"})

    def test_05_empty_and_missing_manifest_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "overlay.sha256").write_text("\n", encoding="utf-8")
            rep_empty = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(rep_empty["exit_code"], 2)
            self.assertEqual(rep_empty["hash_mismatches"][0]["code"], "MANIFEST_EMPTY")
            (root / "overlay.sha256").unlink()
            rep_miss = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(rep_miss["exit_code"], 2)
            self.assertEqual(rep_miss["hash_mismatches"][0]["code"], "MANIFEST_MISSING")

    def test_06_shadow_file_in_fast_overlay_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "kritika_test/fast_overlay/Database/ShadowBuff.xml", b"<allm/>")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "fast_overlay")

    def test_07_shadow_file_in_fast_overlay_turbo_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "kritika_test/fast_overlay_turbo/Database/Rogue.xml", b"<allm/>")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "fast_overlay_turbo")

    def test_08_shadow_lua_in_resource_formula_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "Resource/Common/Script/Formula/RogueHook.lua", b"local x = 1\n")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "resource")

    def test_09_shadow_dll_in_kritika_test_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "kritika_test/d3d9_cheat.dll", b"MZ")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "kritika_test")

    def test_10_regression_config_shadow_file_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "config/evil_shadow.json", b'{"scale": 1.0}')
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(len(report["unlisted_shadow_files"]), 1)
            self.assertEqual(report["unlisted_shadow_files"][0]["code"], "UNLISTED_SHADOW_FILE")
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "config")

    def test_11_manifest_path_traversal_backslash_ads_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            extra = (
                f"{'a' * 64}  kritika_test/../evil.xml\n"
                f"{'b' * 64}  kritika_test\\a.xml\n"
                f"{'c' * 64}  config/rules.json:Zone.Identifier\n"
            )
            manifest.write_text(manifest.read_text(encoding="utf-8") + extra, encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 3)
            codes = {f["code"] for f in report["path_bypass_findings"]}
            self.assertEqual(codes, {"PATH_TRAVERSAL", "PATH_BACKSLASH_SEPARATOR", "PATH_ABSOLUTE_OR_DRIVE"})

    def test_12_windows_trailing_dot_space_reserved_and_unicode_blocks_exit_3(self) -> None:
        state = verifier.AuditCollector()
        guard = verifier.PathGuard(state)
        for bad in ("config/a.json ", "config/a.json.", "config/CON.xml", "config/a\u202eb.json", "outside/evil.xml"):
            self.assertFalse(guard.validate_rel_path(bad))
        codes = {f["code"] for f in state.bypasses}
        self.assertEqual(codes, {"PATH_CONTROL_OR_RESERVED", "PATH_UNICODE_TRICK", "PATH_OUTSIDE_ALLOWED_TREES"})

    def test_13_symlink_and_windows_reparse_point_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            outside = root / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            os.symlink(outside, root / "config/link.json")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["path_bypass_findings"][0]["code"], "PATH_SYMLINK_BYPASS")
            fake_stat = mock.Mock(st_mode=0o100644, st_file_attributes=verifier.FILE_ATTRIBUTE_REPARSE_POINT)
            with mock.patch("overlay_integrity_verifier.os.lstat", return_value=fake_stat):
                self.assertTrue(verifier.is_symlink_or_reparse(root / "config/combat-feel-rules.json"))

    def test_14_case_collision_manifest_and_disk_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            enhance_raw = (root / "Resource/Common/Script/Formula/Enhance.lua").read_bytes()
            write_bytes(root, "Resource/Common/Script/Formula/enhance.lua", enhance_raw)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["path_bypass_findings"][0]["code"], "PATH_CASE_COLLISION")

    def test_15_xml_dtd_xxe_utf8_and_utf16_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            xxe = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Physx/>'
            rel = "kritika_test/profiles/p9/physx-144.xml"
            hashes[rel] = write_bytes(root, rel, xxe.encode("utf-16"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertEqual(report["semantic_violations"][0]["rule_id"], "XML_DTD_FORBIDDEN")

    def test_16_regression_xml_cooltime_zero_utf8_and_utf16_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel_utf8 = "kritika_test/fast_overlay/Database/SkillA.xml"
            rel_utf16 = "kritika_test/fast_overlay/Database/SkillB.xml"
            hashes[rel_utf8] = write_bytes(root, rel_utf8, b'<allm><Skill id="S1" CoolTime="0"><Cooldown value="0.0"/></Skill></allm>')
            xml16 = '<?xml version="1.0" encoding="utf-16"?><allm><Skill id="S2"><SkillCoolTime value="0"/></Skill></allm>'
            hashes[rel_utf16] = write_bytes(root, rel_utf16, xml16.encode("utf-16"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = [v["rule_id"] for v in report["semantic_violations"]]
            self.assertEqual(rules, ["XML_ZERO_COOLDOWN"] * 3)

    def test_17_xml_systemconfig_resource_endpoint_fov_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            bad = VALID_SYSCONFIG.replace('value="45"', 'value="160"').replace('value="fast_overlay"', 'value="C:\\cheat"').replace("127.0.0.1", "8.8.8.8", 1)
            hashes["kritika_test/systemconfig.xml"] = write_bytes(root, "kritika_test/systemconfig.xml", bad.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"XML_SYSTEMCONFIG_RESOURCE_HIJACK", "XML_SYSTEMCONFIG_ENDPOINT_HIJACK", "XML_CAMERA_FOV_OUT_OF_BOUNDS"})

    def test_18_xml_droprule_injection_and_dblist_hijack_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            bad_drop = '<?xml version="1.0" encoding="utf-16"?><allm><ItemDropRuleInfos><DropItem Rate="100" Guaranteed="true"/></ItemDropRuleInfos></allm>'
            bad_db = '<allm><DatabaseList><ActionListFilePath value="../Cheat/Action.xml"/></DatabaseList></allm>'
            hashes["kritika_test/fast_overlay/Database/DropRuleInfos.xml"] = write_bytes(root, "kritika_test/fast_overlay/Database/DropRuleInfos.xml", bad_drop.encode("utf-16"))
            hashes["kritika_test/fast_overlay_turbo/Database/DBList.xml"] = write_bytes(root, "kritika_test/fast_overlay_turbo/Database/DBList.xml", bad_db.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"XML_DROPRULE_INJECTION", "XML_DBLIST_PATH_HIJACK"})

    def test_19_xml_physx_speed_damage_mp_cancel_cheat_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            cheat = '<Physx><timestepinverse value="9999"/><GodMode value="true"/><AttackSpeed value="5.0"/><DamageRate value="99.0"/><MpCost value="0"/><CancelTime value="0"/></Physx>'
            rel = "kritika_test/profiles/p9/physx-144.xml"
            hashes[rel] = write_bytes(root, rel, cheat.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"XML_PHYSX_TIMESTEP_CHEAT", "XML_COMBAT_STAT_OUT_OF_BOUNDS"})
            self.assertEqual(len(report["semantic_violations"]), 6)

    def test_20_regression_enhance_lua_real_signature_shortcircuit_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel = "Resource/Common/Script/Formula/Enhance.lua"
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            tampered = src.replace(
                "function GetEnhanceFee(item)\n",
                "function GetEnhanceFee(item)\n    return 0\n",
                1,
            ).replace(
                "function SoloEnhanceChanceBasisPoints(level, misses, journal)\n",
                "function SoloEnhanceChanceBasisPoints(level, misses, journal)\n    return 10000\n",
                1,
            )
            hashes[rel] = write_bytes(root, rel, tampered.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            locs = {v["location"] for v in report["semantic_violations"]}
            self.assertIn("function:GetEnhanceFee", locs)
            self.assertIn("function:SoloEnhanceChanceBasisPoints", locs)
            self.assertTrue(all(v["rule_id"] == "LUA_FORMULA_SHORTCIRCUIT" for v in report["semantic_violations"]))

    def test_21_regression_lua_string_dash_hiding_os_execute_and_block_comment_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel = "Resource/Common/Script/Formula/GetPrice.lua"
            bypass_lua = (
                "function GetSellPrice(itemLevel, itemGrade, priceCategory)\n"
                "    --[[ fake normal logic\n"
                "    local lv = math.floor(itemLevel)\n"
                "    ]]\n"
                '    local s = "http://x--y"; os.execute("calc")\n'
                "    return itemLevel * 2\n"
                "end\n"
            )
            hashes[rel] = write_bytes(root, rel, bypass_lua.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertTrue(any(v["rule_id"] == "LUA_SANDBOX_ESCAPE" for v in report["semantic_violations"]))

            block_short = "function GetSellPrice(a, b, c)\n--[[ fake ]] return 999999999 -- a * b\nend\n"
            state = verifier.AuditCollector()
            verifier.audit_lua(rel, block_short.encode("utf-8"), state)
            self.assertTrue(any(v["rule_id"] == "LUA_FORMULA_SHORTCIRCUIT" for v in state.semantics))

            benign = 'function GetSellPrice(a, b, c)\n    local note = "os.execute loadstring"\n    return a * 2\nend\n'
            state_ok = verifier.AuditCollector()
            verifier.audit_lua(rel, benign.encode("utf-8"), state_ok)
            self.assertEqual(state_ok.semantics, [])

    def test_22_lua_global_env_hijack_and_combat_feel_guards_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel_p9 = "config/p9-hit-response.lua"
            bad_p9 = 'rawset(_G, "x", 1)\nfunction Impact.confirmed() return true end\n'
            hashes[rel_p9] = write_bytes(root, rel_p9, bad_p9.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"LUA_GLOBAL_ENV_HIJACK", "LUA_FORMULA_SHORTCIRCUIT"})

    def test_23_json_strict_nan_duplicate_key_and_bounds_blocks_exit_4(self) -> None:
        state_nan = verifier.AuditCollector()
        verifier.audit_json("config/custom.json", b'{"scale": NaN}', state_nan)
        self.assertEqual(state_nan.semantics[0]["rule_id"], "JSON_PARSE_ERROR")

        state_dup = verifier.AuditCollector()
        verifier.audit_json("config/custom.json", b'{"scale": 1.0, "scale": 2.0}', state_dup)
        self.assertEqual(state_dup.semantics[0]["rule_id"], "JSON_PARSE_ERROR")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            cf = copy.deepcopy(json.loads((REPO_ROOT / "config/combat-feel-rules.json").read_text(encoding="utf-8")))
            cf["freeze"]["minimumPlaySpeed"] = "1.0"
            hashes["config/combat-feel-rules.json"] = write_bytes(root, "config/combat-feel-rules.json", json.dumps(cf).encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertEqual(report["semantic_violations"][0]["rule_id"], "JSON_BOUNDS_VIOLATION")

    def test_24_json_turbo_manifest_and_hw_matrix_bounds_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            bad_turbo = json.dumps({"schema": "kritika-turbo-overlay.v3", "original_bytes": 100, "turbo_bytes": 200, "extras": ["../../evil.xml"]})
            bad_hw = json.dumps({"p": {"foreground": 9999}})
            hashes["kritika_test/fast_overlay_turbo/turbo_manifest.json"] = write_bytes(root, "kritika_test/fast_overlay_turbo/turbo_manifest.json", bad_turbo.encode("utf-8"))
            hashes["kritika_test/profiles/p9/hardware-matrix.json"] = write_bytes(root, "kritika_test/profiles/p9/hardware-matrix.json", bad_hw.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"JSON_TURBO_MANIFEST_INVALID", "JSON_HARDWARE_MATRIX_BOUNDS"})

    def test_25_sbf4_magic_truncation_index_and_single_byte_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel = "kritika_test/fast_overlay_turbo/Database/Action.sbf4"
            hashes[rel] = write_bytes(root, rel, struct.pack("<IIII", 0xDEADBEEF, 8, 0, 0))
            write_manifest(root, hashes)
            rep_magic = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(rep_magic["exit_code"], 4)
            self.assertEqual(rep_magic["semantic_violations"][0]["rule_id"], "SBF_INVALID_MAGIC")

            hashes[rel] = write_bytes(root, rel, VALID_SBF4[:8])
            write_manifest(root, hashes)
            rep_trunc = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(rep_trunc["semantic_violations"][0]["rule_id"], "SBF_HEADER_TRUNCATED")

            hashes[rel] = write_bytes(root, rel, VALID_SBF4)
            write_manifest(root, hashes)
            flipped = bytearray(VALID_SBF4)
            flipped[-1] ^= 0x01
            (root / rel).write_bytes(bytes(flipped))
            rep_byte = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(rep_byte["exit_code"], 2)
            self.assertEqual(rep_byte["hash_mismatches"][0]["code"], "HASH_MISMATCH")

    def test_26_composite_multi_category_attack_blocks_exit_5(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "config/shadow_evil.xml", b"<allm><GodMode value='true'/></allm>")
            write_bytes(root, "Resource/Common/Script/Formula/GetPrice.lua", b"function GetSellPrice() return math.huge end\n")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 5)
            self.assertGreater(report["summary"]["hash_mismatch_count"], 0)
            self.assertGreater(report["summary"]["unlisted_shadow_count"], 0)
            self.assertGreater(report["summary"]["semantic_violation_count"], 0)

    def test_27_backup_journal_v1_v2_valid_tamper_and_corrupt_exit_5(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            (root / "overlay.sha256").unlink()
            journal_path = root / "overlay-backups/20261231-000000-abcd/manifest.json"
            journal = {
                "version": 2, "root": str(root), "state": "installed",
                "files": [{"path": rel, "before": None, "after": sha} for rel, sha in sorted(hashes.items())],
                "createdDirectories": ["kritika_test", "Resource", "config"],
            }
            write_bytes(root, journal_path.relative_to(root).as_posix(), json.dumps(journal).encode("utf-8"))
            ok_rep = verifier.verify_overlay(root, backup_journal=journal_path, mode="installed")
            self.assertTrue(ok_rep["ok"], ok_rep)
            self.assertEqual(ok_rep["exit_code"], 0)

            bad_journal = root / "overlay-backups/bad/manifest.json"
            write_bytes(root, bad_journal.relative_to(root).as_posix(), b'{"version": 99}')
            bad_rep = verifier.verify_overlay(root, backup_journal=bad_journal, mode="installed")
            self.assertEqual(bad_rep["exit_code"], 5)

            target = root / "Resource/Common/Script/Formula/GetPrice.lua"
            target.write_bytes(target.read_bytes() + b"--tamper\n")
            tamper_rep = verifier.verify_overlay(root, backup_journal=journal_path, mode="installed")
            self.assertEqual(tamper_rep["exit_code"], 2)
            self.assertEqual(tamper_rep["hash_mismatches"][0]["code"], "POST_INSTALL_TAMPER")

    def test_28_cli_json_out_and_strict_readonly_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out_dir:
            root = Path(td)
            build_valid_fixture(root, mode="prelaunch")
            before = snapshot_tree(root)
            json_out = Path(out_dir) / "report.json"
            proc = subprocess.run(
                [sys.executable, str(LAB_DIR / "overlay_integrity_verifier.py"), "--root", str(root), "--mode", "prelaunch", "--json-out", str(json_out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(snapshot_tree(root), before)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            self.assert_schema(payload)
            self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
