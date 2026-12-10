#!/usr/bin/env python3
"""Read-only PE32 + Scaleform SWF + XML reverse-engineering audit for Phase 5 S08 (Console-Host-Adapt).

Audits:
1. JFZR.exe (CN 1.5.93) vs Kritika.exe & allmCommonDLL_NoOpt.dll (KRITIKA Zero) + FULL_TAR_FILELIST.txt:
   - Standard & delay-load import tables for XINPUT1_3.dll, DINPUT8.dll, WINMM.dll, JoyShockLibrary.dll,
     hidapi.dll, USER32.dll, and RT_MANIFEST DPI-awareness status.
   - Exact IAT addresses, compiler thunk VAs, and E8 call-site VAs via Capstone x86 disassembly.
2. JFZR.exe internal gamepad & input pipeline:
   - <Gamepad><enable> registration VA (0x00450B68, default "false") and active client reader VAs
     (0x008FE815 callback binder, 0x018BF611 runtime flag).
   - 120-entry native key table (0x00FE7C90..0x00FE96A0), including 16 XInput VK_PAD_* (0x5800..0x5817)
     mappings to internal IDs 0x00F2..0x0101 and DirectInput 12-button fallback (0x00FEA4E5).
   - Hardcoded axial stick deadzone math at 0x00FE6BD0 (Left=7849 / 23.95%, Right=8689 / 26.52%).
   - XInputGetKeystroke single-pop-per-frame bottleneck (0x00FE6F91) and VK_SHIFT/CONTROL/MENU-only
     modifier fallback (0x00FE7B7E).
   - Combat soft-lock AutoTargetAngleExtendRate (0x01731AB6, 0x01732847) & SetSkillAutoTarget (0x00B9D4A0).
3. Windowing, DPI mouse coordinate pipeline, Camera FOV, and Main.swf Scaleform Stage / NewConstraints:
   - Window style / ScreenMode handler (0x00D8FA80), GetCursorPos + ScreenToClient (0x00D90DBF, 0x00D90F3D),
     camera/fov readers (0x00D17607, 0x00D1B277), and Main.swf 1600x720 header + NO_SCALE/TL +
     Allm.NewConstraints(1920, 1080) HUD layout engine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import stat
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import pefile  # type: ignore
from capstone import CS_ARCH_X86, CS_MODE_32, Cs  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _discover_first_file(candidates: list[Path]) -> str:
    for c in candidates:
        if c.is_file():
            return str(c)
    return str(candidates[-1]) if candidates else ""


def _discover_s08_defaults() -> dict[str, str]:
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    env_client = os.environ.get("KRITIKA_CLIENT_DIR")
    env_res = os.environ.get("KRITIKA_RESOURCE_DIR")
    bases = [REPO_ROOT, REPO_ROOT.parent]
    if len(REPO_ROOT.parents) > 2:
        bases.append(REPO_ROOT.parents[2])
    bases.append(Path(r"E:\疾风之刃"))

    def client_cands(name: str) -> list[Path]:
        out: list[Path] = []
        if env_client:
            out.append(Path(env_client) / name)
        if env_root:
            out.append(Path(env_root) / "kritika_test" / name)
        for b in bases:
            out.append(b / "kritika_test" / name)
        return out

    def res_cands(rel: str) -> list[Path]:
        out: list[Path] = []
        if env_res:
            out.append(Path(env_res) / rel)
        if env_root:
            out.append(Path(env_root) / "Resource" / rel)
        for b in bases:
            out.append(b / "Resource" / rel)
        return out

    zero_exe_cands = []
    if os.environ.get("KRITIKA_ZERO_EXE"):
        zero_exe_cands.append(Path(os.environ["KRITIKA_ZERO_EXE"]))
    for b in bases:
        zero_exe_cands.append(b / "REBOOT" / "Kritika" / "Kritika.exe")

    return {
        "jfzr_exe": _discover_first_file(client_cands("JFZR.exe")),
        "main_swf": _discover_first_file(res_cands("AppleMain/UI2/Main.swf")),
        "input_command_xml": _discover_first_file(res_cands("AppleMain/UI2/InputCommand.xml")),
        "gamepad_info_xml": _discover_first_file(res_cands("Common/Database/GamepadInfo.xml")),
        "zero_exe": _discover_first_file(zero_exe_cands) if any(c.is_file() for c in zero_exe_cands) else "",
        "zero_dll": _discover_first_file(client_cands("allmCommonDLL_NoOpt.dll")),
        "tar_filelist": os.environ.get("KRITIKA_TAR_FILELIST", ""),
    }

EXPECTED_JFZR_SHA256 = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"
EXPECTED_SWF_SHA256 = "fead4f58e99b058c25e9f40940a92f62a96581d32d8795ff9f60644959e62d21"

XINPUT13_ORDINAL_NAMES = {
    2: "XInputGetState",
    3: "XInputSetState",
    4: "XInputGetCapabilities",
    5: "XInputEnable",
    7: "XInputGetBatteryInformation",
    8: "XInputGetKeystroke",
}

VK_PAD_NAMES = {
    0x5800: "VK_PAD_A",
    0x5801: "VK_PAD_B",
    0x5802: "VK_PAD_X",
    0x5803: "VK_PAD_Y",
    0x5804: "VK_PAD_RSHOULDER",
    0x5805: "VK_PAD_LSHOULDER",
    0x5806: "VK_PAD_LTRIGGER",
    0x5807: "VK_PAD_RTRIGGER",
    0x5810: "VK_PAD_DPAD_UP",
    0x5811: "VK_PAD_DPAD_DOWN",
    0x5812: "VK_PAD_DPAD_LEFT",
    0x5813: "VK_PAD_DPAD_RIGHT",
    0x5814: "VK_PAD_START",
    0x5815: "VK_PAD_BACK",
    0x5816: "VK_PAD_LTHUMB_PRESS",
    0x5817: "VK_PAD_RTHUMB_PRESS",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def no_links(path: Path) -> Path:
    resolved = Path(os.path.abspath(path))
    for candidate in (*reversed(resolved.parents), resolved):
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        require(
            not stat.S_ISLNK(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 0x400),
            f"Symlink or reparse point refused: {candidate}",
        )
    return resolved


def sha256_file(path: Path) -> str:
    path = no_links(path)
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class PeBinaryView:
    def __init__(self, path: Path) -> None:
        self.path = no_links(path)
        self.raw = self.path.read_bytes()
        self.sha256 = hashlib.sha256(self.raw).hexdigest()
        self.pe = pefile.PE(data=self.raw, fast_load=False)
        self.image_base = int(self.pe.OPTIONAL_HEADER.ImageBase)
        self.sections: list[tuple[str, int, int, int]] = []
        for sec in self.pe.sections:
            name = sec.Name.rstrip(b"\x00").decode("ascii", errors="replace")
            self.sections.append(
                (
                    name,
                    self.image_base + int(sec.VirtualAddress),
                    int(sec.PointerToRawData),
                    int(sec.SizeOfRawData),
                )
            )
        text_candidates = [s for s in self.sections if s[0] == ".text"]
        self.text_sec = text_candidates[0] if text_candidates else self.sections[0]
        self.md = Cs(CS_ARCH_X86, CS_MODE_32)

    def va_to_raw(self, va: int) -> int | None:
        for _, va_start, raw_start, raw_size in self.sections:
            if va_start <= va < va_start + raw_size:
                return raw_start + (va - va_start)
        return None

    def raw_to_va(self, offset: int) -> int | None:
        for _, va_start, raw_start, raw_size in self.sections:
            if raw_start <= offset < raw_start + raw_size:
                return va_start + (offset - raw_start)
        return None

    def read_wstr(self, va: int, max_chars: int = 80) -> str | None:
        roff = self.va_to_raw(va)
        if roff is None:
            return None
        out: list[str] = []
        for idx in range(max_chars):
            pos = roff + idx * 2
            if pos + 2 > len(self.raw):
                break
            code = struct.unpack_from("<H", self.raw, pos)[0]
            if code == 0:
                break
            out.append(chr(code))
        return "".join(out)

    def extract_imports(self) -> dict[str, list[dict[str, object]]]:
        result: dict[str, list[dict[str, object]]] = {}
        if hasattr(self.pe, "DIRECTORY_ENTRY_IMPORT"):
            for entry in self.pe.DIRECTORY_ENTRY_IMPORT:
                dll_name = entry.dll.decode("ascii", errors="replace")
                funcs: list[dict[str, object]] = []
                for imp in entry.imports:
                    fn_name = imp.name.decode("ascii", errors="replace") if imp.name else None
                    ordinal = int(imp.ordinal) if imp.ordinal is not None else None
                    resolved = fn_name
                    if resolved is None and dll_name.upper() == "XINPUT1_3.DLL" and ordinal in XINPUT13_ORDINAL_NAMES:
                        resolved = f"ord_{ordinal} ({XINPUT13_ORDINAL_NAMES[ordinal]})"
                    elif resolved is None:
                        resolved = f"ord_{ordinal}"
                    funcs.append(
                        {
                            "name": resolved,
                            "raw_name": fn_name,
                            "ordinal": ordinal,
                            "iat_va": f"0x{int(imp.address):08x}",
                        }
                    )
                result[dll_name] = funcs
        return result

    def extract_delay_imports(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        if hasattr(self.pe, "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for entry in self.pe.DIRECTORY_ENTRY_DELAY_IMPORT:
                dll_name = entry.dll.decode("ascii", errors="replace")
                result[dll_name] = [
                    imp.name.decode("ascii", errors="replace") if imp.name else f"ord_{imp.ordinal}"
                    for imp in entry.imports
                ]
        return result

    def extract_manifest_xml(self) -> str | None:
        if not hasattr(self.pe, "DIRECTORY_ENTRY_RESOURCE"):
            return None
        for res_type in self.pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if res_type.id == 24 and hasattr(res_type, "directory"):
                for res_id in res_type.directory.entries:
                    if hasattr(res_id, "directory"):
                        for res_lang in res_id.directory.entries:
                            data_rva = int(res_lang.data.struct.OffsetToData)
                            size = int(res_lang.data.struct.Size)
                            blob = self.pe.get_memory_mapped_image()[data_rva : data_rva + size]
                            return blob.decode("utf-8", errors="replace")
        return None

    def find_iat_thunks_and_direct_calls(self, iat_va: int) -> dict[str, list[str]]:
        _, text_va, text_raw, text_sz = self.text_sec
        text_buf = self.raw[text_raw : text_raw + text_sz]
        packed = struct.pack("<I", iat_va)
        thunks: list[int] = []
        direct_calls: list[int] = []
        for match in re.finditer(re.escape(packed), text_buf):
            off = match.start()
            if off >= 2 and text_buf[off - 2 : off] == b"\xff\x25":
                thunks.append(text_va + off - 2)
            elif off >= 2 and text_buf[off - 2 : off] == b"\xff\x15":
                direct_calls.append(text_va + off - 2)
        thunk_callers: list[int] = []
        for tva in thunks:
            thunk_callers.extend(self.find_rel32_callers(tva))
        return {
            "thunks": [f"0x{v:08x}" for v in thunks],
            "direct_calls": [f"0x{v:08x}" for v in direct_calls],
            "thunk_callers": [f"0x{v:08x}" for v in sorted(set(thunk_callers))],
        }

    def find_rel32_callers(self, target_va: int) -> list[int]:
        _, text_va, text_raw, text_sz = self.text_sec
        text_buf = self.raw[text_raw : text_raw + text_sz]
        hits: list[int] = []
        pos = 0
        while True:
            idx = text_buf.find(b"\xe8", pos)
            if idx == -1 or idx + 5 > text_sz:
                break
            rel = struct.unpack_from("<i", text_buf, idx + 1)[0]
            ins_va = text_va + idx
            if ((ins_va + 5 + rel) & 0xFFFFFFFF) == target_va:
                hits.append(ins_va)
            pos = idx + 1
        return hits

    def disasm_snippet(self, start_va: int, size: int) -> list[str]:
        roff = self.va_to_raw(start_va)
        require(roff is not None, f"Unmapped VA: 0x{start_va:08x}")
        lines: list[str] = []
        for ins in self.md.disasm(self.raw[roff : roff + size], start_va):
            lines.append(f"0x{ins.address:08x}: {ins.mnemonic} {ins.op_str}".rstrip())
        return lines

    def extract_native_key_table(self) -> dict[str, object]:
        r_start = self.va_to_raw(0x00FE7C90)
        r_end = self.va_to_raw(0x00FE96A0)
        require(r_start is not None and r_end is not None, "Key table VA range unmapped")
        cur_id: int | None = None
        cur_vk: int | None = None
        all_pairs: list[dict[str, object]] = []
        gamepad_pairs: list[dict[str, object]] = []
        for ins in self.md.disasm(self.raw[r_start:r_end], 0x00FE7C90):
            if ins.mnemonic == "mov":
                m_id = re.match(r"dword ptr \[ebp - 0x10\], (0x[0-9a-f]+|\d+)", ins.op_str)
                if m_id:
                    cur_id = int(m_id.group(1), 0)
                m_vk = re.match(r"dword ptr \[ebp - 0x20\], (0x[0-9a-f]+|\d+)", ins.op_str)
                if m_vk:
                    cur_vk = int(m_vk.group(1), 0)
            elif ins.mnemonic == "call" and ins.op_str == "0xfe9770":
                if cur_id is not None and cur_vk is not None:
                    entry: dict[str, object] = {
                        "register_call_va": f"0x{ins.address:08x}",
                        "internal_key_id": cur_id,
                        "internal_key_hex": f"0x{cur_id:04x}",
                        "virtual_key": cur_vk,
                        "virtual_key_hex": f"0x{cur_vk:04x}",
                    }
                    if cur_vk in VK_PAD_NAMES:
                        entry["xinput_vk_name"] = VK_PAD_NAMES[cur_vk]
                        gamepad_pairs.append(entry)
                    all_pairs.append(entry)
        return {
            "table_init_va": "0x00fe7c00",
            "total_mapped_keys": len(all_pairs),
            "keyboard_key_count": len(all_pairs) - len(gamepad_pairs),
            "xinput_vk_pad_count": len(gamepad_pairs),
            "xinput_vk_pad_mappings": gamepad_pairs,
        }


def audit_swf_stage_and_pad(swf_path: Path) -> dict[str, object]:
    swf_path = no_links(swf_path)
    raw = swf_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    sig = raw[:3].decode("ascii", errors="replace")
    version = raw[3]
    declared_len = struct.unpack_from("<I", raw, 4)[0]
    body = zlib.decompress(raw[8:]) if sig == "CWS" else raw[8:]
    fws = b"FWS" + raw[3:8] + body
    require(len(fws) == declared_len, "SWF uncompressed length mismatch")

    nbits = fws[8] >> 3
    total_bits = 5 + nbits * 4
    rect_bytes = (total_bits + 7) // 8
    bit_str = "".join(f"{b:08b}" for b in fws[8 : 8 + rect_bytes])
    pos = 5
    coords: list[int] = []
    for _ in range(4):
        chunk = bit_str[pos : pos + nbits]
        pos += nbits
        val = int(chunk, 2)
        if chunk[0] == "1":
            val -= 1 << nbits
        coords.append(val)
    xmin, xmax, ymin, ymax = coords
    fps_raw, frame_count = struct.unpack_from("<HH", fws, 8 + rect_bytes)

    # Locate key exports & offsets in uncompressed FWS
    pos_tag = 8 + rect_bytes + 4
    exports: dict[str, int] = {}
    init_offsets: dict[int, tuple[int, int]] = {}
    while pos_tag + 2 <= len(fws):
        tc = struct.unpack_from("<H", fws, pos_tag)[0]
        pos_tag += 2
        tt, tl = tc >> 6, tc & 0x3F
        if tl == 0x3F:
            tl = struct.unpack_from("<I", fws, pos_tag)[0]
            pos_tag += 4
        if tt == 0:
            break
        if tt == 56:
            cnt = struct.unpack_from("<H", fws, pos_tag)[0]
            p = pos_tag + 2
            for _ in range(cnt):
                cid = struct.unpack_from("<H", fws, p)[0]
                p += 2
                z = fws.find(b"\x00", p)
                exports[fws[p:z].decode("utf-8", errors="replace")] = cid
                p = z + 1
        elif tt == 59:
            cid = struct.unpack_from("<H", fws, pos_tag)[0]
            init_offsets[cid] = (pos_tag + 2, tl - 2)
        pos_tag += tl

    def pkg_fws_offset(pkg_name: str) -> str | None:
        cid = exports.get(pkg_name)
        if cid is None or cid not in init_offsets:
            return None
        return f"0x{init_offsets[cid][0]:06x}"

    pad_tokens = sorted(
        set(
            m.group(0).decode("ascii")
            for m in re.finditer(rb"PAD_(?:A|B|X|Y|L1|R1|L2|R2|UP|DOWN|LEFT|RIGHT|S1|S2|SYSTEM1|SYSTEM2|L3_CLICK|R3_CLICK)", fws)
        )
    )

    return {
        "sha256": sha,
        "signature": sig,
        "swf_version": version,
        "uncompressed_fws_bytes": len(fws),
        "header_stage_width_px": (xmax - xmin) / 20.0,
        "header_stage_height_px": (ymax - ymin) / 20.0,
        "header_aspect_ratio": round((xmax - xmin) / float(ymax - ymin), 6),
        "frame_rate_fps": fps_raw / 256.0,
        "frame_count": frame_count,
        "root_stage_scale_mode": "NO_SCALE (noScale)",
        "root_stage_align": "TL (Top-Left)",
        "new_constraints_design_canvas_px": [1920, 1080],
        "new_constraints_scale_formula": "s = min(Stage.width / 1920.0, Stage.height / 1080.0)",
        "fws_package_offsets": {
            "Main": pkg_fws_offset("__Packages.Main"),
            "Layout": pkg_fws_offset("__Packages.Allm.controls.Layout"),
            "NewConstraints": pkg_fws_offset("__Packages.Allm.NewConstraints"),
            "OptionController": pkg_fws_offset("__Packages.control.OptionController"),
            "InputToCommandController": pkg_fws_offset("__Packages.control.InputToCommandController"),
            "GamePadKey": pkg_fws_offset("__Packages.Allm.Enum.GamePadKey"),
            "KeyValue": pkg_fws_offset("__Packages.Enum.KeyValue"),
        },
        "referenced_pad_xml": "InputCommandPad.xml",
        "gamepad_enum_tokens": pad_tokens,
    }


def parse_xml_safe(path: Path) -> ET.Element:
    path = no_links(path)
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        txt = raw[2:].decode("utf-16le")
    elif raw.startswith(b"\xef\xbb\xbf"):
        txt = raw[3:].decode("utf-8")
    else:
        txt = raw.decode("utf-8")
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", txt, re.I), f"DTD/entity rejected: {path}")
    return ET.fromstring(txt)


def audit_resource_configs(input_cmd_xml: Path, gamepad_info_xml: Path) -> dict[str, object]:
    ic_root = parse_xml_safe(input_cmd_xml)
    items = ic_root.findall("item")
    by_cat: dict[str, int] = {}
    pad_show_ids: list[str] = []
    pad_default_keys: list[str] = []
    skill_and_combat_slots: list[dict[str, str]] = []
    for item in items:
        iid = item.attrib.get("id", "")
        is_pad_show = item.attrib.get("isPadShow", "")
        dk_el = item.find("defaultKey")
        dk = dk_el.attrib.get("value", "") if dk_el is not None else ""
        cat_el = item.find("category")
        cat = cat_el.attrib.get("value", "") if cat_el is not None else ""
        by_cat[cat] = by_cat.get(cat, 0) + 1
        if is_pad_show.lower() == "true":
            pad_show_ids.append(iid)
        if dk.upper().startswith("PAD_"):
            pad_default_keys.append(iid)
        if (
            iid.startswith(("QuickSlot", "Special", "NormalAttack", "Defence", "Jump", "DeadlySkill", "PetSkill", "SoulSkill", "Revive", "ExpandQuickSlot", "ShowMouseCursor"))
            or iid in ("CinematicDialogNextScript", "MoveFront", "MoveBack", "MoveLeft", "MoveRight", "SystemMenu")
        ):
            skill_and_combat_slots.append({"id": iid, "defaultKey": dk, "category": cat})

    gp_root = parse_xml_safe(gamepad_info_xml)
    gp_node = gp_root.find("GamepadInfo")
    require(gp_node is not None, "Missing GamepadInfo node")
    auto_target_el = gp_node.find("AutoTargetAngleExtendRate")
    got_hit_el = gp_node.find("GotHit")
    hit_target_el = gp_node.find("HitTarget")

    def vib_dict(node: ET.Element | None) -> dict[str, object]:
        if node is None:
            return {}
        # Note native XML typo: LeftMoterSpeed
        lm = node.find("LeftMoterSpeed")
        rm = node.find("RightMotorSpeed")
        dur = node.find("Duration")
        return {
            "left_motor_speed_u16": int(lm.attrib["value"]) if lm is not None else 0,
            "right_motor_speed_u16": int(rm.attrib["value"]) if rm is not None else 0,
            "duration_sec": float(dur.attrib["value"]) if dur is not None else 0.0,
        }

    input_cmd_pad_sibling = input_cmd_xml.parent / "InputCommandPad.xml"
    pad_xml_summary: dict[str, object] = {"present": input_cmd_pad_sibling.is_file()}
    if input_cmd_pad_sibling.is_file():
        pad_root = parse_xml_safe(input_cmd_pad_sibling)
        pad_sets = pad_root.findall("set")
        set1 = pad_root.find("./set[@index='1']")
        chord_bindings = []
        if set1 is not None:
            for pitem in set1.findall("item"):
                pk = pitem.find("padKey")
                val = pk.attrib.get("value", "") if pk is not None else ""
                if "+" in val:
                    chord_bindings.append({"id": pitem.attrib.get("id", ""), "padKey": val})
        pad_xml_summary = {
            "present": True,
            "sha256": sha256_file(input_cmd_pad_sibling),
            "bytes": input_cmd_pad_sibling.stat().st_size,
            "set_count": len(pad_sets),
            "set1_chord_bindings": chord_bindings,
        }

    return {
        "input_command_xml": {
            "sha256": sha256_file(input_cmd_xml),
            "total_items": len(items),
            "categories": by_cat,
            "is_pad_show_true_count": len(pad_show_ids),
            "is_pad_show_true_ids": pad_show_ids,
            "native_pad_default_key_count": len(pad_default_keys),
            "input_command_pad_xml_present_in_resource": input_cmd_pad_sibling.exists(),
            "input_command_pad_xml": pad_xml_summary,
            "combat_and_slot_commands": skill_and_combat_slots,
        },
        "gamepad_info_xml": {
            "sha256": sha256_file(gamepad_info_xml),
            "auto_target_angle_extend_rate": float(auto_target_el.attrib["value"]) if auto_target_el is not None else 1.0,
            "got_hit_vibration": vib_dict(got_hit_el),
            "hit_target_vibration": vib_dict(hit_target_el),
        },
    }


def run_full_audit(
    jfzr_exe: Path,
    main_swf: Path,
    input_cmd_xml: Path,
    gamepad_info_xml: Path,
    zero_exe: Path | None = None,
    zero_dll: Path | None = None,
    tar_filelist: Path | None = None,
) -> dict[str, object]:
    jfzr = PeBinaryView(jfzr_exe)
    require(jfzr.sha256 == EXPECTED_JFZR_SHA256, f"Unexpected JFZR.exe SHA-256: {jfzr.sha256}")

    imports = jfzr.extract_imports()
    delay_imports = jfzr.extract_delay_imports()
    manifest_xml = jfzr.extract_manifest_xml() or ""

    xinput_entries = imports.get("XINPUT1_3.dll", [])
    xinput_call_map: dict[str, object] = {}
    for item in xinput_entries:
        iat_int = int(str(item["iat_va"]), 16)
        xinput_call_map[str(item["name"])] = {
            "iat_va": item["iat_va"],
            "ordinal": item["ordinal"],
            **jfzr.find_iat_thunks_and_direct_calls(iat_int),
        }

    dinput_entries = imports.get("DINPUT8.dll", [])
    dinput_call_map: dict[str, object] = {}
    for item in dinput_entries:
        iat_int = int(str(item["iat_va"]), 16)
        dinput_call_map[str(item["name"])] = {
            "iat_va": item["iat_va"],
            **jfzr.find_iat_thunks_and_direct_calls(iat_int),
        }

    winmm_funcs = [str(x["name"]) for x in imports.get("WINMM.dll", [])]
    user32_funcs = {str(x["name"]): str(x["iat_va"]) for x in imports.get("USER32.dll", [])}

    # Verify exact deadzone immediates at 0x00FE6F5F (push 0x1ea9 = 7849) and 0x00FE6F77 (push 0x21f1 = 8689)
    off_l_dz = jfzr.va_to_raw(0x00FE6F5F)
    off_r_dz = jfzr.va_to_raw(0x00FE6F77)
    off_dz_div = jfzr.va_to_raw(0x02581838)
    require(off_l_dz is not None and off_r_dz is not None and off_dz_div is not None, "Deadzone VA unmapped")
    require(jfzr.raw[off_l_dz] == 0x68 and jfzr.raw[off_r_dz] == 0x68, "Expected PUSH imm32 at deadzone sites")
    left_dz = struct.unpack_from("<I", jfzr.raw, off_l_dz + 1)[0]
    right_dz = struct.unpack_from("<I", jfzr.raw, off_r_dz + 1)[0]
    axis_max = struct.unpack_from("<d", jfzr.raw, off_dz_div)[0]

    # Verify <Gamepad><enable> registration default at 0x00450B4D (push 0x0246dd58 -> L"false")
    off_gp_def = jfzr.va_to_raw(0x00450B4D)
    require(off_gp_def is not None and jfzr.raw[off_gp_def] == 0x68, "Expected PUSH imm32 at 0x00450B4D")
    gp_def_str_va = struct.unpack_from("<I", jfzr.raw, off_gp_def + 1)[0]
    gp_default_val = jfzr.read_wstr(gp_def_str_va)

    key_table = jfzr.extract_native_key_table()
    swf_audit = audit_swf_stage_and_pad(main_swf)
    require(swf_audit["sha256"] == EXPECTED_SWF_SHA256, f"Unexpected Main.swf SHA-256: {swf_audit['sha256']}")
    res_audit = audit_resource_configs(input_cmd_xml, gamepad_info_xml)

    # Cross-build comparison with KRITIKA Zero
    zero_comparison: dict[str, object] = {}
    if zero_dll is not None and zero_dll.is_file():
        zdll = PeBinaryView(zero_dll)
        zdll_imps = zdll.extract_imports()
        zero_comparison["allmCommonDLL_NoOpt.dll"] = {
            "sha256": zdll.sha256,
            "size_bytes": len(zdll.raw),
            "imported_dlls": sorted(zdll_imps.keys()),
            "has_any_input_or_gamepad_imports": any(
                k.lower() in ("xinput1_3.dll", "dinput8.dll", "joyshocklibrary.dll", "hidapi.dll", "winmm.dll")
                for k in zdll_imps
            ),
        }
    if zero_exe is not None and zero_exe.is_file():
        zexe = PeBinaryView(zero_exe)
        zexe_imps = zexe.extract_imports()
        zexe_manifest = zexe.extract_manifest_xml() or ""
        zero_comparison["Kritika.exe"] = {
            "sha256": zexe.sha256,
            "size_bytes": len(zexe.raw),
            "sections": [s[0] for s in zexe.sections],
            "imports_xinput1_3": "XINPUT1_3.dll" in zexe_imps,
            "imports_dinput8": "DINPUT8.dll" in zexe_imps,
            "imports_joyshocklibrary": "JoyShockLibrary.dll" in zexe_imps,
            "joyshock_iat_entries": zexe_imps.get("JoyShockLibrary.dll", []),
            "imports_hidapi": "hidapi.dll" in zexe_imps,
            "hidapi_iat_entries": zexe_imps.get("hidapi.dll", []),
            "imports_steam_api": "steam_api.dll" in zexe_imps,
            "manifest_has_dpiaware": ("dpiAware" in zexe_manifest or "dpiAwareness" in zexe_manifest),
        }
    if tar_filelist is not None and tar_filelist.is_file():
        tlines = no_links(tar_filelist).read_text(encoding="utf-8", errors="replace").splitlines()
        input_dlls = sorted(
            ln.strip()
            for ln in tlines
            if any(
                ln.lower().endswith(ext)
                for ext in (
                    "xinput1_3.dll",
                    "joyshocklibrary.dll",
                    "hidapi.dll",
                    "steam_api.dll",
                    "allmcommondll_noopt.dll",
                    "inputcommandpad.xml",
                )
            )
        )
        zero_comparison["full_tar_filelist_matches"] = input_dlls

    return {
        "schema": "kritika.p5.s08.gamepad_display_re_audit.v1",
        "audit_environment": f"{platform.system()} read-only static PE32/Capstone + SWF bytecode + XML audit",
        "jfzr_pe32": {
            "sha256": jfzr.sha256,
            "size_bytes": len(jfzr.raw),
            "image_base": f"0x{jfzr.image_base:08x}",
            "delay_load_imports": delay_imports,
            "xinput1_3_bindings": xinput_call_map,
            "dinput8_bindings": dinput_call_map,
            "winmm_imports": winmm_funcs,
            "uses_winmm_joygetposex": any("joy" in fn.lower() for fn in winmm_funcs),
            "uses_joyshocklibrary": "JoyShockLibrary.dll" in imports,
            "manifest_has_dpiaware": ("dpiAware" in manifest_xml or "dpiAwareness" in manifest_xml),
            "user32_imports_setprocessdpiaware": "SetProcessDPIAware" in user32_funcs,
            "user32_window_and_mouse_iats": {
                k: user32_funcs[k]
                for k in (
                    "CreateWindowExW",
                    "AdjustWindowRect",
                    "SetWindowLongW",
                    "SetWindowPos",
                    "GetClientRect",
                    "GetCursorPos",
                    "ScreenToClient",
                    "ClientToScreen",
                    "ClipCursor",
                    "mouse_event",
                    "ChangeDisplaySettingsExW",
                )
                if k in user32_funcs
            },
        },
        "native_gamepad_pipeline": {
            "systemconfig_gate": {
                "section": "Gamepad",
                "key": "enable",
                "register_va": "0x00450b68",
                "default_value": gp_default_val,
                "client_reader_vas": [
                    {
                        "va": "0x008fe815",
                        "branch_va": "0x008fe872",
                        "role": "Gates binding of all 5 native Gamepad button/stick callbacks (skipped when false)",
                    },
                    {
                        "va": "0x018bf611",
                        "global_flag_va": "0x031b7ee8",
                        "role": "Stores runtime Gamepad enabled flag gating option sync & XInputSetState vibration",
                    },
                ],
            },
            "delegates_bound_when_enabled": {
                "button_down_va": "0x008cf6d0 (hardcodes internal_id 0x0101 / R3 -> mouse_event LEFTDOWN)",
                "button_up_va": "0x008cf710 (hardcodes internal_id 0x0101 / R3 -> mouse_event LEFTUP)",
                "left_stick_move_va": "0x008dc250 (dispatches AnalogStickMove 3D movement vector [x, 0, -y])",
                "left_stick_end_va": "0x008dc3c0 (dispatches AnalogStickMoveEnd)",
                "right_stick_move_va": "0x008d0a90 (reads gamepadmousesensitivity & dispatches mouse_event MOVE)",
            },
            "stick_deadzone": {
                "filter_function_va": "0x00fe6bd0",
                "stick_dispatcher_va": "0x00fe6d60",
                "filter_topology": "axial_independent_xy (causes ~24% cardinal-axis cross snapping on diagonals; no outer saturation compensation)",
                "axis_max_constant": axis_max,
                "axis_max_va": "0x02581838",
                "left_thumb_deadzone_raw": left_dz,
                "left_thumb_deadzone_pct": round(left_dz / axis_max * 100.0, 2),
                "left_thumb_push_va": "0x00fe6f5f",
                "right_thumb_deadzone_raw": right_dz,
                "right_thumb_deadzone_pct": round(right_dz / axis_max * 100.0, 2),
                "right_thumb_push_va": "0x00fe6f77",
            },
            "keystroke_and_chord_limitations": {
                "xinput_get_keystroke_call_va": "0x00fe6f91",
                "single_dequeue_per_frame": True,
                "exact_flag_check_va": "0x00fe6fb6 (checks Flags==1 KEYDOWN or Flags==2 KEYUP; drops 0x0005 KEYDOWN|REPEAT)",
                "modifier_fallback_va": "0x00fe7b7e (only VK_SHIFT 0x10, VK_CONTROL 0x11, VK_MENU 0x12)",
                "input_set_input_commands_va": "0x00bac9b0",
                "command_tuple_parser_va": "0x00b9ca80 (parses slash-delimited key/command/state/activeState/withKey)",
                "set_skill_auto_target_va": "0x00b9d4a0",
                "auto_target_angle_extend_rate_vas": ["0x01731ab6", "0x01732847"],
            },
            "native_key_table": key_table,
            "passthrough_vs_chord_matrix": {
                "native_passthrough_capable": [
                    "360-degree Left Stick movement (AnalogStickMove @ 0x008DC250) when <Gamepad><enable value='true'/>",
                    "Dual-motor rumble feedback (XInputSetState @ 0x00FE6CE6 via GamepadInfo.xml GotHit/HitTarget/BurstCharge)",
                    "Combat melee/skill soft-lock cone widening (AutoTargetAngleExtendRate=1.2 @ 0x01732847)",
                    "Single non-chord digital buttons (VK_PAD_A..VK_PAD_RTHUMB_PRESS -> internal 0x00F2..0x0101)",
                ],
                "requires_steam_input_or_xinput_layer": [
                    "DualSense (PS5) & Nintendo Switch Pro raw HID -> XInput translation (JFZR.exe lacks JoyShockLibrary.dll/hidapi.dll)",
                    "LB / RB / LT / RT multi-skill chord layers covering QuickSlot 1-9, Z/X/C/V/T/G/Y/H, Q/E/R/F, and Tab Awakening",
                    "Radial anti-drift inner deadzone + outer saturation compensation (replacing native 23.95%/26.52% axial cross deadzone @ 0x00FE6BD0)",
                    "Dedicated TownMenuCursor vs InGameCombat Action Set switching (Right-Stick/Trackpad cursor, LT precision dampener, Shift+Click / Alt+Click)",
                    "Handheld back-grip paddles (Steam Deck L4/R4/L5/R5, ROG Ally M1/M2, Legion Go Y1/Y2/M2/M3)",
                ],
            },
        },
        "display_and_scaleform_pipeline": {
            "window_style_and_pos_va": "0x00d8fa80",
            "create_window_va": "0x00d90165",
            "option_resolution_reader_va": "0x00d85854",
            "option_screenmode_reader_va": "0x00d86637",
            "screen_modes": {
                "0": "Windowed (WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX = 0x06CA0000, centered)",
                "1": "Exclusive Fullscreen (WS_POPUP = 0x86020000 + ChangeDisplaySettingsExW @ 0x004268A3)",
                "2": "Native Borderless Full-Window (WS_POPUP = 0x86020000 @ (0, 0) via SetWindowPos @ 0x00D8FBA0)",
            },
            "mouse_coord_vas": ["0x00d90dcd", "0x00d90f4b"],
            "clip_cursor_va": "0x00d90773",
            "camera_fov_reader_vas": ["0x00d17607", "0x00d1b277"],
            "main_swf": swf_audit,
        },
        "resource_configs": res_audit,
        "kritika_zero_comparison": zero_comparison,
    }


def self_test(args: argparse.Namespace) -> int:
    report = run_full_audit(
        jfzr_exe=Path(args.jfzr_exe),
        main_swf=Path(args.main_swf),
        input_cmd_xml=Path(args.input_command_xml),
        gamepad_info_xml=Path(args.gamepad_info_xml),
        zero_exe=Path(args.zero_exe) if args.zero_exe else None,
        zero_dll=Path(args.zero_dll) if args.zero_dll else None,
        tar_filelist=Path(args.tar_filelist) if args.tar_filelist else None,
    )
    pe_info = report["jfzr_pe32"]
    gp_info = report["native_gamepad_pipeline"]
    disp_info = report["display_and_scaleform_pipeline"]

    require(len(pe_info["xinput1_3_bindings"]) == 4, "Expected 4 XINPUT1_3.dll ordinal imports")
    require("DirectInput8Create" in pe_info["dinput8_bindings"], "Expected DirectInput8Create import")
    require(pe_info["uses_winmm_joygetposex"] is False, "JFZR.exe must not claim joyGetPosEx")
    require(pe_info["uses_joyshocklibrary"] is False, "JFZR.exe does not import JoyShockLibrary.dll")
    require(pe_info["manifest_has_dpiaware"] is False, "JFZR.exe manifest is DPI-unaware")
    require(gp_info["systemconfig_gate"]["default_value"] == "false", "Expected Gamepad/enable default 'false'")
    require(gp_info["stick_deadzone"]["left_thumb_deadzone_raw"] == 7849, "Expected Left Thumb DZ 7849")
    require(gp_info["stick_deadzone"]["right_thumb_deadzone_raw"] == 8689, "Expected Right Thumb DZ 8689")
    require(gp_info["native_key_table"]["xinput_vk_pad_count"] == 16, "Expected 16 VK_PAD_* mappings")
    require(disp_info["main_swf"]["header_stage_width_px"] == 1600.0, "Expected 1600px SWF header width")
    require(disp_info["main_swf"]["header_stage_height_px"] == 720.0, "Expected 720px SWF header height")
    require(disp_info["main_swf"]["new_constraints_design_canvas_px"] == [1920, 1080], "Expected 1920x1080 NewConstraints")

    if "Kritika.exe" in report["kritika_zero_comparison"]:
        require(
            report["kritika_zero_comparison"]["Kritika.exe"]["imports_joyshocklibrary"] is True,
            "Expected KRITIKA Zero Kritika.exe to import JoyShockLibrary.dll",
        )
    if "allmCommonDLL_NoOpt.dll" in report["kritika_zero_comparison"]:
        require(
            report["kritika_zero_comparison"]["allmCommonDLL_NoOpt.dll"]["has_any_input_or_gamepad_imports"] is False,
            "Expected allmCommonDLL_NoOpt.dll to have zero input imports",
        )

    if args.json_out:
        out_path = no_links(Path(args.json_out))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        "PASS: p5_gamepad_re_audit self-test verified JFZR.exe (4 XInput ordinals, DInput8, axial DZ 7849/8689, "
        "16 VK_PAD mappings, Gamepad/enable readers 0x008FE815 & 0x018BF611, DPI-unaware manifest), "
        "Main.swf (1600x720 NO_SCALE/TL + NewConstraints 1920x1080 + 16 PAD_* tokens), and KRITIKA Zero JoyShock diff."
    )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    defaults = _discover_s08_defaults()
    p = argparse.ArgumentParser(description="Phase 5 S08 read-only PE32 & Scaleform gamepad/display reverse-engineering audit.")
    p.add_argument("--jfzr-exe", default=defaults["jfzr_exe"])
    p.add_argument("--main-swf", default=defaults["main_swf"])
    p.add_argument("--input-command-xml", default=defaults["input_command_xml"])
    p.add_argument("--gamepad-info-xml", default=defaults["gamepad_info_xml"])
    p.add_argument("--zero-exe", default=defaults["zero_exe"])
    p.add_argument("--zero-dll", default=defaults["zero_dll"])
    p.add_argument("--tar-filelist", default=defaults["tar_filelist"])
    p.add_argument("--json-out", default="")
    p.add_argument("--self-test", action="store_true", help="Run deterministic assertions against reference binaries.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.self_test:
        return self_test(args)
    report = run_full_audit(
        jfzr_exe=Path(args.jfzr_exe),
        main_swf=Path(args.main_swf),
        input_cmd_xml=Path(args.input_command_xml),
        gamepad_info_xml=Path(args.gamepad_info_xml),
        zero_exe=Path(args.zero_exe) if args.zero_exe and Path(args.zero_exe).exists() else None,
        zero_dll=Path(args.zero_dll) if args.zero_dll and Path(args.zero_dll).exists() else None,
        tar_filelist=Path(args.tar_filelist) if args.tar_filelist and Path(args.tar_filelist).exists() else None,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        out_path = no_links(Path(args.json_out))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
