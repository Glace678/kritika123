#!/usr/bin/env python3
# 【模块职责】验证 overlay_integrity_verifier.py 的合法基线、20+ 组外挂对抗矩阵、v1/v2 备份账本、耗时与全程只读不变量。
# 【上游入口与下游输出】通过 unittest discover 运行；构造 tempfile 隔离夹具，断言退出码 0/2/3/4/5 与 JSON 取证字段。
# 【线程模型与不变量】每个用例使用独立 TemporaryDirectory，绝不修改仓库存量文件，所有夹具用后自动销毁。
# 【安全修改指南（供人类与轻量 AI 阅读）】新增审计规则时须同步补齐对应阻断用例，不得放宽既有退出码或只读性断言。
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
VALID_ENHANCE_LUA = """function GetEnhanceFee(item)
    return 10 + 2 * 1
end
function SoloEnhanceChanceBasisPoints(level, misses)
    return 5000
end
"""
VALID_PRICE_LUA = "function GetSellPrice(level, grade, cat) return math.max(1, level) end\n"
VALID_TURBO_JSON = json.dumps(
    {
        "schema": "kritika-turbo-overlay.v3",
        "xml_files_processed": 10,
        "original_bytes": 1000,
        "turbo_bytes": 400,
        "extras": ["Database/DropRuleInfos.xml"],
    }
)
VALID_HW_MATRIX = json.dumps(
    {"desktop-high-144hz": {"foreground": 144, "background": 20, "cacheMiB": 468, "warmupMiB": 256, "mipDrop": 0, "faceBudget": 1.0}}
)
VALID_SBF4 = struct.pack("<IIII", verifier.SBF4_MAGIC, 8, 0, 0)


def write_bytes(root: Path, rel: str, data: bytes) -> str:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def build_valid_fixture(root: Path, *, mode: str = "installed") -> dict[str, str]:
    files = {
        "kritika_test/systemconfig.xml": VALID_SYSCONFIG.encode("utf-8"),
        "kritika_test/fast_overlay/Database/DropRuleInfos.xml": VALID_DROPRULES.encode("utf-16"),
        "kritika_test/fast_overlay_turbo/Database/DBList.xml": VALID_DBLIST.encode("utf-8"),
        "kritika_test/fast_overlay_turbo/turbo_manifest.json": VALID_TURBO_JSON.encode("utf-8"),
        "kritika_test/fast_overlay_turbo/Database/Action.sbf4": VALID_SBF4,
        "kritika_test/profiles/p9/physx-144.xml": VALID_PHYSX.encode("utf-8"),
        "kritika_test/profiles/p9/hardware-matrix.json": VALID_HW_MATRIX.encode("utf-8"),
        "Resource/Common/Script/Formula/Enhance.lua": VALID_ENHANCE_LUA.encode("utf-8"),
        "Resource/Common/Script/Formula/GetPrice.lua": VALID_PRICE_LUA.encode("utf-8"),
    }
    hashes: dict[str, str] = {}
    for rel, content in files.items():
        hashes[rel] = write_bytes(root, rel, content)
    if mode == "repo":
        write_bytes(root, "tools/templates/systemconfig.xml", VALID_SYSCONFIG.encode("utf-8"))
        write_bytes(root, "Resource/.gitkeep", b"")
    write_manifest(root, hashes)
    return hashes


