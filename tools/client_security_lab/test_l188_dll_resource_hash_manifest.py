# 【模块职责】验证双格式确定性清单、紧凑二进制防篡改、服务端白名单契约与 CLI 退出码。
# 【上游入口与下游输出】被 python3 -m unittest 直接执行，隔离构造合成 PE/资源目录验证核心模块。
# 【线程模型与不变量】每个测试使用独立临时目录，零第三方依赖且不触碰仓内任何存量资产。
# 【安全修改指南】新增协议约束或取证码时必须同步补齐正反用例，不得弱化既有断言。
"""Unit tests for deterministic manifest generation, verification, diff, and whitelist export."""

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


def _build_minimal_pe32(code_bytes: bytes, import_dlls: list[str]) -> bytes:
    pe_off = 0x80
    opt_size = 224
    sec_table_off = pe_off + 24 + opt_size
    text_rptr, text_rva = 0x400, 0x1000
    idata_rptr, idata_rva = 0x600, 0x2000

    names_blob = bytearray()
    name_rvas: list[int] = []
    desc_table_size = (len(import_dlls) + 1) * 20
    for dll in import_dlls:
        name_rvas.append(idata_rva + desc_table_size + len(names_blob))
        names_blob.extend(dll.encode("ascii") + b"\x00")
    idata_bytes = bytearray()
    for rva in name_rvas:
        idata_bytes.extend(struct.pack("<IIIII", 0, 0, 0, rva, 0))
    idata_bytes.extend(b"\x00" * 20)
    idata_bytes.extend(names_blob)

    img = bytearray(0x800)
    img[0:2] = b"MZ"
    struct.pack_into("<I", img, 0x3C, pe_off)
    img[pe_off : pe_off + 4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", img, pe_off + 4, 0x14C, 2, 0, 0, 0, opt_size, 0x2102)
    opt_off = pe_off + 24
    struct.pack_into("<H", img, opt_off, 0x10B)
    struct.pack_into("<II", img, opt_off + 96 + 8, idata_rva, len(idata_bytes))

    struct.pack_into(
        "<8sIIII", img, sec_table_off, b".text\x00\x00\x00",
        len(code_bytes), text_rva, len(code_bytes), text_rptr,
    )
    struct.pack_into("<I", img, sec_table_off + 36, 0x60000020)
    struct.pack_into(
        "<8sIIII", img, sec_table_off + 40, b".idata\x00\x00",
        len(idata_bytes), idata_rva, len(idata_bytes), idata_rptr,
    )
    struct.pack_into("<I", img, sec_table_off + 76, 0xC0000040)

    img[text_rptr : text_rptr + len(code_bytes)] = code_bytes
    img[idata_rptr : idata_rptr + len(idata_bytes)] = idata_bytes
    return bytes(img)


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = mod.main(argv)
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _create_sample_client_dir(root: Path) -> None:
    (root / "Bin").mkdir(parents=True, exist_ok=True)
    (root / "Data" / "Stage").mkdir(parents=True, exist_ok=True)
    pe_bytes = _build_minimal_pe32(b"\x90\x90\xC3\x90", ["kernel32.dll", "user32.dll"])
    (root / "Bin" / "KritikaClient.exe").write_bytes(pe_bytes)
    (root / "Bin" / "GameCore.dll").write_bytes(_build_minimal_pe32(b"\x55\x8B\xEC\x5D\xC3", ["ntdll.dll"]))
    (root / "Data" / "Stage" / "stage_01.pak").write_bytes(b"KRITIKA_PAK_V1_DATA")
    (root / "Data" / "skill_table.sdb").write_bytes(b"SKILL_SDB_BINARY_PAYLOAD")


class DllResourceHashManifestTests(unittest.TestCase):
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
                b1 = (out1 / fname).read_bytes()
                b2 = (out2 / fname).read_bytes()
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

            with self.assertRaises(mod.ManifestError):
                mod.decode_binary_manifest(raw_bin + b"\x00")
            with self.assertRaises(mod.ManifestError):
                mod.decode_binary_manifest(raw_bin[:-1])
            corrupted_seal = raw_bin[:-1] + bytes([raw_bin[-1] ^ 0xFF])
            with self.assertRaises(mod.ManifestError):
                mod.decode_binary_manifest(corrupted_seal)
            payload_only = raw_bin[:-32] + b"\xAA"
            re_sealed_garbage = payload_only + hashlib.sha256(payload_only).digest()
            with self.assertRaises(mod.ManifestError):
                mod.decode_binary_manifest(re_sealed_garbage)

    def test_protocol_contract_and_anti_spoofing_guards(self) -> None:
        self.assertEqual(mod.normalize_path(".\\Bin//GameCore.DLL"), "bin/gamecore.dll")
        self.assertEqual(mod.normalize_path("/./Data/Stage/stage_01.pak"), "data/stage/stage_01.pak")
        with self.assertRaises(mod.ManifestError):
            mod.validate_sha256_hex("0" * 64)
        with self.assertRaises(mod.ManifestError):
            mod.validate_sha256_hex("")

        good_hash = "a" * 64
        for dev_op in mod.DEV_ENV_OPCODES:
            bad_entry = {
                "category": "dll", "code_section_sha256": "", "file_size": 10, "iat_sha256": "",
                "opcode": dev_op, "path": "bin/a.dll", "security_flags": 0, "sha256": good_hash,
            }
            with self.assertRaises(mod.ManifestError):
                mod.validate_entry_contract(bad_entry)

        too_long_dll = "a" * 256 + ".dll"
        with self.assertRaises(mod.ManifestError):
            mod.projected_packet_bytes("dll", too_long_dll, good_hash)
        too_long_res = "r" * 512
        with self.assertRaises(mod.ManifestError):
            mod.projected_packet_bytes("resource", too_long_res, good_hash)
        with self.assertRaises(mod.ManifestError):
            mod.utf16le_code_units("bad\x00path")

    def test_verify_detects_manifest_spoofing_and_file_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client"
            _create_sample_client_dir(client_dir)
            json_path = base / "manifest.json"
            bin_path = base / "manifest.bin"
            rc, _, _ = _run_cli([
                "generate", "--root", str(client_dir),
                "--out-json", str(json_path), "--out-bin", str(bin_path),
            ])
            self.assertEqual(rc, 0)

            rc_ok, out_ok, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(json_path)])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(json.loads(out_ok)["status"], "PASS")
            rc_bin_ok, _, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(bin_path)])
            self.assertEqual(rc_bin_ok, 0)

            spoofed_zero = json.loads(json_path.read_text(encoding="utf-8"))
            spoofed_zero["entries"][0]["sha256"] = mod.ZERO_SHA256
            spoofed_zero["manifest_sha256"] = mod.compute_manifest_seal(spoofed_zero)
            spoof_zero_path = base / "spoof_zero.json"
            spoof_zero_path.write_bytes(mod.encode_json_manifest(spoofed_zero))
            rc_zero, _, err_zero = _run_cli(
                ["verify", "--root", str(client_dir), "--manifest", str(spoof_zero_path)]
            )
            self.assertNotEqual(rc_zero, 0)
            self.assertIn("all-zero", err_zero)

            spoofed_size = json.loads(json_path.read_text(encoding="utf-8"))
            spoofed_size["entries"][0]["file_size"] += 1
            spoof_size_path = base / "spoof_size.json"
            spoof_size_path.write_bytes(mod.encode_json_manifest(spoofed_size))
            rc_size, _, err_size = _run_cli(
                ["verify", "--root", str(client_dir), "--manifest", str(spoof_size_path)]
            )
            self.assertNotEqual(rc_size, 0)
            self.assertIn("seal mismatch", err_size)

            spoofed_size["manifest_sha256"] = mod.compute_manifest_seal(spoofed_size)
            spoof_size_path.write_bytes(mod.encode_json_manifest(spoofed_size))
            rc_size2, out_size2, _ = _run_cli(
                ["verify", "--root", str(client_dir), "--manifest", str(spoof_size_path)]
            )
            self.assertNotEqual(rc_size2, 0)
            self.assertEqual(json.loads(out_size2)["findings"][0]["kind"], "file_size_mismatch")

    def test_verify_pe_tamper_wild_dll_and_dxvk_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            client_dir = base / "client"
            _create_sample_client_dir(client_dir)
            json_path = base / "manifest.json"
            self.assertEqual(_run_cli(["generate", "--root", str(client_dir), "--out-json", str(json_path)])[0], 0)

            dxvk_bytes = _build_minimal_pe32(b"\xCC\xC3", ["vulkan-1.dll"])
            dxvk_sha = hashlib.sha256(dxvk_bytes).hexdigest()
            (client_dir / "Bin" / "d3d9.dll").write_bytes(dxvk_bytes)
            rc_wild, out_wild, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(json_path)])
            self.assertNotEqual(rc_wild, 0)
            wild_rep = json.loads(out_wild)
            self.assertTrue(wild_rep["critical_injection"])
            self.assertEqual(wild_rep["findings"][0]["kind"], "wild_dll")

            rc_allow, out_allow, _ = _run_cli([
                "verify", "--root", str(client_dir), "--manifest", str(json_path),
                "--allow-dxvk-sha256", dxvk_sha,
            ])
            self.assertEqual(rc_allow, 0)
            self.assertEqual(json.loads(out_allow)["allowed_dxvk"], ["bin/d3d9.dll"])

            (client_dir / "Bin" / "d3d9.dll").unlink()
            patched_pe = _build_minimal_pe32(b"\xEB\xFE\xC3\x90", ["kernel32.dll", "evilhook.dll"])
            (client_dir / "Bin" / "KritikaClient.exe").write_bytes(patched_pe)
            rc_pe, out_pe, _ = _run_cli(["verify", "--root", str(client_dir), "--manifest", str(json_path)])
            self.assertNotEqual(rc_pe, 0)
            pe_rep = json.loads(out_pe)
            kinds = {item["kind"] for item in pe_rep["findings"]}
            self.assertTrue({"hash_mismatch", "pe_code_section_tamper", "pe_iat_tamper"}.issubset(kinds))
            self.assertTrue(pe_rep["critical_injection"])

    def test_diff_cli_identical_and_divergent_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dir_a, dir_b = base / "v1", base / "v2"
            _create_sample_client_dir(dir_a)
            _create_sample_client_dir(dir_b)
            m_a_json, m_a_bin = base / "a.json", base / "a.bin"
            m_b_json = base / "b.json"
            gen_args = [
                "generate", "--root", str(dir_a),
                "--out-json", str(m_a_json), "--out-bin", str(m_a_bin),
            ]
            self.assertEqual(_run_cli(gen_args)[0], 0)
            rc_same, out_same, _ = _run_cli(["diff", "--base", str(m_a_json), "--target", str(m_a_bin)])
            self.assertEqual(rc_same, 0)
            self.assertFalse(json.loads(out_same)["has_diff"])

            (dir_b / "Data" / "skill_table.sdb").unlink()
            (dir_b / "Bin" / "inject_hook.dll").write_bytes(_build_minimal_pe32(b"\x90\xC3", ["ws2_32.dll"]))
            (dir_b / "Data" / "Stage" / "stage_01.pak").write_bytes(b"KRITIKA_PAK_V1_DATB")
            patched_core = _build_minimal_pe32(b"\xCC\x8B\xEC\x5D\xC3", ["ntdll.dll", "hook.dll"])
            (dir_b / "Bin" / "GameCore.dll").write_bytes(patched_core)
            self.assertEqual(_run_cli(["generate", "--root", str(dir_b), "--out-json", str(m_b_json)])[0], 0)

            raw_b = json.loads(m_b_json.read_text(encoding="utf-8"))
            raw_b["entries"][0]["security_flags"] = mod.FLAG_CRITICAL_INJECTION
            raw_b["manifest_sha256"] = mod.compute_manifest_seal(raw_b)
            m_b_json.write_bytes(mod.encode_json_manifest(raw_b))

            rc_diff, out_diff, _ = _run_cli(["diff", "--base", str(m_a_json), "--target", str(m_b_json)])
            self.assertEqual(rc_diff, 1)
            diff_rep = json.loads(out_diff)
            kinds = {item["kind"] for item in diff_rep["changes"]}
            expected_kinds = {
                "added", "removed", "hash_changed", "section_changed", "iat_changed", "flags_changed",
            }
            self.assertEqual(kinds, expected_kinds)


if __name__ == "__main__":
    unittest.main()
