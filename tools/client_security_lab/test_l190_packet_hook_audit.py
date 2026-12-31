#!/usr/bin/env python3
# 【模块职责】回归验证 packet_hook_audit.py 的 C/C++ 自然/紧凑双引擎填充洞检测与跨边界变异阻断。
# 【上游入口与下游输出】只读扫描仓库头文件及临时变异夹具，验证 CLI 退出码、JSON 报告与可选 g++ 核验。
# 【线程模型与不变量】仅依赖 Python 3 标准库 unittest 与临时目录，绝不修改存量 C/C++ 头文件。
# 【安全修改指南】严守 200 路零冲突写锁；新增审计规则须在本文件补充正反用例并确认全绿通过。
"""Regression tests for dual-engine C/C++ struct padding auditor (L190)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

LAB_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAB_DIR.parents[1]
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import packet_hook_audit as audit  # noqa: E402


class TestL190PacketHookAudit(unittest.TestCase):
    def test_zenith_exports_and_zero_hole_headers(self) -> None:
        exports = audit.audit_file(
            REPO_ROOT / "engine_physics_next/zenith_exports.h",
            rel_label="engine_physics_next/zenith_exports.h",
        )
        self.assertEqual(exports["unparsed_types"], [])
        holes = exports["padding_holes"]
        self.assertEqual(len(holes), 6)
        hole_index = {(h["struct"], h["kind"], h["field"]): (h["offset"], h["bytes"], h["line"]) for h in holes}
        self.assertEqual(hole_index[("KpuMovingHull", "internal", "center")], (12, 4, 119))
        self.assertEqual(hole_index[("KpuCameraPose", "internal", "fit")], (68, 4, 188))
        self.assertEqual(hole_index[("KpuDuelSpan", "tail", "<tail>")], (92, 4, 35))
        self.assertEqual(hole_index[("KpuCameraFrame", "tail", "<tail>")], (268, 4, 191))
        self.assertEqual(hole_index[("KpuCameraSchedule", "tail", "<tail>")], (28, 4, 233))
        self.assertEqual(hole_index[("KpuHudSprite", "tail", "<tail>")], (84, 4, 278))

        authored = audit.audit_file(
            REPO_ROOT / "engine_physics_next/kpu_authored_scene_layout.h",
            rel_label="engine_physics_next/kpu_authored_scene_layout.h",
        )
        self.assertEqual(authored["padding_holes"], [])
        self.assertEqual(authored["unparsed_types"], [])
        shard = next(s for s in authored["structs"] if s["name"] == "KpuAuthoredShard")
        self.assertEqual(shard["effective_size"], 1928)

        arena_api = audit.audit_file(
            REPO_ROOT / "native/p18_job_arena/arena_api.h",
            rel_label="native/p18_job_arena/arena_api.h",
        )
        self.assertEqual(arena_api["padding_holes"], [])
        facts = next(s for s in arena_api["structs"] if s["name"] == "P18JobFacts")
        self.assertEqual(facts["effective_size"], 40)
        offsets = {f["name"]: f["effective_offset"] for f in facts["fields"]}
        self.assertEqual((offsets["arena_water"], offsets["frame"], offsets["ray_visits"]), (16, 24, 32))

    def test_injected_two_byte_padding_mutation_and_pragma_pack_scope(self) -> None:
        mutated_header = (
            "#pragma once\n"
            "#include <stdint.h>\n"
            "typedef struct WireAttackPacket {\n"
            "    uint16_t opcode;\n"
            "    uint32_t skill_id;\n"
            "} WireAttackPacket;\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            header_path = Path(tmp) / "wire_mutated.h"
            json_out = Path(tmp) / "report.json"
            header_path.write_text(mutated_header, encoding="utf-8")
            rc = audit.main(["--repo-root", tmp, "--files", str(header_path), "--wire-protocol", "--json-out", str(json_out)])
            self.assertNotEqual(rc, 0)
            report = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "FAIL")
            self.assertEqual(len(report["violations"]), 1)
            v = report["violations"][0]
            self.assertEqual((v["struct"], v["field"], v["offset"], v["bytes"]), ("WireAttackPacket", "skill_id", 2, 2))

        packed_and_restored = (
            "#pragma pack(push, 1)\n"
            "typedef struct WirePackedOk {\n"
            "    uint16_t opcode;\n"
            "    uint32_t skill_id;\n"
            "} WirePackedOk;\n"
            "#pragma pack(pop)\n"
            "typedef struct AfterPopNatural {\n"
            "    uint16_t tag;\n"
            "    uint32_t payload_len;\n"
            "} AfterPopNatural;\n"
        )
        rep = audit.audit_source(packed_and_restored, label="pack_scope.h")
        by_name = {s["name"]: s for s in rep["structs"]}
        self.assertEqual(by_name["WirePackedOk"]["effective_size"], 6)
        self.assertEqual(by_name["WirePackedOk"]["padding_holes"], [])
        self.assertEqual(by_name["AfterPopNatural"]["effective_size"], 8)
        self.assertEqual(len(by_name["AfterPopNatural"]["padding_holes"]), 1)
        hole = by_name["AfterPopNatural"]["padding_holes"][0]
        self.assertEqual((hole["field"], hole["offset"], hole["bytes"]), ("payload_len", 2, 2))

    def test_arena_frame_dul1_wire_divergence_and_nested_structs(self) -> None:
        rep = audit.audit_file(
            REPO_ROOT / "zenith/physics/arena_frame.hpp",
            rel_label="zenith/physics/arena_frame.hpp",
        )
        self.assertEqual(rep["unparsed_types"], [])
        by_name = {s["name"]: s for s in rep["structs"]}
        frame = by_name["Frame"]
        self.assertEqual((frame["effective_size"], frame["packed_size"]), (304, 300))
        left_field = next(f for f in frame["fields"] if f["name"] == "left")
        self.assertEqual((left_field["effective_offset"], left_field["packed_offset"], left_field["padding_before"]), (48, 44, 4))
        self.assertEqual(len(rep["wire_divergences"]), 1)
        div = rep["wire_divergences"][0]
        self.assertEqual((div["struct"], div["wire_protocol"], div["wire_bytes"]), ("zenith::duel::Frame", "DUL1", 304))
        self.assertEqual((div["memory_size"], div["packed_payload_size"], div["magic_header_bytes"]), (304, 300, 4))
        diff_fields = {d["field"]: d["delta_from_packed"] for d in div["field_offset_diffs"]}
        self.assertEqual(diff_fields, {"left": 4, "right": 4})

    def test_unparsed_type_warning_not_silently_skipped(self) -> None:
        snippet = (
            "struct MacroTemplateCase {\n"
            "    uint32_t header;\n"
            "    CustomTemplate<4> payload;\n"
            "    uint8_t dyn_buf[UNKNOWN_MACRO_LEN];\n"
            "};\n"
        )
        rep = audit.audit_source(snippet, label="macro_case.hpp")
        self.assertEqual(len(rep["unparsed_types"]), 2)
        flagged = {(u["struct"], u["field"], u["reason"]) for u in rep["unparsed_types"]}
        self.assertEqual(
            flagged,
            {
                ("MacroTemplateCase", "payload", "unparsed_type"),
                ("MacroTemplateCase", "dyn_buf", "unparsed_type"),
            },
        )

    def test_cli_baseline_and_optional_gpp_cross_verification(self) -> None:
        use_gpp = shutil.which("g++") is not None
        args = ["--repo-root", str(REPO_ROOT)]
        if use_gpp:
            args.append("--verify-with-gpp")
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "baseline_report.json"
            args.extend(["--json-out", str(out_path)])
            rc = audit.main(args)
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["violations"], [])
            if use_gpp:
                for file_rep in payload["files"]:
                    self.assertTrue(file_rep["gpp_verification"]["matched"], file_rep["file"])


if __name__ == "__main__":
    unittest.main()
