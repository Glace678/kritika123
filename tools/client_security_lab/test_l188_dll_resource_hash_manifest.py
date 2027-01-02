# 【模块职责】合并验证双格式确定性清单、协议契约、CLI 退出码与 15 类 PE/IAT 篡改检出矩阵。
# 【上游入口与下游输出】由 python3 -m unittest 执行，构造合成 PE32/PE32+ 与资源目录断言全量规则。
# 【线程模型与不变量】所有合成样本写入独立临时目录，零第三方依赖且绝不触碰仓内任何存量资产。
# 【安全修改指南】增改检测规则或协议契约时同步补齐正反用例，严禁弱化既有检出率与零误报断言。
"""Unified unit tests for manifest generation, binary seal, contract, CLI, and 15-class PE forensics."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dll_resource_hash_manifest as mod

WHITELIST_LINE_RE = re.compile(r"^(dll|module|resource|res)\|[a-z0-9_./-]+\|[0-9a-f]{64}$")


def _align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def _build_import_section(
    imports: list[tuple[str, list[str | int]]], base_rva: int, is_pe32_plus: bool,
) -> tuple[bytes, int]:
    if not imports:
        return b"\x00" * 0x200, 0
    step, fmt, ord_flag = (8, "<Q", 1 << 63) if is_pe32_plus else (4, "<I", 1 << 31)
    desc_size = (len(imports) + 1) * 20
    payload = bytearray(desc_size)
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
    payload[0:desc_size] = b"".join(descriptors)
    padded = _align_up(max(len(payload), 0x200), 0x200)
    payload.extend(b"\x00" * (padded - len(payload)))
    return bytes(payload), desc_size


def _make_sec_hdr(raw_name: bytes, vsize: int, vaddr: int, rsize: int, rptr: int, chars: int) -> bytes:
    return (raw_name + b"\x00" * 8)[:8] + struct.pack("<IIIIIIHHI", vsize, vaddr, rsize, rptr, 0, 0, 0, 0, chars)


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
    rdata, imp_size = _build_import_section(imp_list, 0x2000, is_pe32_plus)
    text_pad = text_body + b"\x00" * (_align_up(max(len(text_body), 0x200), 0x200) - len(text_body))
    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 60, 0x80)
    opt_size = 240 if is_pe32_plus else 224
    coff = struct.pack(
        "<HHIIIHH", 0x8664 if is_pe32_plus else 0x014C, 2 + len(extras),
        0, 0, 0, opt_size, 0x2002 if is_dll else 0x0002,
    )
    opt = bytearray(opt_size)
    struct.pack_into("<H", opt, 0, 0x020B if is_pe32_plus else 0x010B)
    struct.pack_into("<I", opt, 108 if is_pe32_plus else 92, 16)
    imp_rva = 0x2000 if imp_list else 0
    if import_rva_override is not None:
        imp_rva = import_rva_override
    struct.pack_into("<II", opt, 120 if is_pe32_plus else 104, imp_rva, imp_size)
    cursor = 0x400
    secs = [_make_sec_hdr(b".text", len(text_body), 0x1000, len(text_pad), cursor, 0x60000020)]
    cursor += len(text_pad)
    secs.append(_make_sec_hdr(b".rdata", len(rdata), 0x2000, len(rdata), cursor, 0x40000040))
    cursor += len(rdata)
    extra_blobs: list[bytes] = []
    for idx, (sec_name, sec_data, sec_chars) in enumerate(extras):
        padded = sec_data + b"\x00" * (_align_up(max(len(sec_data), 0x200), 0x200) - len(sec_data))
        secs.append(_make_sec_hdr(sec_name, len(sec_data), 0x3000 + idx * 0x1000, len(padded), cursor, sec_chars))
        cursor += len(padded)
        extra_blobs.append(padded)
    hdr = bytes(dos) + b"PE\x00\x00" + coff + bytes(opt) + b"".join(secs)
    return hdr + b"\x00" * (0x400 - len(hdr)) + text_pad + rdata + b"".join(extra_blobs)


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = mod.main(argv)
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _create_sample_client_dir(root: Path) -> None:
    (root / "Bin").mkdir(parents=True, exist_ok=True)
    (root / "Data" / "Stage").mkdir(parents=True, exist_ok=True)
    exe_pe = build_synthetic_pe(
        text_body=b"\x90\x90\xC3\x90",
        imports=[("KERNEL32.dll", ["GetTickCount", "ExitProcess"]), ("user32.dll", ["GetMessageW"])],
    )
    dll_pe = build_synthetic_pe(
        is_dll=True, text_body=b"\x55\x8B\xEC\x5D\xC3", imports=[("ntdll.dll", ["RtlCopyMemory"])],
    )
    (root / "Bin" / "KritikaClient.exe").write_bytes(exe_pe)
    (root / "Bin" / "GameCore.dll").write_bytes(dll_pe)
    (root / "Data" / "Stage" / "stage_01.pak").write_bytes(b"KRITIKA_PAK_V1_DATA")
    (root / "Data" / "skill_table.sdb").write_bytes(b"SKILL_SDB_BINARY_PAYLOAD")


def _codes(report: dict[str, object]) -> set[str]:
    return {item["code"] for item in report["findings"]}


class UnifiedManifestAndForensicsTests(unittest.TestCase):
    def test_generate_determinism_and_whitelist_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client"
            _create_sample_client_dir(client_dir)
            out1, out2 = base / "run1", base / "run2"
            for out_dir in (out1, out2):
                rc, stdout, stderr = _run_cli([
                    "generate", "--root", str(client_dir),
                    "--out-json", str(out_dir / "manifest.json"),
                    "--out-bin", str(out_dir / "manifest.bin"),
                    "--out-whitelist", str(out_dir / "whitelist.txt"),
                    "--whitelist-version", "2026.01",
                ])
                self.assertEqual(rc, 0, stderr)
                self.assertIn("json_sha256", stdout)
            for fname in ("manifest.json", "manifest.bin", "whitelist.txt"):
                b1, b2 = (out1 / fname).read_bytes(), (out2 / fname).read_bytes()
                self.assertEqual(hashlib.sha256(b1).hexdigest(), hashlib.sha256(b2).hexdigest())
                self.assertEqual(b1, b2)
            wl_lines = (out1 / "whitelist.txt").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(wl_lines), 4)
            for line in wl_lines:
                self.assertRegex(line, WHITELIST_LINE_RE)
                _, rel_path, digest = line.split("|")
                self.assertFalse(rel_path.startswith("./") or rel_path.startswith("/"))
                self.assertNotEqual(digest, mod.ZERO_SHA256)

    def test_binary_roundtrip_and_tamper_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client_dir = Path(tmp) / "client"
            _create_sample_client_dir(client_dir)
            manifest = mod.build_manifest(client_dir)
            raw_bin = mod.encode_binary_manifest(manifest)
            self.assertTrue(raw_bin.startswith(mod.BINARY_MAGIC))
            decoded = mod.decode_binary_manifest(raw_bin)
            self.assertEqual(decoded["entries"], manifest["entries"])
            dll_entry = next(e for e in decoded["entries"] if e["path"] == "bin/gamecore.dll")
            self.assertEqual(len(dll_entry["code_section_sha256"]), 64)
            self.assertEqual(len(dll_entry["iat_sha256"]), 64)
            self.assertIn(".text", dll_entry["section_hashes"])
            self.assertIn(".rdata", dll_entry["section_hashes"])
            corrupted_seal = raw_bin[:-1] + bytes([raw_bin[-1] ^ 0xFF])
            re_sealed = raw_bin[:-32] + b"\xAA" + hashlib.sha256(raw_bin[:-32] + b"\xAA").digest()
            for bad_blob in (raw_bin + b"\x00", raw_bin[:-1], corrupted_seal, re_sealed):
                with self.assertRaises(mod.ManifestError):
                    mod.decode_binary_manifest(bad_blob)

    def test_protocol_contract_and_path_normalization_pr2502(self) -> None:
        self.assertEqual(mod.normalize_path(".\\Bin//GameCore.DLL"), "bin/gamecore.dll")
        self.assertEqual(mod.normalize_path("/./Data/Stage/stage_01.pak"), "data/stage/stage_01.pak")
        self.assertEqual(mod.normalize_path("data/x/../skill.pak/"), "data/skill.pak")
        for bad_path in ("../skill.pak", "data/../../skill.pak", "data/\x00a.pak", "data/a\n.pak", "a\x7f.pak"):
            with self.assertRaises(mod.ManifestError):
                mod.normalize_path(bad_path)
        for bad_hash in ("0" * 64, "", "g" * 64):
            with self.assertRaises(mod.ManifestError):
                mod.validate_sha256_hex(bad_hash)
        good_hash = "a" * 64
        for dev_op in mod.DEV_ENV_OPCODES:
            bad = {
                "category": "dll", "code_section_sha256": "", "file_size": 10, "iat_sha256": "",
                "opcode": dev_op, "path": "bin/a.dll", "section_hashes": {},
                "security_flags": 0, "sha256": good_hash,
            }
            with self.assertRaises(mod.ManifestError):
                mod.validate_entry_contract(bad)
        with self.assertRaises(mod.ManifestError):
            mod.projected_packet_bytes("dll", "a" * 256 + ".dll", good_hash)
        with self.assertRaises(mod.ManifestError):
            mod.projected_packet_bytes("resource", "r" * 512, good_hash)

    def test_verify_manifest_spoofing_and_file_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client"
            _create_sample_client_dir(client_dir)
            j_path, b_path = base / "m.json", base / "m.bin"
            self.assertEqual(_run_cli([
                "generate", "--root", str(client_dir), "--out-json", str(j_path), "--out-bin", str(b_path),
            ])[0], 0)
            rc_j, out_j, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(j_path)])
            self.assertEqual(rc_j, 0)
            self.assertEqual(json.loads(out_j)["status"], "PASS")
            self.assertEqual(_run_cli(["verify", "--root", str(client_dir), "--manifest", str(b_path)])[0], 0)
            spoof_zero = json.loads(j_path.read_text(encoding="utf-8"))
            spoof_zero["entries"][0]["sha256"] = mod.ZERO_SHA256
            spoof_zero["manifest_sha256"] = mod.compute_manifest_seal(spoof_zero)
            (base / "z.json").write_bytes(mod.encode_json_manifest(spoof_zero))
            rc_z, _, err_z = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(base / "z.json")])
            self.assertNotEqual(rc_z, 0)
            self.assertIn("all-zero", err_z)
            spoof_seal = json.loads(j_path.read_text(encoding="utf-8"))
            spoof_seal["entries"][0]["file_size"] += 1
            (base / "s.json").write_bytes(mod.encode_json_manifest(spoof_seal))
            rc_s, _, err_s = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(base / "s.json")])
            self.assertNotEqual(rc_s, 0)
            self.assertIn("seal mismatch", err_s)

    def test_verify_pe_tamper_wild_dll_and_dxvk_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client"
            _create_sample_client_dir(client_dir)
            j_path = base / "m.json"
            self.assertEqual(_run_cli(["generate", "--root", str(client_dir), "--out-json", str(j_path)])[0], 0)
            dxvk = build_synthetic_pe(is_dll=True, imports=[("KERNEL32.dll", ["GetModuleHandleW"])])
            dxvk_sha = mod.sha256_bytes(dxvk)
            (client_dir / "Bin" / "d3d9.dll").write_bytes(dxvk)
            rc_w, out_w, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(j_path)])
            self.assertNotEqual(rc_w, 0)
            rep_w = json.loads(out_w)
            self.assertTrue(rep_w["critical_injection"])
            self.assertEqual(rep_w["findings"][0]["kind"], "wild_dll")
            rc_ok, out_ok, _ = _run_cli([
                "verify", "--root", str(client_dir), "--manifest", str(j_path),
                "--allow-dxvk-sha256", dxvk_sha,
            ])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(json.loads(out_ok)["allowed_dxvk"], ["bin/d3d9.dll"])
            (client_dir / "Bin" / "d3d9.dll").unlink()
            patched = build_synthetic_pe(
                text_body=b"\xEB\xFE\xC3\x90",
                imports=[("KERNEL32.dll", ["HookTickCnt", "VirtualAllocEx"])],
                extra_sections=[(b".hook", b"\xCC" * 16, 0x60000020)],
            )
            (client_dir / "Bin" / "KritikaClient.exe").write_bytes(patched)
            rc_p, out_p, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(j_path)])
            self.assertNotEqual(rc_p, 0)
            rep_p = json.loads(out_p)
            kinds = {item["kind"] for item in rep_p["findings"]}
            expected = {
                "hash_mismatch", "pe_code_section_tamper", "pe_iat_tamper",
                "suspicious_section_name", "suspicious_injection_api",
            }
            self.assertTrue(expected.issubset(kinds))
            self.assertTrue(rep_p["critical_injection"])

    def test_diff_cli_identical_and_divergent_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dir_a, dir_b = base / "v1", base / "v2"
            _create_sample_client_dir(dir_a)
            _create_sample_client_dir(dir_b)
            ma_j, ma_b, mb_j = base / "a.json", base / "a.bin", base / "b.json"
            self.assertEqual(_run_cli([
                "generate", "--root", str(dir_a), "--out-json", str(ma_j), "--out-bin", str(ma_b),
            ])[0], 0)
            rc_same, out_same, _ = _run_cli(["diff", "--base", str(ma_j), "--target", str(ma_b)])
            self.assertEqual(rc_same, 0)
            self.assertFalse(json.loads(out_same)["has_diff"])
            (dir_b / "Data" / "skill_table.sdb").unlink()
            (dir_b / "Bin" / "inject.dll").write_bytes(build_synthetic_pe(is_dll=True))
            (dir_b / "Data" / "Stage" / "stage_01.pak").write_bytes(b"KRITIKA_PAK_V1_DATB")
            patched_core = build_synthetic_pe(
                is_dll=True, text_body=b"\xCC\x8B\xEC\x5D\xC3",
                imports=[("ntdll.dll", ["RtlCopyMemory"]), ("kernel32.dll", ["VirtualAllocEx"])],
            )
            (dir_b / "Bin" / "GameCore.dll").write_bytes(patched_core)
            self.assertEqual(_run_cli(["generate", "--root", str(dir_b), "--out-json", str(mb_j)])[0], 0)
            rc_d, out_d, _ = _run_cli(["diff", "--base", str(ma_j), "--target", str(mb_j)])
            self.assertEqual(rc_d, 1)
            kinds = {item["kind"] for item in json.loads(out_d)["changes"]}
            self.assertEqual(
                kinds, {"added", "removed", "hash_changed", "section_changed", "iat_changed", "flags_changed"},
            )

    def test_clean_pe32_pe32plus_and_dxvk_zero_false_positives(self) -> None:
        pe32 = build_synthetic_pe(
            is_pe32_plus=False,
            imports=[("KERNEL32.dll", ["GetTickCount", 42]), ("D3D9.DLL", ["Direct3DCreate9"])],
        )
        rep32 = mod.analyze_pe_bytes(pe32, "JFZR.exe")
        self.assertEqual(rep32["status"], "ok")
        self.assertEqual(rep32["architecture"], "PE32")
        self.assertEqual(rep32["imports"]["kernel32.dll"], ["GetTickCount", "ordinal#42"])
        self.assertEqual(rep32["ordinal_imports"]["kernel32.dll"], [42])
        self.assertEqual(rep32["imported_proxy_dlls"], ["d3d9.dll"])
        pe64 = build_synthetic_pe(
            is_pe32_plus=True, imports=[("KERNEL32.dll", ["LoadLibraryW", "GetProcAddress"])],
        )
        rep64 = mod.analyze_pe_bytes(pe64, "Launcher64.exe")
        self.assertEqual(rep64["status"], "ok")
        self.assertEqual(rep64["architecture"], "PE32+")
        dxvk = build_synthetic_pe(is_dll=True, imports=[("KERNEL32.dll", ["GetModuleHandleW"])])
        rep_dxvk = mod.analyze_pe_bytes(dxvk, "d3d9.dll", proxy_whitelist={"d3d9.dll": [mod.sha256_bytes(dxvk)]})
        self.assertEqual(rep_dxvk["status"], "ok")
        self.assertTrue(rep_dxvk["whitelisted_proxy"])

    def test_one_byte_text_rdata_hotpatch_and_iat_fn_hijack(self) -> None:
        clean = build_synthetic_pe(
            text_body=b"\x90" * 64, imports=[("KERNEL32.dll", ["GetTickCount", "ExitProcess"])],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "JFZR.exe"
            exe.write_bytes(clean)
            manifest = mod.build_manifest(root)
            for offset in (0x400, 0x600 + 0x1FF):
                patched = bytearray(clean)
                patched[offset] ^= 0x01
                exe.write_bytes(bytes(patched))
                rep = mod.verify_directory(root, manifest)
                self.assertEqual(rep["status"], "FAIL")
                self.assertIn("pe_section_hash_mismatch", {f["kind"] for f in rep["findings"]})
            hijacked = build_synthetic_pe(
                text_body=b"\x90" * 64, imports=[("KERNEL32.dll", ["HookTickCnt", "ExitProcess"])],
            )
            exe.write_bytes(hijacked)
            rep_iat = mod.verify_directory(root, manifest)
            self.assertIn("pe_iat_tamper", {f["kind"] for f in rep_iat["findings"]})

    def test_malformed_headers_and_corrupt_import_rva(self) -> None:
        self.assertEqual(mod.analyze_pe_bytes(b"MZ\x00\x00", "trunc.exe")["status"], "error")
        bad_mz = bytearray(build_synthetic_pe())
        bad_mz[0:2] = b"ZM"
        self.assertEqual(mod.analyze_pe_bytes(bytes(bad_mz), "bad_mz.exe")["status"], "error")
        bad_lf = bytearray(build_synthetic_pe())
        struct.pack_into("<I", bad_lf, 60, 0x00FFFFFF)
        self.assertEqual(mod.analyze_pe_bytes(bytes(bad_lf), "bad_lf.exe")["status"], "error")
        bad_magic = bytearray(build_synthetic_pe())
        struct.pack_into("<H", bad_magic, 0x80 + 24, 0x9999)
        self.assertEqual(mod.analyze_pe_bytes(bytes(bad_magic), "bad_magic.exe")["status"], "error")
        bad_imp = build_synthetic_pe(import_rva_override=0x00990000)
        self.assertIn("INVALID_IMPORT_DIRECTORY", _codes(mod.analyze_pe_bytes(bad_imp, "bad_imp.exe")))

    def test_15_class_tamper_injection_matrix_100_percent(self) -> None:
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
            (
                "api_ntct",
                build_synthetic_pe(is_pe32_plus=True, imports=[("ntdll.dll", ["NtCreateThreadEx"])]),
                "i.dll",
            ),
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
        detected = [lbl for lbl, blob, name in samples if mod.analyze_pe_bytes(blob, name)["status"] != "ok"]
        self.assertEqual(len(detected), 15)


if __name__ == "__main__":
    unittest.main()
