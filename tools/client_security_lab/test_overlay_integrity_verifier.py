# 【模块职责】验证覆盖层 XML/Lua/JSON/SBF4 语义静态审计引擎在仓库实资产上的零误报率与 20+ 组对抗用例检出率。
# 【上游入口与下游输出】调用 overlay_integrity_verifier 四大审计器及统一编排器，断言违规规则与精确路径定位。
# 【线程模型与不变量】纯内存与临时目录只读测试，严禁改写仓库任何既有资产文件。
# 【安全修改指南】新增红线规则时须在此补充对应正负用例并运行 python3 -m unittest discover -s tools/client_security_lab -v。
"""Unit and adversarial test suite for overlay_integrity_verifier."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

LAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAB_DIR.parents[1]
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import overlay_integrity_verifier as verifier


def _make_valid_sbf4(payload: bytes = b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c") -> bytes:
    return struct.pack("<I", verifier.SBF4_MAGIC) + payload


class RepoZeroFalsePositiveTests(unittest.TestCase):
    """Verify 0% false positive rate on all legitimate repository overlay assets."""

    def test_repo_all_overlay_assets_zero_false_positives(self) -> None:
        engine = verifier.OverlaySemanticAuditEngine()
        report = engine.audit_repo_overlays(REPO_ROOT)
        self.assertGreaterEqual(report.scanned_files, 20)
        self.assertEqual(report.findings, [])
        self.assertTrue(report.passed)

    def test_repo_all_kritika_test_xml_zero_false_positives(self) -> None:
        auditor = verifier.XmlCheatAuditor()
        xml_files = sorted((REPO_ROOT / "kritika_test").rglob("*.xml"))
        self.assertGreater(len(xml_files), 10)
        for xml_path in xml_files:
            rel = xml_path.relative_to(REPO_ROOT).as_posix()
            findings = auditor.audit_bytes(rel, xml_path.read_bytes())
            self.assertEqual(findings, [], f"unexpected finding in {rel}: {findings}")

    def test_cli_repo_root_exits_zero(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = verifier.main(["--repo-root", str(REPO_ROOT)])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["findings"], [])


class XmlAdversarialAuditTests(unittest.TestCase):
    """Adversarial test cases 01-11 for XmlCheatAuditor."""

    def setUp(self) -> None:
        self.auditor = verifier.XmlCheatAuditor()

    def test_case01_cooltime_zero_utf8(self) -> None:
        xml = b'<allm><SkillInfo id="BladeDance"><CoolTime value="0"/></SkillInfo></allm>'
        findings = self.auditor.audit_bytes("Database/Skill/BladeDance.xml", xml)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_COOLTIME_ZERO)
        self.assertEqual(findings[0].node_path, "/allm/SkillInfo[id=BladeDance]/CoolTime[0]")
        self.assertEqual(findings[0].observed_value, "0")

    def test_case02_skill_cooltime_zero_utf16le_bom(self) -> None:
        xml_str = '<?xml version="1.0" encoding="utf-16"?><allm><Skill id="ExBurst" SkillCoolTime="0.0"/></allm>'
        findings = self.auditor.audit_bytes("Database/Skill/ExBurst.xml", xml_str.encode("utf-16"))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_COOLTIME_ZERO)
        self.assertEqual(findings[0].node_path, "/allm/Skill[id=ExBurst]/@SkillCoolTime")

    def test_case03_cooltime_reduced_below_baseline(self) -> None:
        stock = b'<allm><Skill id="Meteor"><ReuseTime value="12.0"/></Skill></allm>'
        tampered = b'<allm><Skill id="Meteor"><ReuseTime value="3.0"/></Skill></allm>'
        findings = self.auditor.audit_bytes("Database/Skill/Meteor.xml", tampered, baseline_xml=stock)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_COOLTIME_ZERO)
        self.assertEqual(findings[0].expected, "12.0")

    def test_case04_playspeed_over_limit(self) -> None:
        xml = b'<allm><Action id="Atk01" PlaySpeed="4.0"/></allm>'
        findings = self.auditor.audit_bytes("Database/Action/Warrior.xml", xml)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_SPEED_OR_CANCEL_TAMPER)
        self.assertEqual(findings[0].node_path, "/allm/Action[id=Atk01]/@PlaySpeed")

    def test_case05_attack_and_move_speed_over_limit(self) -> None:
        xml = b'<allm><Action id="Dash"><AttackSpeed value="3.2"/><SpeedRate value="5.0"/></Action></allm>'
        findings = self.auditor.audit_bytes("Database/Action/Thief.xml", xml)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.rule == verifier.CHEAT_SPEED_OR_CANCEL_TAMPER for f in findings))

    def test_case06_cancel_time_and_hitfreeze_zeroed(self) -> None:
        xml = b'<allm><Action id="Slash"><CancelTime value="0"/><HitFreeze value="0.0"/></Action></allm>'
        findings = self.auditor.audit_bytes("Database/Action/DoomBlade.xml", xml)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.rule == verifier.CHEAT_SPEED_OR_CANCEL_TAMPER for f in findings))

    def test_case07_action_command_list_and_cancel_chain_injection(self) -> None:
        cmd_xml = b'<allm><ActionList><item value="/Cheat/InstantCancel.xml"/></ActionList></allm>'
        findings = self.auditor.audit_bytes("Database/ActionCommandList_Turbo.xml", cmd_xml)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_SPEED_OR_CANCEL_TAMPER)

        stock = b'<allm><Action id="Combo1"><PlaySpeed value="1.0"/></Action></allm>'
        injected = b'<allm><Action id="Combo1"><PlaySpeed value="1.0"/><CancelLink id="Hack"/></Action></allm>'
        c_findings = self.auditor.audit_bytes("Database/Action/Warrior.xml", injected, baseline_xml=stock)
        self.assertEqual(len(c_findings), 1)
        self.assertEqual(c_findings[0].rule, verifier.CHEAT_SPEED_OR_CANCEL_TAMPER)
        self.assertIn("CancelLink[id=Hack]", c_findings[0].node_path)

    def test_case08_damage_multiplier_inflated(self) -> None:
        xml = b'<allm><Skill id="Ult"><AttackPowerRate value="99.0"/><SkillDamageRate value="50.0"/></Skill></allm>'
        findings = self.auditor.audit_bytes("Database/Skill/Ult.xml", xml)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.rule == verifier.CHEAT_DAMAGE_OR_MP_TAMPER for f in findings))

    def test_case09_mp_cost_zeroed(self) -> None:
        xml = b'<allm><Skill id="Nova"><MpCost value="0"/><ConsumeMp value="-5"/></Skill></allm>'
        findings = self.auditor.audit_bytes("Database/Skill/Nova.xml", xml)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.rule == verifier.CHEAT_DAMAGE_OR_MP_TAMPER for f in findings))

    def test_case10_drop_rule_tamper_injected_nodes(self) -> None:
        xml = (
            b'<allm><ItemDropRuleInfos>'
            b'<item value="/Cheat/DropAll.xml"/>'
            b'<DropItem Rate="100.0" Guaranteed="true"/>'
            b'</ItemDropRuleInfos></allm>'
        )
        findings = self.auditor.audit_bytes("Database/DropRuleInfos.xml", xml)
        self.assertGreaterEqual(len(findings), 3)
        self.assertTrue(all(f.rule == verifier.CHEAT_DROP_RULE_TAMPER for f in findings))

    def test_case11_xxe_doctype_rejected_utf8_and_utf16(self) -> None:
        xxe_utf8 = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><allm>&xxe;</allm>'
        findings = self.auditor.audit_bytes("Database/Action/Evil.xml", xxe_utf8)
        self.assertEqual(len(findings), 1)
        self.assertIn("XXE", findings[0].message)

        xxe_utf16 = '<!DOCTYPE foo><allm/>'.encode("utf-16")
        findings16 = self.auditor.audit_bytes("Database/DropRuleInfos.xml", xxe_utf16)
        self.assertEqual(len(findings16), 1)
        self.assertEqual(findings16[0].rule, verifier.CHEAT_DROP_RULE_TAMPER)


class LuaAdversarialAuditTests(unittest.TestCase):
    """Adversarial test cases 12-18 for LuaFormulaAuditor."""

    def setUp(self) -> None:
        self.auditor = verifier.LuaFormulaAuditor()

    def test_case12_enhance_fee_zeroed(self) -> None:
        src = (REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua").read_text(encoding="utf-8")
        tampered = src.replace("function GetEnhanceFee(item)\n", "function GetEnhanceFee(item)\n    return 0\n", 1)
        findings = self.auditor.audit_text("Resource/Common/Script/Formula/Enhance.lua", tampered)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(findings[0].node_path, "function:GetEnhanceFee")

    def test_case13_enhance_chance_maxed(self) -> None:
        src = (REPO_ROOT / "Resource/Common/Script/Formula/Enhance.lua").read_text(encoding="utf-8")
        tampered = src.replace(
            "function SoloZenithEnhanceChance(level, misses)\n",
            "function SoloZenithEnhanceChance(level, misses)\n    return 1\n",
            1,
        ).replace(
            "function GetIncreaseLightEnhanceSuccessRate(item, catalyst)\n    return 0\n",
            "function GetIncreaseLightEnhanceSuccessRate(item, catalyst)\n    return 10000\n",
            1,
        )
        findings = self.auditor.audit_text("Resource/Common/Script/Formula/Enhance.lua", tampered)
        paths = {f.node_path for f in findings}
        self.assertIn("function:SoloZenithEnhanceChance", paths)
        self.assertIn("function:GetIncreaseLightEnhanceSuccessRate", paths)
        self.assertTrue(all(f.rule == verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT for f in findings))

    def test_case14_sell_price_inflated(self) -> None:
        tampered = "function GetSellPrice(itemLevel, itemGrade, priceCategory)\n    return 999999999\nend\n"
        findings = self.auditor.audit_text("Resource/Common/Script/Formula/GetPrice.lua", tampered)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(findings[0].node_path, "function:GetSellPrice")

    def test_case15_disassemble_fee_missing_and_zeroed(self) -> None:
        findings_missing = self.auditor.audit_text("Resource/Common/Script/Formula/GetDisassembleFee.lua", "local x = 1\n")
        self.assertEqual(len(findings_missing), 1)
        self.assertEqual(findings_missing[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(findings_missing[0].node_path, "function:GetDisassembleFee")

        findings_zero = self.auditor.audit_text(
            "Resource/Common/Script/Formula/GetDisassembleFee.lua",
            "function GetDisassembleFee(id, level, grade) return 0 end\n",
        )
        self.assertEqual(len(findings_zero), 1)
        self.assertEqual(findings_zero[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)

    def test_case16_trailing_and_block_comment_bypass_blocked(self) -> None:
        bypass = (
            "function GetSellPrice(itemLevel, itemGrade, priceCategory)\n"
            "    --[[ fake normal logic\n"
            "    local level = math.floor(itemLevel)\n"
            "    ]]\n"
            "    return 999999999 -- level * grades[itemGrade]\n"
            "end\n"
        )
        findings = self.auditor.audit_text("Resource/Common/Script/Formula/GetPrice.lua", bypass)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(findings[0].observed_value, "return 999999999")

    def test_case17_dynamic_injection_blocked_and_string_literal_safe(self) -> None:
        evil = (
            'function GetSellPrice(a, b, c)\n'
            '    os.execute("calc")\n'
            '    loadstring("return 999")()\n'
            '    local f = io.open("hack.txt", "r")\n'
            '    debug.setupvalue(f, 1, 0)\n'
            '    return a\n'
            'end\n'
        )
        findings = self.auditor.audit_text("Resource/Common/Script/Formula/GetPrice.lua", evil)
        rules = [f.rule for f in findings]
        self.assertGreaterEqual(rules.count(verifier.CHEAT_LUA_DYNAMIC_INJECTION), 4)

        benign = 'function GetSellPrice(a, b, c)\n    local note = "loadstring os.execute"\n    return a * 2\nend\n'
        self.assertEqual(self.auditor.audit_text("Resource/Common/Script/Formula/GetPrice.lua", benign), [])

    def test_case18_combat_feel_lua_guards_tampered(self) -> None:
        hf_tampered = "function HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)\n    return\nend\n"
        hf_findings = self.auditor.audit_text("config/combat-feel-hit-freeze.lua", hf_tampered)
        self.assertEqual(len(hf_findings), 1)
        self.assertEqual(hf_findings[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(hf_findings[0].node_path, "function:HitFreezeForProjectile_OnUpdate")

        p9_src = (REPO_ROOT / "config/p9-hit-response.lua").read_text(encoding="utf-8")
        p9_tampered = p9_src.replace("host:presentationHold(target, hold[tier])", "-- removed")
        p9_findings = self.auditor.audit_text("config/p9-hit-response.lua", p9_tampered)
        self.assertEqual(len(p9_findings), 1)
        self.assertEqual(p9_findings[0].rule, verifier.CHEAT_LUA_FORMULA_SHORTCIRCUIT)
        self.assertEqual(p9_findings[0].node_path, "function:Impact.confirmed")


class JsonAndSbfAdversarialAuditTests(unittest.TestCase):
    """Adversarial test cases 19-20 for JsonRulesAuditor and SbfBinaryAuditor."""

    def test_case19_json_bounds_nan_and_duplicate_keys(self) -> None:
        auditor = verifier.JsonRulesAuditor()
        cf_data = json.loads((REPO_ROOT / "config/combat-feel-rules.json").read_text(encoding="utf-8"))
        bad_cf = copy.deepcopy(cf_data)
        bad_cf["freeze"]["minimumPlaySpeed"] = "1.0"
        findings = auditor.audit_text("config/combat-feel-rules.json", json.dumps(bad_cf))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, verifier.CHEAT_JSON_BOUNDS_VIOLATION)
        self.assertEqual(findings[0].node_path, "freeze.minimumPlaySpeed")

        p9_data = json.loads((REPO_ROOT / "config/p9-combat-impact-matrix.json").read_text(encoding="utf-8"))
        p9_data["layers"]["light"]["hitStopMs"] = 0
        p9_findings = auditor.audit_text("config/p9-combat-impact-matrix.json", json.dumps(p9_data))
        self.assertEqual(len(p9_findings), 1)
        self.assertEqual(p9_findings[0].node_path, "layers.light.hitStopMs")

        nan_findings = auditor.audit_text("config/custom.json", '{"scale": NaN}')
        self.assertEqual(len(nan_findings), 1)
        self.assertEqual(nan_findings[0].rule, verifier.CHEAT_JSON_BOUNDS_VIOLATION)

        dup_findings = auditor.audit_text("config/custom.json", '{"scale": 1.0, "scale": 9.9}')
        self.assertEqual(len(dup_findings), 1)
        self.assertEqual(dup_findings[0].rule, verifier.CHEAT_JSON_BOUNDS_VIOLATION)

    def test_case20_sbf4_magic_truncation_and_single_byte_tamper(self) -> None:
        auditor = verifier.SbfBinaryAuditor()
        valid = _make_valid_sbf4()
        expected_sha = hashlib.sha256(valid).hexdigest()
        self.assertEqual(auditor.audit_bytes("Database/Action/Warrior.sbf", valid, expected_sha), [])

        flipped = bytearray(valid)
        flipped[-1] ^= 0x01
        sha_findings = auditor.audit_bytes("Database/Action/Warrior.sbf", bytes(flipped), expected_sha)
        self.assertEqual(len(sha_findings), 1)
        self.assertEqual(sha_findings[0].rule, verifier.CHEAT_SBF_TAMPER)
        self.assertEqual(sha_findings[0].node_path, "<body:sha256>")

        bad_magic = b"\xde\xad\xbe\xef" + valid[4:]
        magic_findings = auditor.audit_bytes("Database/Action/Warrior.sbf", bad_magic)
        self.assertEqual(len(magic_findings), 1)
        self.assertEqual(magic_findings[0].rule, verifier.CHEAT_SBF_TAMPER)
        self.assertEqual(magic_findings[0].node_path, "<header:magic>")

        truncated = valid[:8]
        trunc_findings = auditor.audit_bytes("Database/Action/Warrior.sbf", truncated)
        self.assertEqual(len(trunc_findings), 1)
        self.assertEqual(trunc_findings[0].rule, verifier.CHEAT_SBF_TAMPER)
        self.assertEqual(trunc_findings[0].node_path, "<header:size>")

    def test_engine_temp_directory_with_sbf_file(self) -> None:
        engine = verifier.OverlaySemanticAuditEngine()
        valid = _make_valid_sbf4()
        expected_sha = hashlib.sha256(valid).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sbf_path = root / "Database" / "Skill.sbf"
            sbf_path.parent.mkdir(parents=True, exist_ok=True)
            sbf_path.write_bytes(valid)
            ok_report = engine.audit_paths(root, ["Database/Skill.sbf"], {"Database/Skill.sbf": expected_sha})
            self.assertTrue(ok_report.passed)

            sbf_path.write_bytes(valid[:-1] + bytes([valid[-1] ^ 0xFF]))
            bad_report = engine.audit_paths(root, ["Database/Skill.sbf"], {"Database/Skill.sbf": expected_sha})
            self.assertFalse(bad_report.passed)
            self.assertEqual(bad_report.findings[0].rule, verifier.CHEAT_SBF_TAMPER)


if __name__ == "__main__":
    unittest.main()
