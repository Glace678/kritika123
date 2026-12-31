# 【模块职责】构建防御性合成 PE32/PE32+ 样本并验证 15 类篡改检出与 0 误报基线。
# 【上游入口与下游输出】通过 unittest 直接运行，经 importlib.util 加载目标取证模块并断言结果。
# 【线程模型与不变量】所有合成样本仅写入临时目录且不含可执行载荷，绝不触碰仓库存量文件。
# 【安全修改指南】新增篡改样本用例后同步运行 unittest 与 readability_lint 校验门禁。

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parent / "dll_resource_hash_manifest.py"
SPEC = importlib.util.spec_from_file_location("dll_resource_hash_manifest", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


def _align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def _build_import_section(
    imports: list[tuple[str, list[str | int]]],
    base_rva: int,
    is_pe32_plus: bool,
) -> tuple[bytes, int]:
    if not imports:
        return b"\x00" * 0x200, 0
    step = 8 if is_pe32_plus else 4
    fmt = "<Q" if is_pe32_plus else "<I"
    ord_flag = 1 << 63 if is_pe32_plus else 1 << 31
    desc_table_size = (len(imports) + 1) * 20
    payload = bytearray(desc_table_size)
    descriptors: list[bytes] = []
    for dll_name, funcs in imports:
        thunk_off = len(payload)
        thunk_rva = base_rva + thunk_off
        payload.extend(b"\x00" * ((len(funcs) + 1) * step))
        name_rva = base_rva + len(payload)
        payload.extend(dll_name.encode("ascii") + b"\x00")
        for idx, entry in enumerate(funcs):
            if isinstance(entry, int):
                val = ord_flag | (entry & 0xFFFF)
            else:
                val = base_rva + len(payload)
                payload.extend(struct.pack("<H", idx) + entry.encode("ascii") + b"\x00")
            struct.pack_into(fmt, payload, thunk_off + idx * step, val)
        descriptors.append(struct.pack("<IIIII", thunk_rva, 0, 0, name_rva, thunk_rva))
    descriptors.append(b"\x00" * 20)
    payload[0:desc_table_size] = b"".join(descriptors)
    padded_size = _align_up(max(len(payload), 0x200), 0x200)
    payload.extend(b"\x00" * (padded_size - len(payload)))
    return bytes(payload), desc_table_size


def _make_section_header(
    raw_name: bytes,
    vsize: int,
    vaddr: int,
    raw_size: int,
    raw_ptr: int,
    chars: int,
) -> bytes:
    name_padded = (raw_name + b"\x00" * 8)[:8]
    return name_padded + struct.pack("<IIIIIIHHI", vsize, vaddr, raw_size, raw_ptr, 0, 0, 0, 0, chars)


def build_synthetic_pe(
    *,
    is_pe32_plus: bool = False,
    is_dll: bool = False,
    text_body: bytes = b"\x90" * 64,
    imports: list[tuple[str, list[str | int]]] | None = None,
    extra_sections: list[tuple[bytes, bytes, int]] | None = None,
    import_rva_override: int | None = None,
) -> bytes:
    imp_list = imports if imports is not None else [("KERNEL32.dll", ["GetTickCount", "ExitProcess"])]
    extras = extra_sections or []
    rdata_bytes, imp_size = _build_import_section(imp_list, 0x2000, is_pe32_plus)
    text_padded = text_body + b"\x00" * (_align_up(max(len(text_body), 0x200), 0x200) - len(text_body))
    e_lfanew = 0x80
    dos = bytearray(e_lfanew)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 60, e_lfanew)
    opt_size = 240 if is_pe32_plus else 224
    machine = 0x8664 if is_pe32_plus else 0x014C
    chars = 0x2002 if is_dll else 0x0002
    coff = struct.pack("<HHIIIHH", machine, 2 + len(extras), 0, 0, 0, opt_size, chars)
    opt = bytearray(opt_size)
    struct.pack_into("<H", opt, 0, 0x020B if is_pe32_plus else 0x010B)
    struct.pack_into("<I", opt, 108 if is_pe32_plus else 92, 16)
    imp_rva = 0x2000 if imp_list else 0
    if import_rva_override is not None:
        imp_rva = import_rva_override
    struct.pack_into("<II", opt, 120 if is_pe32_plus else 104, imp_rva, imp_size)
    raw_cursor = 0x400
    sec_headers = [
        _make_section_header(b".text", len(text_body), 0x1000, len(text_padded), raw_cursor, 0x60000020),
    ]
    raw_cursor += len(text_padded)
    sec_headers.append(
        _make_section_header(b".rdata", len(rdata_bytes), 0x2000, len(rdata_bytes), raw_cursor, 0x40000040)
    )
    raw_cursor += len(rdata_bytes)
    extra_blobs: list[bytes] = []
    for idx, (sec_name, sec_data, sec_chars) in enumerate(extras):
        padded = sec_data + b"\x00" * (_align_up(max(len(sec_data), 0x200), 0x200) - len(sec_data))
        sec_headers.append(
            _make_section_header(
                sec_name, len(sec_data), 0x3000 + idx * 0x1000, len(padded), raw_cursor, sec_chars
            )
        )
        raw_cursor += len(padded)
        extra_blobs.append(padded)
    header_blob = bytes(dos) + b"PE\x00\x00" + coff + bytes(opt) + b"".join(sec_headers)
    header_pad = b"\x00" * (0x400 - len(header_blob))
    return header_blob + header_pad + text_padded + rdata_bytes + b"".join(extra_blobs)


