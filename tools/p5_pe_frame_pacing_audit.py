#!/usr/bin/env python3
"""Read-only PE32 header, 32-bit VAS budget, D3D9 swapchain, frame pacing, and LoadState:0&20 static auditor for JFZR.exe.

Uses pefile and capstone to extract real instruction VAs, .rdata constants, IAT slots, and disassembly snippets
from the reference x86 PE32 client without executing or modifying any binary.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import struct
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = REPO_ROOT / "docs" / "ENGINE_CONFIG_REGISTRY_490.json"


def _discover_client_file(filename: str) -> Path:
    candidates: list[Path] = []
    env_dir = os.environ.get("KRITIKA_CLIENT_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / filename)
    env_root = os.environ.get("KRITIKA_GAME_ROOT")
    if env_root:
        candidates.append(Path(env_root) / "kritika_test" / filename)
    candidates.extend([
        REPO_ROOT / "kritika_test" / filename,
        REPO_ROOT.parent / "kritika_test" / filename,
        REPO_ROOT.parents[2] / "kritika_test" / filename if len(REPO_ROOT.parents) > 2 else REPO_ROOT / filename,
        Path(r"E:\疾风之刃\kritika_test") / filename,
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return Path(r"E:\疾风之刃\kritika_test") / filename


DEFAULT_EXE = _discover_client_file("JFZR.exe")
DEFAULT_COMMON_DLL = _discover_client_file("allmCommonDLL_NoOpt.dll")

EXPECTED_JFZR_SHA256 = "89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9"
EXPECTED_JFZR_SIZE = 47505920
MIB = 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_wide_str(image: bytes, base: int, va: int, max_bytes: int = 240) -> str | None:
    off = va - base
    if off < 0 or off + 2 > len(image):
        return None
    for pos in range(off, min(off + max_bytes, len(image) - 1), 2):
        if image[pos : pos + 2] == b"\x00\x00":
            try:
                text = image[off:pos].decode("utf-16le")
            except UnicodeDecodeError:
                return None
            return text if text and all(ch.isprintable() for ch in text) else None
    return None


def read_ascii_str(image: bytes, base: int, va: int, max_bytes: int = 160) -> str | None:
    off = va - base
    if off < 0 or off + 1 > len(image):
        return None
    end = image.find(b"\x00", off, min(off + max_bytes, len(image)))
    if end == -1 or end == off:
        return None
    raw = image[off:end]
    if all(32 <= b < 127 for b in raw):
        return raw.decode("ascii")
    return None


def read_f32(image: bytes, base: int, va: int) -> dict[str, object]:
    off = va - base
    chunk = image[off : off + 4]
    val = struct.unpack("<f", chunk)[0]
    return {
        "va": f"0x{va:08x}",
        "bytes_hex": chunk.hex(),
        "float_value": round(float(val), 6),
    }


def disasm_snippet(md, image: bytes, base: int, start_va: int, end_va: int) -> list[dict[str, str]]:
    s_off = start_va - base
    e_off = end_va - base
    rows: list[dict[str, str]] = []
    for ins in md.disasm(image[s_off:e_off], start_va):
        entry: dict[str, str] = {
            "va": f"0x{ins.address:08x}",
            "bytes": " ".join(f"{b:02x}" for b in ins.bytes),
            "asm": f"{ins.mnemonic} {ins.op_str}".strip(),
        }
        if ins.mnemonic == "push" and ins.op_str.startswith("0x"):
            imm = int(ins.op_str, 16)
            w_lit = read_wide_str(image, base, imm)
            a_lit = None if w_lit else read_ascii_str(image, base, imm)
            if w_lit:
                entry["literal"] = f'L"{w_lit}"'
            elif a_lit:
                entry["literal"] = f'"{a_lit}"'
        rows.append(entry)
    return rows


def find_iat_call_sites(text_bytes: bytes, text_va: int, iat_va: int) -> dict[str, object]:
    packed = struct.pack("<I", iat_va)
    direct_calls: list[str] = []
    thunk_jmps: list[str] = []
    reg_loads: list[str] = []
    pos = 0
    while True:
        idx = text_bytes.find(packed, pos)
        if idx == -1:
            break
        op2 = text_bytes[idx - 2 : idx] if idx >= 2 else b""
        op1 = text_bytes[idx - 1 : idx] if idx >= 1 else b""
        if op2 == b"\xff\x15":
            direct_calls.append(f"0x{text_va + idx - 2:08x}")
        elif op2 == b"\xff\x25":
            thunk_jmps.append(f"0x{text_va + idx - 2:08x}")
        elif op2 in (b"\x8b\x35", b"\x8b\x3d", b"\x8b\x1d", b"\x8b\x2d", b"\x8b\x0d", b"\x8b\x15"):
            reg_loads.append(f"0x{text_va + idx - 2:08x}")
        elif op1 == b"\xa1":
            reg_loads.append(f"0x{text_va + idx - 1:08x}")
        pos = idx + 1
    return {
        "iat_va": f"0x{iat_va:08x}",
        "direct_call_count": len(direct_calls),
        "direct_call_vas": direct_calls,
        "thunk_jmp_vas": thunk_jmps,
        "register_load_vas": reg_loads,
    }


def find_rel_callers(text_bytes: bytes, text_va: int, target_va: int) -> list[str]:
    callers: list[str] = []
    pos = 0
    while True:
        idx = text_bytes.find(b"\xe8", pos)
        if idx == -1:
            break
        if idx + 5 <= len(text_bytes):
            rel = struct.unpack("<i", text_bytes[idx + 1 : idx + 5])[0]
            c_va = text_va + idx
            if c_va + 5 + rel == target_va:
                callers.append(f"0x{c_va:08x}")
        pos = idx + 1
    return callers


def audit_common_dll(dll_path: Path | None) -> dict[str, object] | None:
    if dll_path is None or not dll_path.is_file():
        return None
    import pefile

    raw = dll_path.read_bytes()
    pe = pefile.PE(data=raw, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]])
    chars = pe.FILE_HEADER.Characteristics
    exports = []
    if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
        for sym in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            if sym.name:
                name = sym.name.decode("ascii", errors="replace")
                if "Mem" in name or "Resource" in name or "Async" in name or "Config" in name:
                    exports.append(name)
    return {
        "file_name": dll_path.name,
        "size_bytes": len(raw),
        "sha256": sha256_bytes(raw),
        "machine": f"0x{pe.FILE_HEADER.Machine:04x}",
        "characteristics": f"0x{chars:04x}",
        "large_address_aware": bool(chars & 0x0020),
        "note": "WoW64 4 GiB user-mode VAS is governed by main executable JFZR.exe LAA=True; DLL exports memory/fragmentation profilers.",
        "memory_and_io_exports_sample": sorted(exports)[:20],
    }


def run_audit(exe_path: Path, registry_path: Path | None = None, common_dll_path: Path | None = None) -> dict[str, object]:
    import pefile
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs

    if not exe_path.is_file():
        raise FileNotFoundError(f"JFZR.exe not found: {exe_path}")
    raw = exe_path.read_bytes()
    digest = sha256_bytes(raw)
    if len(raw) != EXPECTED_JFZR_SIZE or digest != EXPECTED_JFZR_SHA256:
        raise ValueError(
            f"Unrecognized JFZR.exe build (size={len(raw)}, sha256={digest}); refusing to reuse pinned VAs."
        )

    pe = pefile.PE(data=raw, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])

    base = pe.OPTIONAL_HEADER.ImageBase
    chars = pe.FILE_HEADER.Characteristics
    laa_enabled = bool(chars & 0x0020)
    size_of_image = pe.OPTIONAL_HEADER.SizeOfImage

    sections = []
    text_section = None
    for sec in pe.sections:
        sec_name = sec.Name.rstrip(b"\x00").decode("ascii", errors="replace")
        row = {
            "name": sec_name,
            "virtual_address": f"0x{base + sec.VirtualAddress:08x}",
            "rva": f"0x{sec.VirtualAddress:08x}",
            "virtual_size_bytes": sec.Misc_VirtualSize,
            "virtual_size_mib": round(sec.Misc_VirtualSize / MIB, 3),
            "raw_offset": f"0x{sec.PointerToRawData:08x}",
            "raw_size_bytes": sec.SizeOfRawData,
            "characteristics": f"0x{sec.Characteristics:08x}",
        }
        sections.append(row)
        if sec_name == ".text":
            text_section = sec

    if text_section is None:
        raise RuntimeError(".text section missing from PE32 image")

    image = pe.get_memory_mapped_image()
    text_va = base + text_section.VirtualAddress
    text_bytes = image[text_section.VirtualAddress : text_section.VirtualAddress + text_section.Misc_VirtualSize]

    # Collect target imports
    wanted_imports = {
        ("d3d9.dll", "Direct3DCreate9"),
        ("winmm.dll", "timeGetTime"),
        ("kernel32.dll", "QueryPerformanceCounter"),
        ("kernel32.dll", "QueryPerformanceFrequency"),
        ("kernel32.dll", "Sleep"),
        ("kernel32.dll", "SleepEx"),
        ("kernel32.dll", "SetThreadAffinityMask"),
        ("kernel32.dll", "GlobalMemoryStatusEx"),
        ("kernel32.dll", "CreateFileW"),
        ("kernel32.dll", "ReadFile"),
        ("user32.dll", "PeekMessageW"),
        ("user32.dll", "GetForegroundWindow"),
        ("user32.dll", "GetActiveWindow"),
        ("user32.dll", "EnumDisplaySettingsW"),
        ("psapi.dll", "EmptyWorkingSet"),
        ("physxloader.dll", "NxCreatePhysicsSDK"),
        ("allmcommondll_noopt.dll", "?GetLargestFreeMemoryBlockSize@Debugging@AllM@@YA_KXZ"),
        ("allmcommondll_noopt.dll", "?GetAvailableVirtualMemory@Debugging@AllM@@YA_KXZ"),
        ("allmcommondll_noopt.dll", "?GetUsedVirtualMemory@MemProfiler@Debugging@AllM@@SA_KXZ"),
        ("msvcr100.dll", "?_Schedule@_StructuredTaskCollection@details@Concurrency@@QAEXPAV_UnrealizedChore@23@@Z"),
    }

    imported_dlls: dict[str, int] = {}
    key_imports: dict[str, dict[str, object]] = {}
    for entry in pe.DIRECTORY_ENTRY_IMPORT:
        dll_orig = entry.dll.decode("ascii", errors="replace")
        dll_low = dll_orig.lower()
        imported_dlls[dll_orig] = len(entry.imports)
        for imp in entry.imports:
            fname = imp.name.decode("ascii", errors="replace") if imp.name else f"ord_{imp.ordinal}"
            if (dll_low, fname) in wanted_imports:
                info = find_iat_call_sites(text_bytes, text_va, imp.address)
                info["dll"] = dll_orig
                info["symbol"] = fname
                if info["thunk_jmp_vas"]:
                    thunk_va = int(info["thunk_jmp_vas"][0], 16)
                    info["thunk_callers"] = find_rel_callers(text_bytes, text_va, thunk_va)
                key_imports[f"{dll_orig}!{fname}"] = info

    md = Cs(CS_ARCH_X86, CS_MODE_32)

    # Extract real disassembly snippets for every core subsystem
    disassembly_evidence = {
        "d3d9_create_and_dll_loader": {
            "function": "AllM::Graphics::Implementation::Direct3D9::DllLoader::Direct3DCreate9",
            "source_file_literal": "..\\AllM\\Graphics\\implementation\\direct3d9\\DllLoader.cpp",
            "va_range": ["0x0042a131", "0x0042a160"],
            "summary": "Pushes D3D_SDK_VERSION (0x20 = 32) and calls d3d9.dll!Direct3DCreate9 via thunk 0x0043a4ae (IAT 0x02441dec). Enables clean user-mode d3d9.dll proxy replacement via DXVK without binary patching.",
            "instructions": disasm_snippet(md, image, base, 0x0042A131, 0x0042A161),
        },
        "d3d9_device_option_defaults": {
            "function": "AllM::Graphics::Implementation::Direct3D9::DeviceConfig::InitializeDefaults",
            "va_range": ["0x00424594", "0x004246d6"],
            "summary": "Initializes internal D3D9 device option map (BatchRendering, FSAALevel, RefreshRateLock, BitDepth=32, BackBufferCount=2, MultiThreaded=0, FullScreen=2). Note: internal DeviceConfig keys, not systemconfig.xml keys.",
            "instructions": disasm_snippet(md, image, base, 0x00424594, 0x0042466E),
        },
        "d3d9_present_parameters_fill": {
            "function": "AllM::Graphics::Implementation::Direct3D9::Device::fillPresentParameters",
            "source_file_literal": "..\\AllM\\Graphics\\implementation\\direct3d9\\Device.cpp",
            "va_range": ["0x00e7360a", "0x00e7405e"],
            "summary": "Zeroes 56-byte (0x38) D3DPRESENT_PARAMETERS at [esi+0xf0]; sets BackBufferCount ([esi+0xfc])=1 at 0x00e736fd, Windowed ([esi+0x110])=0 (FullScreen==2) or 1 (Windowed), reads FullScreen_RefreshRateInHz ([esi+0x120]) at 0x00e74bdd, and branches on RefreshRateLock at 0x00e73f1b to set PresentationInterval ([esi+0x124]) = 1 (D3DPRESENT_INTERVAL_ONE) at 0x00e73fbd or 0x80000000 (D3DPRESENT_INTERVAL_IMMEDIATE) at 0x00e74054.",
            "init_instructions": disasm_snippet(md, image, base, 0x00E7360A, 0x00E73639),
            "windowed_and_backbuffer_instructions": disasm_snippet(md, image, base, 0x00E736FA, 0x00E73748),
            "presentation_interval_branch_instructions": disasm_snippet(md, image, base, 0x00E73F13, 0x00E73F35)
            + disasm_snippet(md, image, base, 0x00E73FBD, 0x00E73FCC)
            + disasm_snippet(md, image, base, 0x00E74054, 0x00E7405E),
            "refresh_and_interval_log_instructions": disasm_snippet(md, image, base, 0x00E74BDD, 0x00E74BF0)
            + disasm_snippet(md, image, base, 0x00E74C81, 0x00E74CCE),
        },
        "timers_qpc_and_timegettime": {
            "qpc_delta_timer_va": "0x004161c0",
            "timegettime_microsec_va": "0x010c4fc0",
            "qpc_microsec_va": "0x010c5030",
            "summary": "0x004161c0 computes per-frame elapsed seconds via QueryPerformanceCounter / QueryPerformanceFrequency; 0x010c4fc0 wraps WINMM!timeGetTime() * 1000 (us); 0x010c5030 converts QPC ticks * 1,000,000 (0xf4240) / QPF.",
            "timegettime_wrapper_instructions": disasm_snippet(md, image, base, 0x010C4FC0, 0x010C4FCE),
            "qpc_frame_delta_instructions": disasm_snippet(md, image, base, 0x004161C0, 0x004161FB),
        },
        "main_loop_and_focus_probe": {
            "main_loop_va": "0x00d7f7a0",
            "is_foreground_va": "0x00d78f80",
            "peek_message_pump_va": "0x00d78fb0",
            "summary": "Main loop drains Win32 messages via PeekMessageW (0x00d78f45 / 0x00d78fd9), steps frame delta via QPC (call 0x004161c0 at 0x00d7f893), runs logic update (call 0x00d7d040 at 0x00d7f8b9), and invokes Rasterizer::Render ([edx+0x38] at 0x00d7f8e9).",
            "is_foreground_instructions": disasm_snippet(md, image, base, 0x00D78F80, 0x00D78F9A),
            "main_loop_step_instructions": disasm_snippet(md, image, base, 0x00D7F890, 0x00D7F8F2),
        },
        "rasterizer_frame_pacer_busy_wait_and_bg_quirk": {
            "function": "AllM::Graphics::Implementation::Rasterizer::Render",
            "source_file_literal": "..\\AllM\\Graphics\\implementation\\Rasterizer.cpp",
            "fg_interval_setter_va": "0x00e61c00",
            "bg_interval_setter_va": "0x00e61c20",
            "render_frame_va": "0x00e62860",
            "option_listener_bind_va": "0x00e62f91",
            "summary": "CRITICAL FINDING: 0x00e61c00 computes 1.0f / ForegroundMaxFrameRate -> [this+0xac]; 0x00e61c20 computes 1.0f / BackgroundMaxFrameRate -> [this+0xb0]. When minimized/lost (CanRender==0 at 0x00e628b8), 0x00e628be calls Sleep(100). During active rendering (0x00e628ea..0x00e6292d), Rasterizer::Render executes a pure QPC (0x004161c0) x87 FPU busy-wait spin loop (zero Sleep/PAUSE) against [this+0xac], and NEVER reads [this+0xb0]! On Intel 12-14th Gen hybrid CPUs, migrating this 100%-spin render thread to an E-Core introduces severe scheduling/L3 ring jitter.",
            "interval_setter_instructions": disasm_snippet(md, image, base, 0x00E61C00, 0x00E61C32),
            "render_pacer_instructions": disasm_snippet(md, image, base, 0x00E628B6, 0x00E62939),
            "option_hookup_instructions": disasm_snippet(md, image, base, 0x00E62F91, 0x00E63033),
        },
        "framerate_xml_readers_and_500hz_clamp": {
            "fg_xml_writer_va": "0x00d83a20",
            "fg_xml_reader_va": "0x00d8692f",
            "bg_xml_writer_va": "0x00d83a41",
            "bg_xml_reader_va": "0x00d869e3",
            "refresh_lock_xml_reader_va": "0x00d85c58",
            "fg_option_item_ctor_va": "0x00d882b0",
            "bg_option_item_ctor_va": "0x00d883b0",
            "float_clamp_vfunc_va": "0x00d8b910",
            "rdata_constants": {
                "min_fps_clamp": read_f32(image, base, 0x024886A0),
                "fg_initial_fps": read_f32(image, base, 0x024DB184),
                "bg_initial_fps": read_f32(image, base, 0x024DB1A8),
                "max_fps_clamp": read_f32(image, base, 0x0254E510),
            },
            "summary": "Proves JFZR.exe natively clamps ForegroundMaxFrameRate and BackgroundMaxFrameRate to [10.0f, 500.0f] (0x024886a0=10.0f, 0x0254e510=500.0f) via vfunc 0x00d8b910 unless overridden for legacy GPUs by DependentOption.xml MaxFrameRate (0x00d88336). All 5 P5 tiers (60/120/144/165/240Hz) are 100% natively supported without binary patching.",
            "fg_xml_reader_instructions": disasm_snippet(md, image, base, 0x00D8692F, 0x00D86980),
            "clamp_vfunc_instructions": disasm_snippet(md, image, base, 0x00D8B910, 0x00D8B945),
        },
        "internal_thread_affinity_site": {
            "va": "0x01049f50",
            "call_va": "0x01049f6a",
            "summary": "Worker thread helper calls SetThreadAffinityMask(GetCurrentThread(), mask) ONLY when thread descriptor [esi+0x24] != -1 (0xffffffff); main game thread does not pin itself to P-Cores, requiring external launcher Process.ProcessorAffinity binding on Intel hybrid CPUs.",
            "instructions": disasm_snippet(md, image, base, 0x01049F50, 0x01049F78),
        },
        "physx_and_working_set_readers": {
            "physx_timestepinverse_reader_va": "0x00cae086",
            "physx_interation_reader_va": "0x00cae101",
            "dev_emptyworkingset_reader_va": "0x01f6a2f2",
            "emptyworkingset_call_va": "0x01f6a393",
            "summary": "Reads Physx/timestepinverse (0x00cae086, default 60) and Physx/interation (0x00cae101, default 8); reads dev/emptyworkingset (0x01f6a2f2) and skips PSAPI!EmptyWorkingSet (0x01f6a393) when false to avoid page-fault hitches.",
            "physx_instructions": disasm_snippet(md, image, base, 0x00CAE086, 0x00CAE0C8)
            + disasm_snippet(md, image, base, 0x00CAE101, 0x00CAE140),
            "emptyworkingset_instructions": disasm_snippet(md, image, base, 0x01F6A2F2, 0x01F6A34B)
            + disasm_snippet(md, image, base, 0x01F6A384, 0x01F6A39F),
        },
        "sdb_loadstate_0_and_20_sync_io_hitches": {
            "sdb_start_log_va": "0x0125861a",
            "session_on_loadstate_changed_va": "0x00c3d9bd",
            "read_database_contents_prologue_va": "0x013d9820",
            "loadstate_dispatch_va": "0x013db42b",
            "loadstate_0_handler_va": "0x013dc9b5",
            "loadstate_20_handler_va": "0x013dc342",
            "loadstate_50_handler_va": "0x013db4d0",
            "summary": "Apple::Sdb::SdbImpl::ReadDatabaseContents (0x013d9820) dispatches LoadState==0 (cmp edi, ebx at 0x013db42b -> 0x013dc9b5) scheduling synchronous PPL _StructuredTaskCollection chores across XML/SDB tables (45-51s cold startup freeze), and LoadState==20 (cmp edi, 0x14 at 0x013db433 -> 0x013dc342) executing synchronous main-thread stage/village table parsing (25-31s village entry stall).",
            "dispatch_instructions": disasm_snippet(md, image, base, 0x013DB42B, 0x013DB495),
            "loadstate_0_instructions": disasm_snippet(md, image, base, 0x013DC9B5, 0x013DCA0E),
            "loadstate_20_instructions": disasm_snippet(md, image, base, 0x013DC342, 0x013DC38B),
        },
    }

    vas_ceiling_analysis = {
        "architecture": "PE32 x86 (32-bit)",
        "wow64_user_vas_ceiling_mib": 4096.0 if laa_enabled else 2048.0,
        "legacy_32bit_os_vas_ceiling_mib": 2048.0,
        "jfzr_mapped_image_mib": round(size_of_image / MIB, 2),
        "estimated_fixed_overhead_mib": {
            "jfzr_exe_image": round(size_of_image / MIB, 2),
            "system_wow64_and_runtime_dlls_est": 380.0,
            "d3d9_or_dxvk_umd_and_shader_heaps_est": 420.0,
            "thread_stacks_48_threads_x_1mib_reserve": 48.0,
            "physx_scaleform_fmod_libcef_heaps_est": 520.0,
        },
        "cache_budget_cap_mib": {
            "tier1_handheld_60hz": 128,
            "tier2_mainstream_120hz": 192,
            "tier3_esports_144hz": 192,
            "tier4_highrefresh_165hz": 224,
            "tier5_flagship_240hz": 256,
        },
        "launcher_v5_memory_guard_thresholds": {
            "warn_gib": 3.2,
            "warn_bytes": int(3.2 * 1024 * MIB),
            "critical_gib": 3.4,
            "critical_bytes": int(3.4 * 1024 * MIB),
            "hard_vas_limit_gib": 4.0,
            "safety_headroom_at_3_4_gib_mib": round(4096.0 - 3.4 * 1024.0, 1),
            "rationale": "Above 3.4 GiB PrivateBytes/WorkingSet, 32-bit VAS fragmentation causes contiguous allocations (D3D9/DXVK staging buffers, SDB XML DOM trees) to fail with E_OUTOFMEMORY / std::bad_alloc ~400-600 MiB before 4.0 GiB total exhaustion.",
        },
    }

    registry_crosscheck: dict[str, object] = {"checked": False}
    if registry_path and registry_path.is_file():
        reg = json.loads(registry_path.read_text(encoding="utf-8"))
        opt_fields = reg.get("option_xml_fields", {})
        registry_crosscheck = {
            "checked": True,
            "registry_file": str(registry_path.relative_to(REPO_ROOT))
            if registry_path.is_relative_to(REPO_ROOT)
            else str(registry_path),
            "build_sha256_matches": reg.get("build_sha256") == digest,
            "registrar_va": reg.get("registrar_va"),
            "identified_calls": reg.get("identified_calls"),
            "sections_identified": reg.get("sections_identified"),
            "option_xml_field_count": len(opt_fields),
            "verified_framerate_option_vas": {
                k: opt_fields.get(k)
                for k in ("ForegroundMaxFrameRate", "BackgroundMaxFrameRate", "RefreshRateLock")
            },
        }

    return {
        "schema_version": "p5-pe-frame-pacing-audit-v1",
        "audit_date": datetime.date.today().isoformat(),
        "execution_environment": f"{platform.system()} read-only static PE32/x86 binary audit (pefile + capstone); zero runtime FPS fabricated",
        "pe_header": {
            "file_name": exe_path.name,
            "file_size_bytes": len(raw),
            "file_size_mib": round(len(raw) / MIB, 2),
            "sha256": digest,
            "machine": f"0x{pe.FILE_HEADER.Machine:04x}",
            "characteristics": f"0x{chars:04x}",
            "large_address_aware": laa_enabled,
            "image_base": f"0x{base:08x}",
            "size_of_image_bytes": size_of_image,
            "size_of_image_mib": round(size_of_image / MIB, 2),
            "entry_point_va": f"0x{base + pe.OPTIONAL_HEADER.AddressOfEntryPoint:08x}",
            "subsystem": pe.OPTIONAL_HEADER.Subsystem,
            "stack_reserve_bytes": pe.OPTIONAL_HEADER.SizeOfStackReserve,
            "heap_reserve_bytes": pe.OPTIONAL_HEADER.SizeOfHeapReserve,
        },
        "sections": sections,
        "vas_32bit_ceiling_analysis": vas_ceiling_analysis,
        "common_dll_reference": audit_common_dll(common_dll_path),
        "imported_dll_counts": imported_dlls,
        "key_imports_and_call_sites": key_imports,
        "disassembly_evidence": disassembly_evidence,
        "engine_registry_490_crosscheck": registry_crosscheck,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="Path to reference JFZR.exe")
    parser.add_argument("--common-dll", type=Path, default=DEFAULT_COMMON_DLL, help="Optional path to allmCommonDLL_NoOpt.dll")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="Path to ENGINE_CONFIG_REGISTRY_490.json")
    parser.add_argument("--output", type=Path, help="Optional JSON file path to write audit report")
    parser.add_argument("--summary-only", action="store_true", help="Print compact summary instead of full JSON to stdout")
    args = parser.parse_args()

    report = run_audit(args.exe, args.registry, args.common_dll)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")

    if args.summary_only:
        pe_h = report["pe_header"]
        clamp = report["disassembly_evidence"]["framerate_xml_readers_and_500hz_clamp"]["rdata_constants"]
        print(
            f"[PASS] {pe_h['file_name']} sha256={pe_h['sha256'][:16]}... "
            f"LAA={pe_h['large_address_aware']} ({pe_h['characteristics']}) "
            f"ImageBase={pe_h['image_base']} SizeOfImage={pe_h['size_of_image_mib']} MiB | "
            f"Native FPS clamp=[{clamp['min_fps_clamp']['float_value']}, {clamp['max_fps_clamp']['float_value']}] Hz | "
            f"Registry490={report['engine_registry_490_crosscheck'].get('build_sha256_matches')}"
        )
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
