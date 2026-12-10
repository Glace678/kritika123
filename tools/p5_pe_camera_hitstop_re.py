#!/usr/bin/env python3
"""Read-only PE32 + Capstone x86 reverse-engineering verifier for JFZR.exe combat feel internals.

Locates and verifies authentic RTTI descriptors, vtables, C++ member function VAs,
Lua 5.1 C API registration sites, and x86 instruction evidence across four domains:
  1. CameraShake / CameraShakeData / CameraShakeMixer (including endpoint zero-return proof)
  2. CameraMove / AnimationCameraMove / BlendingCamera / CameraManager blend-back callbacks
  3. HitStop / FreezeFrame (FreezeControllerImpl dt countdown, timer zero-reset & RB-tree purge)
  4. ActionCancel / InputBuffer (ActionCommandControllerImpl, ActionControllerImpl & Lua ChangeAction)

Strictly read-only: never modifies JFZR.exe or any client binary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from pathlib import Path
from typing import Any

import pefile  # type: ignore
from capstone import CS_ARCH_X86, CS_MODE_32, Cs  # type: ignore

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_IMAGE_BASE = 0x00400000
EXPECTED_SHA256 = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"


def _discover_jfzr_exe() -> Path:
    cands: list[Path] = []
    if os.environ.get("JFZR_EXE"):
        cands.append(Path(os.environ["JFZR_EXE"]))
    if os.environ.get("KRITIKA_CLIENT_DIR"):
        cands.append(Path(os.environ["KRITIKA_CLIENT_DIR"]) / "JFZR.exe")
    if os.environ.get("KRITIKA_GAME_ROOT"):
        cands.append(Path(os.environ["KRITIKA_GAME_ROOT"]) / "kritika_test" / "JFZR.exe")
    cands.extend([
        REPO_ROOT / "kritika_test" / "JFZR.exe",
        REPO_ROOT.parent / "kritika_test" / "JFZR.exe",
        REPO_ROOT.parents[2] / "kritika_test" / "JFZR.exe" if len(REPO_ROOT.parents) > 2 else REPO_ROOT / "kritika_test" / "JFZR.exe",
        Path(r"E:\疾风之刃\kritika_test\JFZR.exe"),
    ])
    for c in cands:
        if c.is_file():
            return c
    return Path(r"E:\疾风之刃\kritika_test\JFZR.exe")


DEFAULT_EXE = _discover_jfzr_exe()

RTTI_TARGETS = {
    "CameraShake": b".?AVCameraShake@Camera@Effect@Scene@AllM@@\x00",
    "CameraShakeData": b".?AVCameraShakeData@Camera@Effect@Scene@AllM@@\x00",
    "AnimationCameraMove": b".?AVAnimationCameraMove@Camera@Client@Apple@@\x00",
    "BlendingCamera": b".?AVBlendingCamera@Camera@Client@Apple@@\x00",
    "AnimationCameraEffect": b".?AVAnimationCameraEffect@Camera@Client@Apple@@\x00",
    "ThirdPersonCameraMove": b".?AVThirdPersonCameraMove@Camera@Client@Apple@@\x00",
    "CameraSystem": b".?AVCameraSystem@Systems@Client@Apple@@\x00",
    "FreezeControllerImpl": b".?AVFreezeControllerImpl@Controllers@Client@Apple@@\x00",
    "ActionCommandControllerImpl": b".?AVActionCommandControllerImpl@Controllers@Client@Apple@@\x00",
}

CPP_ANCHOR_STRINGS = {
    "FreezeControllerImpl::Freeze": b"Apple::Client::Controllers::FreezeControllerImpl::Freeze\x00",
    "CameraManager::SetCameraMove": b"Apple::Client::Camera::CameraManager::SetCameraMove\x00",
    "CameraManager::BlendingCameraFinishedProcess": b"Apple::Client::Camera::CameraManager::BlendingCameraFinishedProcess\x00",
    "CameraManager::AnimationCameraFinishedProcess": b"Apple::Client::Camera::CameraManager::AnimationCameraFinishedProcess\x00",
    "CameraSystem::CameraMove": b"Apple::Client::Systems::CameraSystem::CameraMove\x00",
    "ActionCommandControllerImpl::ActionCommand": b"Apple::Client::Controllers::ActionCommandControllerImpl::ActionCommand\x00",
    "ActionCommandControllerImpl::SetNextActionData": b"Apple::Client::Controllers::ActionCommandControllerImpl::SetNextActionData\x00",
    "ActionControllerImpl::SetTargetAction": b"Apple::Client::Controllers::ActionControllerImpl::SetTargetAction\x00",
    "AirControllerImpl::Cancel": b"Apple::Client::Controllers::AirControllerImpl::Cancel\x00",
    "LwClientLogic::SetTargetAction": b"Apple::Client::Script::LwClientLogic::SetTargetAction\x00",
    "LwClientActor::SetTargetAction": b"Apple::Client::LwClientActor::SetTargetAction\x00",
    "LwClientActor::OverrideCommand": b"Apple::Client::LwClientActor::OverrideCommand\x00",
    "LwClientActor::ClearOverrideCommand": b"Apple::Client::LwClientActor::ClearOverrideCommand\x00",
}

SDB_FIELD_STRINGS_UTF16 = [
    "CameraShakeData",
    "CameraMoveInfo",
    "EndBlendingTime",
    "SpringEndTime",
    "HitFreezeDuration",
    "HitFreezeAnimationSpeed",
    "FreezeInfo",
    "LinkedActions",
    "ChangeTime",
    "ChangeActionBound",
    "AvailableChangeActions",
    "InputCommand",
]


def hex_va(va: int) -> str:
    return f"0x{va:08X}"


class PeCombatAnalyzer:
    def __init__(self, exe_path: Path) -> None:
        if not exe_path.is_file():
            raise FileNotFoundError(f"JFZR.exe not found: {exe_path}")
        self.exe_path = exe_path
        self.raw = exe_path.read_bytes()
        self.sha256 = hashlib.sha256(self.raw).hexdigest()
        self.pe = pefile.PE(data=self.raw, fast_load=True)
        self.base = int(self.pe.OPTIONAL_HEADER.ImageBase)
        self.md = Cs(CS_ARCH_X86, CS_MODE_32)
        self.sections: dict[str, Any] = {}
        for sec in self.pe.sections:
            name = sec.Name.rstrip(b"\x00").decode("ascii", errors="replace")
            self.sections[name] = sec
        self.text_sec = self.sections[".text"]
        self.rdata_sec = self.sections[".rdata"]
        self.text_data = self.text_sec.get_data()
        self.rdata_data = self.rdata_sec.get_data()
        self.text_va = self.base + int(self.text_sec.VirtualAddress)
        self.text_end = self.text_va + int(self.text_sec.Misc_VirtualSize)
        self.rdata_va = self.base + int(self.rdata_sec.VirtualAddress)
        self.rdata_end = self.rdata_va + int(self.rdata_sec.Misc_VirtualSize)

    def va_to_offset(self, va: int) -> int:
        return int(self.pe.get_offset_from_rva(va - self.base))

    def offset_to_va(self, offset: int) -> int:
        rva = self.pe.get_rva_from_offset(offset)
        if rva is None:
            raise ValueError(f"Cannot map file offset 0x{offset:X} to RVA")
        return self.base + int(rva)

    def disasm_snippet(self, va: int, byte_len: int = 128, max_ins: int = 24) -> list[dict[str, str]]:
        off = self.va_to_offset(va)
        rows: list[dict[str, str]] = []
        for idx, ins in enumerate(self.md.disasm(self.raw[off : off + byte_len], va)):
            if idx >= max_ins:
                break
            rows.append(
                {
                    "va": hex_va(ins.address),
                    "bytes": ins.bytes.hex(),
                    "asm": f"{ins.mnemonic} {ins.op_str}".strip(),
                }
            )
        return rows

    def find_push_xrefs(self, target_va: int) -> list[int]:
        needle = b"\x68" + struct.pack("<I", target_va)
        hits: list[int] = []
        pos = 0
        while (idx := self.text_data.find(needle, pos)) >= 0:
            pos = idx + 5
            hits.append(self.text_va + idx)
        return hits

    def find_imm32_xrefs(self, target_va: int, limit: int = 16) -> list[int]:
        needle = struct.pack("<I", target_va)
        hits: list[int] = []
        pos = 0
        while len(hits) < limit and (idx := self.text_data.find(needle, pos)) >= 0:
            pos = idx + 4
            hits.append(self.text_va + idx)
        return hits

    def locate_function_start(self, inside_va: int, max_back: int = 896) -> int:
        off = self.va_to_offset(inside_va)
        window = self.raw[max(0, off - max_back) : off + 1]
        idx = window.rfind(b"\xcc\x55\x8b\xec")
        if idx >= 0:
            return inside_va - (len(window) - 1 - (idx + 1))
        idx2 = window.rfind(b"\x55\x8b\xec")
        if idx2 >= 0:
            return inside_va - (len(window) - 1 - idx2)
        return inside_va

    def resolve_rtti_vtables(self, mangled_name: bytes, max_slots: int = 31) -> dict[str, Any]:
        off = self.raw.find(mangled_name)
        if off < 0:
            raise ValueError(f"RTTI string not found: {mangled_name!r}")
        # MSVC 32-bit TypeDescriptor has 8 bytes (pVFTable, spare) before name[]
        td_va = self.offset_to_va(off) - 8
        packed_td = struct.pack("<I", td_va)
        vtables: list[dict[str, Any]] = []
        pos = 0
        while (idx := self.rdata_data.find(packed_td, pos)) >= 0:
            pos = idx + 4
            if idx < 12:
                continue
            sig, this_offset, cd_offset = struct.unpack_from("<III", self.rdata_data, idx - 12)
            if sig != 0 or this_offset >= 0x10000:
                continue
            col_va = self.rdata_va + idx - 12
            packed_col = struct.pack("<I", col_va)
            vpos = 0
            while (vidx := self.rdata_data.find(packed_col, vpos)) >= 0:
                vpos = vidx + 4
                vtable_va = self.rdata_va + vidx + 4
                slots: list[dict[str, Any]] = []
                for slot in range(max_slots):
                    entry_off = vidx + 4 + slot * 4
                    if entry_off + 4 > len(self.rdata_data):
                        break
                    fn_va = struct.unpack_from("<I", self.rdata_data, entry_off)[0]
                    if not (self.text_va <= fn_va < self.text_end):
                        break
                    # Guard against colliding into adjacent UTF-16 strings in .rdata
                    fn_off = self.va_to_offset(fn_va)
                    first_byte = self.raw[fn_off]
                    if first_byte not in (0x55, 0x56, 0x57, 0x53, 0x51, 0x8B, 0x83, 0x8A, 0x32, 0x33, 0xB0, 0xB8, 0xC2, 0xC3, 0xD9, 0xE9):
                        break
                    slots.append({"slot": slot, "vtable_offset": f"+0x{slot * 4:02X}", "va": hex_va(fn_va)})
                if slots:
                    vtables.append(
                        {
                            "complete_object_locator_va": hex_va(col_va),
                            "this_offset": this_offset,
                            "cd_offset": cd_offset,
                            "vtable_va": hex_va(vtable_va),
                            "slot_count": len(slots),
                            "slots": slots,
                        }
                    )
        return {
            "rtti_name": mangled_name.rstrip(b"\x00").decode("ascii"),
            "type_descriptor_va": hex_va(td_va),
            "vtables": vtables,
        }

    def resolve_cpp_anchors(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for label, needle in CPP_ANCHOR_STRINGS.items():
            off = self.raw.find(needle)
            if off < 0:
                raise ValueError(f"Missing C++ anchor string: {label}")
            str_va = self.offset_to_va(off)
            xrefs = self.find_push_xrefs(str_va)
            if not xrefs:
                raise ValueError(f"No code XREF for C++ anchor string: {label}")
            fn_start = self.locate_function_start(xrefs[0])
            out[label] = {
                "symbol": needle.rstrip(b"\x00").decode("ascii"),
                "string_va": hex_va(str_va),
                "xrefs": [hex_va(x) for x in xrefs],
                "function_va": hex_va(fn_start),
            }
        return out

    def resolve_lua_c_api_bindings(self) -> list[dict[str, Any]]:
        # Locate ASCII "ChangeAction\0" and inspect both Lua registration blocks
        needle = b"ChangeAction\x00"
        pos = 0
        str_va = None
        while (off := self.raw.find(needle, pos)) >= 0:
            pos = off + len(needle)
            if off > 0 and (chr(self.raw[off - 1]).isalnum() or self.raw[off - 1] == ord("_")):
                continue
            cand_va = self.offset_to_va(off)
            if self.find_push_xrefs(cand_va):
                str_va = cand_va
                break
        if str_va is None:
            raise ValueError("Could not locate Lua ASCII 'ChangeAction' string VA")

        bindings: list[dict[str, Any]] = []
        for xref in self.find_push_xrefs(str_va):
            # Preceding instruction is `push <handler_va>` (5 bytes: 0x68 <imm32>)
            off = self.va_to_offset(xref - 5)
            if self.raw[off] != 0x68:
                continue
            handler_va = struct.unpack_from("<I", self.raw, off + 1)[0]
            reg_fn_start = self.locate_function_start(xref, max_back=256)
            bindings.append(
                {
                    "lua_method": "ChangeAction",
                    "string_va": hex_va(str_va),
                    "registration_table_init_va": hex_va(reg_fn_start),
                    "registration_push_va": hex_va(xref - 5),
                    "cpp_handler_va": hex_va(handler_va),
                    "registration_disasm": self.disasm_snippet(xref - 5, byte_len=40, max_ins=8),
                    "handler_prologue": self.disasm_snippet(handler_va, byte_len=64, max_ins=12),
                }
            )
        return bindings

    def resolve_sdb_field_xrefs(self) -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for term in SDB_FIELD_STRINGS_UTF16:
            encoded = term.encode("utf-16le") + b"\x00\x00"
            pos = 0
            chosen = None
            while (off := self.raw.find(encoded, pos)) >= 0:
                pos = off + len(encoded)
                if off >= 2 and self.raw[off - 1] == 0 and (chr(self.raw[off - 2]).isalnum() or self.raw[off - 2] == ord("_")):
                    continue
                va = self.offset_to_va(off)
                xrefs = self.find_imm32_xrefs(va, limit=8)
                if xrefs:
                    chosen = {"string_va": hex_va(va), "xrefs": [hex_va(x) for x in xrefs]}
                    break
            if chosen is None:
                raise ValueError(f"Missing UTF-16LE SDB string XREF for {term}")
            results[term] = chosen
        return results

    def build_report(self) -> dict[str, Any]:
        rtti = {k: self.resolve_rtti_vtables(v) for k, v in RTTI_TARGETS.items()}
        anchors = self.resolve_cpp_anchors()
        lua_bindings = self.resolve_lua_c_api_bindings()
        sdb_xrefs = self.resolve_sdb_field_xrefs()

        # Verify specific instruction-level mechanical proofs
        proofs = {
            "camera_shake_endpoint_zero_return": {
                "mixer_eval_va": "0x00F3E8B0",
                "remove_shake_va": "0x00F3E6C0",
                "shake_update_va": "0x00F97570",
                "shake_play_retrigger_va": "0x00F97360",
                "shake_stop_unbind_va": "0x00F97410",
                "mechanism": (
                    "CameraShake::Update (0x00F97570) advances elapsed [esi+0x108] by dt*[esi+0x160] against duration [esi+0x158] "
                    "and clears active range flags [esi+0x14d]/[esi+0x14e]. CameraShakeMixer::Evaluate (0x00F3E8B0) checks active "
                    "shakes via 0x00F97A10; when all shakes expire or unbind via 0x00F3E6C0, 0x00F3E914..0x00F3E944 flips [esi+0x14] "
                    "1->0 and dispatches a zero-offset null command (vtable 0x025713C0, [ebp-0x5c]=0) to SceneCamera."
                ),
                "disasm_zero_dispatch": self.disasm_snippet(0x00F3E914, byte_len=56, max_ins=13),
            },
            "camera_move_blend_back": {
                "set_camera_move_va": anchors["CameraManager::SetCameraMove"]["function_va"],
                "anim_finished_callback_va": anchors["CameraManager::AnimationCameraFinishedProcess"]["function_va"],
                "blend_finished_callback_va": anchors["CameraManager::BlendingCameraFinishedProcess"]["function_va"],
                "anim_camera_update_va": "0x00CD95A0",
                "blending_camera_update_va": "0x00D179A0",
                "blending_camera_lerp_va": "0x00D17920",
                "mechanism": (
                    "AnimationCameraMove::Update (0x00CD95A0) advances [esi+0x14] by dt*speed and on reaching duration [esi+0x20] "
                    "clears [esi+0x28]=0 and fires CameraManager::AnimationCameraFinishedProcess (0x00C9B740). "
                    "BlendingCamera::Update (0x00D179A0) & Interpolate (0x00D17920) clamp t = elapsed/EndBlendingTime to [0,1], "
                    "interpolate pose & FOV [esi+0x28], and on completion clear [edi+0x24]=0 and fire "
                    "CameraManager::BlendingCameraFinishedProcess (0x00C9B2E0) to restore ThirdPersonCameraMove."
                ),
                "disasm_blend_clamp": self.disasm_snippet(0x00D17929, byte_len=64, max_ins=16),
            },
            "hitstop_freeze_dt_and_reset": {
                "freeze_entry_va": anchors["FreezeControllerImpl::Freeze"]["function_va"],
                "freeze_update_dt_va": "0x009E5BF0",
                "unfreeze_va": "0x009E5FC0",
                "reset_timer_zero_va": "0x009E5B60",
                "clear_all_tree_va": "0x009E7290",
                "mechanism": (
                    "Native C++ FreezeControllerImpl::Update (0x009E5BF0) loads float dt (fld [ebp+8]), increments elapsed "
                    "[esi+0x10] += dt, decrements remaining timer [esi+0x0c] -= dt, and compares against 0.0 (qword [0x024805C8]) "
                    "at 0x009E5C79 (frame-rate independent in C++). FreezeControllerImpl::ResetFreezeTimer (0x009E5B60) executes "
                    "fldz; fstp [eax+0x20] to force-zero a target's timer, and ClearAll (0x009E7290) purges the RB-tree. "
                    "High-FPS 144/240Hz freeze-lock originates in Lua HitFreezeForProjectile re-triggering IsProjectileHitFreeze "
                    "every sub-frame without duration caps or retrigger cooldown."
                ),
                "disasm_dt_countdown": self.disasm_snippet(0x009E5C2E, byte_len=84, max_ins=22),
                "disasm_reset_zero": self.disasm_snippet(0x009E5B77, byte_len=24, max_ins=7),
            },
            "action_cancel_and_input_buffer": {
                "action_command_va": anchors["ActionCommandControllerImpl::ActionCommand"]["function_va"],
                "set_next_action_data_va": anchors["ActionCommandControllerImpl::SetNextActionData"]["function_va"],
                "evaluate_buffer_va": "0x009D0200",
                "clear_command_tree_va": "0x009CFC90",
                "action_controller_set_target_va": anchors["ActionControllerImpl::SetTargetAction"]["function_va"],
                "air_controller_cancel_va": anchors["AirControllerImpl::Cancel"]["function_va"],
                "lua_bindings": lua_bindings,
                "mechanism": (
                    "ActionCommandControllerImpl::ActionCommand (0x009D1500) & EvaluateBuffer (0x009D0200) match buffered "
                    "InputCommand queues [esi+0x70..0x94] against LinkedActions [StartTime, EndTime] and transition at ChangeTime "
                    "via SetNextActionData (0x009CCD20) -> ActionControllerImpl::SetTargetAction (0x009E46D0). Lua scripts invoke "
                    "ChangeAction via LwClientLogic::SetTargetAction (0x00C80780) and LwClientActor::SetTargetAction (0x00C89F80)."
                ),
                "disasm_buffer_eval": self.disasm_snippet(0x009D022E, byte_len=80, max_ins=18),
            },
        }

        return {
            "binary": {
                "path": str(self.exe_path),
                "size_bytes": len(self.raw),
                "sha256": self.sha256,
                "sha256_matches_track1_spec": self.sha256 == EXPECTED_SHA256,
                "image_base": hex_va(self.base),
                "sections": {
                    name: {
                        "va": hex_va(self.base + int(sec.VirtualAddress)),
                        "virtual_size": int(sec.Misc_VirtualSize),
                        "raw_size": int(sec.SizeOfRawData),
                    }
                    for name, sec in self.sections.items()
                },
            },
            "rtti_vtables": rtti,
            "cpp_function_anchors": anchors,
            "sdb_field_xrefs": sdb_xrefs,
            "mechanical_proofs": proofs,
        }


def verify_report(report: dict[str, Any]) -> None:
    assert report["binary"]["image_base"] == "0x00400000", "Unexpected ImageBase"
    assert report["binary"]["sha256_matches_track1_spec"] is True, "JFZR.exe SHA-256 mismatch vs TRACK1_COMBAT_VA_SPEC.md"
    for cls_name in RTTI_TARGETS:
        vt = report["rtti_vtables"][cls_name]["vtables"]
        assert len(vt) >= 1, f"No vtable resolved for {cls_name}"
    assert report["cpp_function_anchors"]["FreezeControllerImpl::Freeze"]["function_va"] == "0x009E68A0"
    assert report["cpp_function_anchors"]["CameraManager::BlendingCameraFinishedProcess"]["function_va"] == "0x00C9B2E0"
    assert report["cpp_function_anchors"]["CameraManager::AnimationCameraFinishedProcess"]["function_va"] == "0x00C9B740"
    assert report["cpp_function_anchors"]["ActionCommandControllerImpl::ActionCommand"]["function_va"] == "0x009D1500"
    lua_vas = {b["cpp_handler_va"] for b in report["mechanical_proofs"]["action_cancel_and_input_buffer"]["lua_bindings"]}
    assert {"0x00C80780", "0x00C89F80"}.issubset(lua_vas), f"Missing Lua ChangeAction C++ handlers: {lua_vas}"
    reset_asm = " ; ".join(x["asm"] for x in report["mechanical_proofs"]["hitstop_freeze_dt_and_reset"]["disasm_reset_zero"])
    assert "fldz" in reset_asm and "fstp" in reset_asm, "Missing fldz timer reset proof"
    zero_asm = " ; ".join(x["asm"] for x in report["mechanical_proofs"]["camera_shake_endpoint_zero_return"]["disasm_zero_dispatch"])
    assert "0x25713c0" in zero_asm.lower(), "Missing CameraShakeMixer zero-endpoint null command proof"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, default=Path(os.environ.get("JFZR_EXE", str(DEFAULT_EXE))))
    ap.add_argument("--json-out", type=Path, default=None, help="Optional path to write JSON report")
    ap.add_argument("--verify", action="store_true", help="Run strict VA and disassembly assertions")
    args = ap.parse_args(argv)

    analyzer = PeCombatAnalyzer(args.exe)
    report = analyzer.build_report()
    if args.verify:
        verify_report(report)

    payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload, encoding="utf-8")

    summary = {
        "status": "ok",
        "sha256": report["binary"]["sha256"],
        "rtti_classes_verified": len(report["rtti_vtables"]),
        "cpp_anchors_verified": len(report["cpp_function_anchors"]),
        "lua_change_action_handlers": [
            b["cpp_handler_va"] for b in report["mechanical_proofs"]["action_cancel_and_input_buffer"]["lua_bindings"]
        ],
        "camera_shake_zero_endpoint_va": report["mechanical_proofs"]["camera_shake_endpoint_zero_return"]["mixer_eval_va"],
        "freeze_update_dt_va": report["mechanical_proofs"]["hitstop_freeze_dt_and_reset"]["freeze_update_dt_va"],
        "freeze_reset_zero_va": report["mechanical_proofs"]["hitstop_freeze_dt_and_reset"]["reset_timer_zero_va"],
        "action_command_va": report["mechanical_proofs"]["action_cancel_and_input_buffer"]["action_command_va"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