def _finding_codes(report: object) -> set[str]:
    return {item.code for item in report.findings}


class TestPeIatSideloadForensics(unittest.TestCase):
    def test_clean_pe32_and_pe32plus_zero_false_positives(self) -> None:
        pe32 = build_synthetic_pe(
            is_pe32_plus=False,
            imports=[("KERNEL32.dll", ["GetTickCount", 42]), ("D3D9.DLL", ["Direct3DCreate9"])],
        )
        rep32 = MOD.analyze_pe_bytes(pe32, "JFZR.exe")
        self.assertEqual(rep32.status, "ok")
        self.assertFalse(rep32.has_alerts())
        self.assertEqual(rep32.architecture, "PE32")
        self.assertIn(".text", rep32.section_hashes)
        self.assertIn(".rdata", rep32.section_hashes)
        self.assertEqual(rep32.imports["kernel32.dll"], ["GetTickCount", "ordinal#42"])
        self.assertEqual(rep32.ordinal_imports["kernel32.dll"], [42])
        self.assertEqual(rep32.imported_proxy_dlls, ["d3d9.dll"])

        pe64 = build_synthetic_pe(
            is_pe32_plus=True,
            imports=[("KERNEL32.dll", ["LoadLibraryW", "GetProcAddress"])],
        )
        rep64 = MOD.analyze_pe_bytes(pe64, "Launcher64.exe")
        self.assertEqual(rep64.status, "ok")
        self.assertFalse(rep64.has_alerts())
        self.assertEqual(rep64.architecture, "PE32+")
        self.assertEqual(rep64.imports["kernel32.dll"], ["LoadLibraryW", "GetProcAddress"])

    def test_pinned_dxvk_d3d9_whitelist_zero_false_positives(self) -> None:
        exe_bytes = build_synthetic_pe(imports=[("KERNEL32.dll", ["GetTickCount"])])
        dxvk_bytes = build_synthetic_pe(is_dll=True, imports=[("KERNEL32.dll", ["GetModuleHandleW"])])
        dxvk_sha = MOD.sha256_bytes(dxvk_bytes)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "JFZR.exe").write_bytes(exe_bytes)
            (root / "d3d9.dll").write_bytes(dxvk_bytes)
            whitelist = {"d3d9.dll": [dxvk_sha]}
            baseline = MOD.build_manifest(root, proxy_whitelist=whitelist)
            scan = MOD.scan_directory(root, proxy_whitelist=whitelist, baseline=baseline)
            self.assertEqual(scan.status, "ok")
            self.assertFalse(scan.has_alerts())
            self.assertTrue(scan.files["d3d9.dll"].whitelisted_proxy)
            wl_path = root / "wl.json"
            bl_path = root / "bl.json"
            wl_path.write_text(json.dumps(whitelist), encoding="utf-8")
            bl_path.write_text(json.dumps(baseline), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                code = MOD.main([str(root), "--whitelist", str(wl_path), "--baseline", str(bl_path)])
            self.assertEqual(code, 0)

    def test_tamper_01_and_02_text_and_rdata_one_byte_hotpatch(self) -> None:
        clean = build_synthetic_pe(text_body=b"\x90" * 64)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "JFZR.exe"
            exe.write_bytes(clean)
            baseline = MOD.build_manifest(root)
            patched_text = bytearray(clean)
            patched_text[0x400] ^= 0x01
            exe.write_bytes(bytes(patched_text))
            scan_text = MOD.scan_directory(root, baseline=baseline)
            self.assertTrue(scan_text.has_alerts())
            self.assertIn("BASELINE_SECTION_HASH_MISMATCH", _finding_codes(scan_text.files["JFZR.exe"]))

            patched_rdata = bytearray(clean)
            patched_rdata[0x600 + 0x1FF] ^= 0xFF
            exe.write_bytes(bytes(patched_rdata))
            scan_rdata = MOD.scan_directory(root, baseline=baseline)
            self.assertTrue(scan_rdata.has_alerts())
            self.assertIn("BASELINE_SECTION_HASH_MISMATCH", _finding_codes(scan_rdata.files["JFZR.exe"]))

    def test_tamper_03_to_06_forged_sections_and_bounds_overflow(self) -> None:
        hook_pe = build_synthetic_pe(extra_sections=[(b".hook", b"\xCC" * 32, 0x60000020)])
        rep_hook = MOD.analyze_pe_bytes(hook_pe, "JFZR.exe")
        self.assertIn("SUSPICIOUS_SECTION_NAME", _finding_codes(rep_hook))
        self.assertIn(".hook", rep_hook.section_hashes)

        inject_pe = build_synthetic_pe(extra_sections=[(b".inject", b"\x90" * 32, 0x60000020)])
        self.assertIn("SUSPICIOUS_SECTION_NAME", _finding_codes(MOD.analyze_pe_bytes(inject_pe, "JFZR.exe")))

        nonprint_pe = build_synthetic_pe(extra_sections=[(b"\x01\x02\xff\x00", b"\x90" * 16, 0x40000040)])
        self.assertIn("SUSPICIOUS_SECTION_NAME", _finding_codes(MOD.analyze_pe_bytes(nonprint_pe, "JFZR.exe")))

        oob_pe = bytearray(build_synthetic_pe())
        sec0_raw_size_off = 0x80 + 4 + 20 + 224 + 16
        struct.pack_into("<I", oob_pe, sec0_raw_size_off, 0x00FFFFFF)
        rep_oob = MOD.analyze_pe_bytes(bytes(oob_pe), "JFZR.exe")
        self.assertIn("SECTION_OUT_OF_BOUNDS", _finding_codes(rep_oob))

    def test_tamper_07_to_10_iat_hijack_and_injection_apis(self) -> None:
        clean = build_synthetic_pe(imports=[("KERNEL32.dll", ["GetTickCount", "ExitProcess"])])
        hijacked = build_synthetic_pe(imports=[("KERNEL32.dll", ["HookTickCnt", "ExitProcess"])])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "JFZR.exe").write_bytes(clean)
            baseline = MOD.build_manifest(root)
            (root / "JFZR.exe").write_bytes(hijacked)
            scan = MOD.scan_directory(root, baseline=baseline)
            self.assertIn("BASELINE_IAT_MISMATCH", _finding_codes(scan.files["JFZR.exe"]))

        inj1 = build_synthetic_pe(
            imports=[("KERNEL32.dll", ["VirtualAllocEx", "WriteProcessMemory", "CreateRemoteThread"])]
        )
        rep1 = MOD.analyze_pe_bytes(inj1, "mod.dll")
        self.assertIn("SUSPICIOUS_INJECTION_API", _finding_codes(rep1))
        self.assertEqual(len([f for f in rep1.findings if f.code == "SUSPICIOUS_INJECTION_API"]), 3)

        inj2 = build_synthetic_pe(
            is_pe32_plus=True,
            imports=[("ntdll.dll", ["NtCreateThreadEx"]), ("kernel32.dll", ["QueueUserAPC"])],
        )
        self.assertIn("SUSPICIOUS_INJECTION_API", _finding_codes(MOD.analyze_pe_bytes(inj2, "mod64.dll")))

        inj3 = build_synthetic_pe(
            imports=[("user32.dll", ["SetWindowsHookExW"]), ("kernel32.dll", ["LoadLibraryA", "OpenProcess"])]
        )
        codes3 = _finding_codes(MOD.analyze_pe_bytes(inj3, "hook.dll"))
        self.assertIn("SUSPICIOUS_INJECTION_API", codes3)
        self.assertIn("INJECTION_API_COMBO", codes3)

    def test_tamper_11_to_13_unregistered_and_tampered_proxy_dlls(self) -> None:
        dll_bytes = build_synthetic_pe(is_dll=True, imports=[("KERNEL32.dll", ["GetModuleHandleW"])])
        dxvk_sha = MOD.sha256_bytes(dll_bytes)
        tampered = bytearray(dll_bytes)
        tampered[0x400] ^= 0x55

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "d3d9.dll").write_bytes(dll_bytes)
            scan_no_wl = MOD.scan_directory(root)
            self.assertIn("UNREGISTERED_PROXY_DLL", _finding_codes(scan_no_wl.files["d3d9.dll"]))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(MOD.main([str(root)]), 1)

            (root / "d3d9.dll").write_bytes(bytes(tampered))
            scan_mismatch = MOD.scan_directory(root, proxy_whitelist={"d3d9.dll": [dxvk_sha]})
            self.assertIn("UNREGISTERED_PROXY_DLL", _finding_codes(scan_mismatch.files["d3d9.dll"]))
            self.assertFalse(scan_mismatch.files["d3d9.dll"].whitelisted_proxy)

        for proxy_name in ("dxgi.dll", "version.dll", "winmm.dll", "dbghelp.dll", "wsock32.dll"):
            rep = MOD.analyze_pe_bytes(dll_bytes, proxy_name)
            self.assertIn("UNREGISTERED_PROXY_DLL", _finding_codes(rep), msg=proxy_name)

    def test_tamper_14_and_15_malformed_headers_and_corrupt_import_rva(self) -> None:
        rep_trunc = MOD.analyze_pe_bytes(b"MZ\x00\x00", "broken.exe")
        self.assertEqual(rep_trunc.status, "error")
        self.assertTrue(rep_trunc.errors)

        bad_mz = bytearray(build_synthetic_pe())
        bad_mz[0:2] = b"ZM"
        self.assertEqual(MOD.analyze_pe_bytes(bytes(bad_mz), "bad_mz.exe").status, "error")

        bad_lfanew = bytearray(build_synthetic_pe())
        struct.pack_into("<I", bad_lfanew, 60, 0x00FFFFFF)
        self.assertEqual(MOD.analyze_pe_bytes(bytes(bad_lfanew), "bad_lfanew.exe").status, "error")

        bad_pe = bytearray(build_synthetic_pe())
        bad_pe[0x80:0x84] = b"PX\x00\x00"
        self.assertEqual(MOD.analyze_pe_bytes(bytes(bad_pe), "bad_pe.exe").status, "error")

        bad_magic = bytearray(build_synthetic_pe())
        struct.pack_into("<H", bad_magic, 0x80 + 24, 0x9999)
        self.assertEqual(MOD.analyze_pe_bytes(bytes(bad_magic), "bad_magic.exe").status, "error")

        bad_imp = build_synthetic_pe(import_rva_override=0x00990000)
        rep_imp = MOD.analyze_pe_bytes(bad_imp, "bad_imp.exe")
        self.assertIn("INVALID_IMPORT_DIRECTORY", _finding_codes(rep_imp))

    def test_15_class_detection_matrix_100_percent(self) -> None:
        clean_dll = build_synthetic_pe(is_dll=True, imports=[("KERNEL32.dll", ["GetTickCount"])])
        oob_pe = bytearray(build_synthetic_pe())
        struct.pack_into("<I", oob_pe, 0x80 + 4 + 20 + 224 + 16, 0x00FFFFFF)
        bad_pe = bytearray(build_synthetic_pe())
        bad_pe[0x80:0x84] = b"NOPE"
        samples = [
            ("forged_hook", build_synthetic_pe(extra_sections=[(b".hook", b"\x90" * 16, 0x60000020)]), "a.exe"),
            (
                "forged_inject",
                build_synthetic_pe(extra_sections=[(b".inject", b"\x90" * 16, 0x60000020)]),
                "b.exe",
            ),
            ("blank_sec", build_synthetic_pe(extra_sections=[(b"        ", b"\x90" * 16, 0x40000040)]), "c.exe"),
            (
                "nonprint_sec",
                build_synthetic_pe(extra_sections=[(b"\x01\xff", b"\x90" * 16, 0x40000040)]),
                "d.exe",
            ),
            ("sec_oob", bytes(oob_pe), "e.exe"),
            ("api_valloc", build_synthetic_pe(imports=[("kernel32.dll", ["VirtualAllocEx"])]), "f.dll"),
            ("api_wpm", build_synthetic_pe(imports=[("kernel32.dll", ["WriteProcessMemory"])]), "g.dll"),
            ("api_crt", build_synthetic_pe(imports=[("kernel32.dll", ["CreateRemoteThread"])]), "h.dll"),
            ("api_ntct", build_synthetic_pe(imports=[("ntdll.dll", ["NtCreateThreadEx"])]), "i.dll"),
            ("api_apc", build_synthetic_pe(imports=[("kernel32.dll", ["QueueUserAPC"])]), "j.dll"),
            ("api_hook", build_synthetic_pe(imports=[("user32.dll", ["SetWindowsHookExA"])]), "k.dll"),
            (
                "api_combo",
                build_synthetic_pe(imports=[("kernel32.dll", ["LoadLibraryW", "OpenProcess"])]),
                "l.dll",
            ),
            ("proxy_d3d9", clean_dll, "d3d9.dll"),
            ("proxy_dxgi", clean_dll, "dxgi.dll"),
            ("corrupt_pe", bytes(bad_pe), "m.exe"),
        ]
        detected = [label for label, blob, name in samples if MOD.analyze_pe_bytes(blob, name).has_alerts()]
        self.assertEqual(len(detected), len(samples))


if __name__ == "__main__":
    unittest.main()