def write_manifest(root: Path, hashes: dict[str, str]) -> Path:
    manifest = root / "overlay.sha256"
    lines = [f"{sha}  {rel}" for rel, sha in sorted(hashes.items())]
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def snapshot_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    snap: dict[str, tuple[int, int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for fname in filenames:
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if fpath.is_symlink():
                snap[rel] = (-1, -1, os.readlink(fpath))
            else:
                st = fpath.stat()
                snap[rel] = (st.st_size, st.st_mtime_ns, verifier.sha256_file(fpath))
    return snap


class TestOverlayIntegrityVerifier(unittest.TestCase):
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

    def test_01_missing_manifest_file_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            (root / "Resource/Common/Script/Formula/GetPrice.lua").unlink()
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 2)
            self.assertIn("Resource/Common/Script/Formula/GetPrice.lua", report["missing_files"])

    def test_02_single_byte_hash_tamper_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "Resource/Common/Script/Formula/GetPrice.lua", (VALID_PRICE_LUA + " ").encode("utf-8"))
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 2)
            self.assertEqual(report["hash_mismatches"][0]["code"], "HASH_MISMATCH")

    def test_03_malformed_manifest_line_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            manifest.write_text(manifest.read_text(encoding="utf-8") + "BADHEX kritika_test/x.xml\n", encoding="utf-8")
            report = verifier.verify_overlay(root, mode="repo")
            self.assertEqual(report["exit_code"], 2)
            self.assertTrue(any(m["code"] == "MANIFEST_FORMAT_ERROR" for m in report["hash_mismatches"]))

    def test_04_duplicate_manifest_entry_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            dup = f"{hashes['kritika_test/systemconfig.xml']}  kritika_test/systemconfig.xml\n"
            manifest.write_text(manifest.read_text(encoding="utf-8") + dup, encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 2)
            self.assertTrue(any(m["code"] == "MANIFEST_DUPLICATE_ENTRY" for m in report["hash_mismatches"]))

    def test_05_empty_manifest_blocks_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "overlay.sha256").write_text("\n", encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 2)
            self.assertEqual(report["hash_mismatches"][0]["code"], "MANIFEST_EMPTY")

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

    def test_09_shadow_dll_injection_in_kritika_test_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "kritika_test/d3d9_cheat.dll", b"MZ")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["unlisted_shadow_files"][0]["scope"], "kritika_test")

    def test_10_manifest_path_traversal_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            bad = f"{'a' * 64}  kritika_test/../evil.xml\n"
            manifest.write_text(manifest.read_text(encoding="utf-8") + bad, encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["path_bypass_findings"][0]["code"], "PATH_TRAVERSAL")
            self.assertEqual(report["summary"]["manifest_entries"], len(hashes))

    def test_11_manifest_backslash_and_ads_colon_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            manifest = root / "overlay.sha256"
            extra = f"{'a' * 64}  kritika_test\\a.xml\n{'b' * 64}  kritika_test/a.xml:stream\n"
            manifest.write_text(manifest.read_text(encoding="utf-8") + extra, encoding="utf-8")
            report = verifier.verify_overlay(root, mode="installed")
            self.assertEqual(report["exit_code"], 3)
            codes = {f["code"] for f in report["path_bypass_findings"]}
            self.assertEqual(codes, {"PATH_BACKSLASH_SEPARATOR", "PATH_ABSOLUTE_OR_DRIVE"})

    def test_12_symlink_bypass_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            outside = Path(td) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            os.symlink(outside, root / "kritika_test/fast_overlay/link.xml")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["path_bypass_findings"][0]["code"], "PATH_SYMLINK_BYPASS")

    def test_13_case_collision_shadow_file_blocks_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "Resource/Common/Script/Formula/enhance.lua", VALID_ENHANCE_LUA.encode("utf-8"))
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 3)
            self.assertEqual(report["path_bypass_findings"][0]["code"], "PATH_CASE_COLLISION")

    def test_14_xml_dtd_xxe_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Physx/>'
            hashes["kritika_test/profiles/p9/physx-144.xml"] = write_bytes(root, "kritika_test/profiles/p9/physx-144.xml", xxe)
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertEqual(report["semantic_violations"][0]["rule_id"], "XML_DTD_FORBIDDEN")

    def test_15_xml_systemconfig_resource_and_fov_cheat_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            bad = VALID_SYSCONFIG.replace('value="45"', 'value="160"').replace('value="fast_overlay"', 'value="C:\\cheat"')
            hashes["kritika_test/systemconfig.xml"] = write_bytes(root, "kritika_test/systemconfig.xml", bad.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertIn("XML_SYSTEMCONFIG_RESOURCE_HIJACK", rules)
            self.assertIn("XML_CAMERA_FOV_OUT_OF_BOUNDS", rules)

    def test_16_xml_droprule_injection_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            injected = '<?xml version="1.0" encoding="utf-16"?><allm><ItemDropRuleInfos><item id="999"/></ItemDropRuleInfos></allm>'
            rel = "kritika_test/fast_overlay/Database/DropRuleInfos.xml"
            hashes[rel] = write_bytes(root, rel, injected.encode("utf-16"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertEqual(report["semantic_violations"][0]["rule_id"], "XML_DROPRULE_INJECTION")

    def test_17_xml_physx_speedhack_and_combat_cheat_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            cheat = '<Physx><timestepinverse value="9999"/><GodMode value="true"/><AttackSpeed value="50.0"/></Physx>'
            rel = "kritika_test/profiles/p9/physx-144.xml"
            hashes[rel] = write_bytes(root, rel, cheat.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"XML_PHYSX_TIMESTEP_CHEAT", "XML_COMBAT_STAT_OUT_OF_BOUNDS"})

    def test_18_lua_sandbox_escape_and_enhance_cheat_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            cheat_lua = 'function GetEnhanceFee(i) os.execute("calc"); return 0 end\nfunction SoloEnhanceChanceBasisPoints() return 10000 end\n'
            rel = "Resource/Common/Script/Formula/Enhance.lua"
            hashes[rel] = write_bytes(root, rel, cheat_lua.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertIn("LUA_SANDBOX_ESCAPE", rules)
            self.assertIn("LUA_FORMULA_TAMPER_ENHANCE", rules)

    def test_19_json_turbo_traversal_and_hw_matrix_bounds_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            bad_turbo = json.dumps({"schema": "kritika-turbo-overlay.v3", "xml_files_processed": 1, "original_bytes": 1, "turbo_bytes": 1, "extras": ["../../evil.xml"]})
            bad_hw = json.dumps({"p": {"foreground": 9999}})
            hashes["kritika_test/fast_overlay_turbo/turbo_manifest.json"] = write_bytes(root, "kritika_test/fast_overlay_turbo/turbo_manifest.json", bad_turbo.encode("utf-8"))
            hashes["kritika_test/profiles/p9/hardware-matrix.json"] = write_bytes(root, "kritika_test/profiles/p9/hardware-matrix.json", bad_hw.encode("utf-8"))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            rules = {v["rule_id"] for v in report["semantic_violations"]}
            self.assertEqual(rules, {"JSON_TURBO_MANIFEST_INVALID", "JSON_HARDWARE_MATRIX_BOUNDS"})

    def test_20_sbf4_invalid_magic_blocks_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            rel = "kritika_test/fast_overlay_turbo/Database/Action.sbf4"
            hashes[rel] = write_bytes(root, rel, struct.pack("<IIII", 0xDEADBEEF, 8, 0, 0))
            write_manifest(root, hashes)
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 4)
            self.assertEqual(report["semantic_violations"][0]["rule_id"], "SBF_INVALID_MAGIC")

    def test_21_composite_multi_category_attack_blocks_exit_5(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_valid_fixture(root)
            write_bytes(root, "kritika_test/fast_overlay/Shadow.xml", b"<allm><GodMode value='true'/></allm>")
            write_bytes(root, "Resource/Common/Script/Formula/GetPrice.lua", b"function GetSellPrice() return math.huge end\n")
            report = verifier.verify_overlay(root, mode="prelaunch")
            self.assertEqual(report["exit_code"], 5)
            self.assertGreater(report["summary"]["hash_mismatch_count"], 0)
            self.assertGreater(report["summary"]["unlisted_shadow_count"], 0)
            self.assertGreater(report["summary"]["semantic_violation_count"], 0)

    def test_22_backup_journal_v2_valid_and_post_install_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hashes = build_valid_fixture(root)
            (root / "overlay.sha256").unlink()
            journal_path = root / "overlay-backups/20261231-000000-abcd/manifest.json"
            journal = {
                "version": 2,
                "root": str(root),
                "state": "installed",
                "files": [{"path": rel, "before": None, "after": sha} for rel, sha in sorted(hashes.items())],
                "createdDirectories": ["kritika_test", "Resource"],
            }
            write_bytes(root, journal_path.relative_to(root).as_posix(), json.dumps(journal).encode("utf-8"))
            ok_report = verifier.verify_overlay(root, backup_journal=journal_path, mode="installed")
            self.assertTrue(ok_report["ok"], ok_report)
            self.assertEqual(ok_report["exit_code"], 0)

            write_bytes(root, "Resource/Common/Script/Formula/GetPrice.lua", (VALID_PRICE_LUA + "--tamper\n").encode("utf-8"))
            tamper_report = verifier.verify_overlay(root, backup_journal=journal_path, mode="installed")
            self.assertEqual(tamper_report["exit_code"], 2)
            self.assertEqual(tamper_report["hash_mismatches"][0]["code"], "POST_INSTALL_TAMPER")

    def test_23_strict_readonly_invariant_and_cli_json_out(self) -> None:
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out_td:
            root = Path(td)
            build_valid_fixture(root)
            before = snapshot_tree(root)
            out_json = Path(out_td) / "report.json"
            proc = subprocess.run(
                [sys.executable, str(LAB_DIR / "overlay_integrity_verifier.py"), "--root", str(root), "--mode", "prelaunch", "--json-out", str(out_json)],
                capture_output=True, text=True, check=False,
            )
            after = snapshot_tree(root)
            self.assertEqual(before, after, "Verifier must never modify --root")
            self.assertEqual(proc.returncode, 0)
            stdout_data = json.loads(proc.stdout)
            file_data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(stdout_data, file_data)
            self.assert_schema(stdout_data)

    def test_24_real_repo_scan_performance_and_schema(self) -> None:
        report = verifier.verify_overlay(REPO_ROOT, mode="repo")
        self.assert_schema(report)
        self.assertLess(report["elapsed_ms"], 1500.0)
        self.assertEqual(report["summary"]["semantic_violation_count"], 0)


if __name__ == "__main__":
    unittest.main()
