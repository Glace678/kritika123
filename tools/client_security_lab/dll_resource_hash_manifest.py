# 【模块职责】生成、校验与比对客户端确定性 JSON/紧凑二进制哈希清单，并直出服务端白名单。
# 【上游入口与下游输出】CLI 接收客户端目录与清单路径，输出 JSON/二进制清单、白名单文本及取证报告。
# 【线程模型与不变量】纯标准库无状态只读扫描，严格对齐 0xA14C/0x35DF 上限并拒绝全零哈希与尾字节。
# 【安全修改指南】严禁引入 DevEnvSystem 协议号或墙钟时间戳；修改后运行 test_l188 与 readability 检查。
"""Deterministic dual-format manifest and SecuritySystem (0xA14C/0x35DF) offline CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
from typing import Any

MANIFEST_VERSION = 1
BINARY_MAGIC = b"KSEC0188"
BINARY_HEADER_FMT = "<8sHHI"
BINARY_HEADER_SIZE = struct.calcsize(BINARY_HEADER_FMT)
BINARY_SEAL_SIZE = 32

OP_CHECK_RESOURCE_HASH = 0x35DF
OP_CHECK_DLL_HASH = 0xA14C
DEV_ENV_OPCODES = frozenset((0x0019, 0x764E, 0xA528))

MAX_BODY_BYTES = 8192
MAX_PATH_CODE_UNITS = 512
MAX_MODULE_CODE_UNITS = 256
MAX_HASH_CODE_UNITS = 128

FLAG_CRITICAL_INJECTION = 0x02
SPOOFED_HASH_WEIGHT = 85

DLL_EXTENSIONS = frozenset((".dll", ".exe"))
DXVK_DLL_NAMES = frozenset(("d3d9.dll", "d3d10core.dll", "d3d11.dll", "dxgi.dll"))
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
WHITELIST_PATH_RE = re.compile(r"^[a-z0-9_./-]+$")
ZERO_SHA256 = "0" * 64


class ManifestError(ValueError):
    """Raised when a manifest or entry violates protocol or integrity contracts."""


def normalize_path(raw_path: str) -> str:
    if not isinstance(raw_path, str) or "\x00" in raw_path:
        raise ManifestError("path must be a string without embedded NUL")
    cleaned = raw_path.strip().replace("\\", "/")
    cleaned = re.sub(r"/+", "/", cleaned)
    while cleaned.startswith("./") or cleaned.startswith("/"):
        cleaned = cleaned[2:] if cleaned.startswith("./") else cleaned[1:]
    normalized = cleaned.lower()
    if not normalized or ".." in normalized.split("/"):
        raise ManifestError(f"invalid normalized path: {raw_path!r}")
    if not WHITELIST_PATH_RE.fullmatch(normalized):
        raise ManifestError(f"path contains unsupported characters: {normalized!r}")
    return normalized


def validate_sha256_hex(raw_hash: str, field_name: str = "sha256") -> str:
    if not isinstance(raw_hash, str) or "\x00" in raw_hash:
        raise ManifestError(f"{field_name} must be a non-NUL string")
    if not SHA256_RE.fullmatch(raw_hash):
        raise ManifestError(f"{field_name} must be 64 lowercase hex chars: {raw_hash!r}")
    if raw_hash == ZERO_SHA256:
        raise ManifestError(f"{field_name} is all-zero spoofed hash (weight={SPOOFED_HASH_WEIGHT})")
    return raw_hash


def utf16le_code_units(text: str) -> int:
    if "\x00" in text:
        raise ManifestError("string contains embedded NUL")
    return len(text.encode("utf-16-le")) // 2 + 1


def projected_packet_bytes(category: str, path: str, sha256_hex: str) -> int:
    path_units = utf16le_code_units(path)
    hash_units = utf16le_code_units(sha256_hex)
    limit = MAX_MODULE_CODE_UNITS if category == "dll" else MAX_PATH_CODE_UNITS
    if path_units > limit:
        raise ManifestError(f"path UTF-16LE code units {path_units} > {limit}")
    if hash_units > MAX_HASH_CODE_UNITS:
        raise ManifestError(f"hash UTF-16LE code units {hash_units} > {MAX_HASH_CODE_UNITS}")
    wide_bytes = (2 + path_units * 2) + 2 * (2 + hash_units * 2)
    return wide_bytes + 8 + 4


def validate_entry_contract(entry: dict[str, Any]) -> None:
    category = entry.get("category")
    if category not in ("dll", "resource"):
        raise ManifestError(f"unsupported category: {category!r}")
    opcode = entry.get("opcode")
    expected_op = OP_CHECK_DLL_HASH if category == "dll" else OP_CHECK_RESOURCE_HASH
    if opcode in DEV_ENV_OPCODES or opcode != expected_op:
        raise ManifestError(f"invalid opcode {opcode!r} for category {category!r}")
    path = entry.get("path")
    if not isinstance(path, str) or normalize_path(path) != path:
        raise ManifestError(f"non-canonical path in manifest: {path!r}")
    sha256_hex = validate_sha256_hex(entry.get("sha256", ""), "sha256")
    file_size = entry.get("file_size")
    if not isinstance(file_size, int) or isinstance(file_size, bool) or file_size < 0:
        raise ManifestError(f"invalid file_size: {file_size!r}")
    flags = entry.get("security_flags")
    if not isinstance(flags, int) or isinstance(flags, bool) or flags < 0 or flags > 0xFFFFFFFF:
        raise ManifestError(f"invalid security_flags: {flags!r}")
    for opt_field in ("code_section_sha256", "iat_sha256"):
        val = entry.get(opt_field, "")
        if val != "":
            validate_sha256_hex(val, opt_field)
    wire_size = projected_packet_bytes(category, path, sha256_hex)
    if wire_size > MAX_BODY_BYTES:
        raise ManifestError(f"telemetry packet size {wire_size} exceeds {MAX_BODY_BYTES}")


def _parse_pe_sections(raw: bytes, sec_offset: int, count: int) -> list[tuple[str, int, int, int, int, int]]:
    sections: list[tuple[str, int, int, int, int, int]] = []
    for idx in range(count):
        off = sec_offset + idx * 40
        if off + 40 > len(raw):
            return []
        name_raw, vsize, vaddr, rsize, rptr = struct.unpack_from("<8sIIII", raw, off)
        chars = struct.unpack_from("<I", raw, off + 36)[0]
        sec_name = name_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        sections.append((sec_name, vsize, vaddr, rsize, rptr, chars))
    return sections


def _rva_to_offset(rva: int, sections: list[tuple[str, int, int, int, int, int]]) -> int | None:
    for _, vsize, vaddr, rsize, rptr, _ in sections:
        span = max(vsize, rsize)
        if vaddr <= rva < vaddr + span:
            return rptr + (rva - vaddr)
    return None


def _extract_pe_imports(raw: bytes, import_rva: int, sections: list[tuple[str, int, int, int, int, int]]) -> str:
    if import_rva == 0:
        return ""
    offset = _rva_to_offset(import_rva, sections)
    if offset is None:
        return ""
    imported_dlls: list[str] = []
    while offset + 20 <= len(raw):
        oft, tds, fwd, name_rva, ft = struct.unpack_from("<IIIII", raw, offset)
        if oft == 0 and tds == 0 and fwd == 0 and name_rva == 0 and ft == 0:
            break
        name_off = _rva_to_offset(name_rva, sections)
        if name_off is not None and name_off < len(raw):
            end = raw.find(b"\x00", name_off, min(len(raw), name_off + 256))
            if end > name_off:
                imported_dlls.append(raw[name_off:end].decode("ascii", errors="replace").lower())
        offset += 20
    if not imported_dlls:
        return ""
    canonical = "\n".join(sorted(set(imported_dlls))).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def inspect_pe_digests(raw: bytes) -> tuple[str, str]:
    if len(raw) < 0x40 or raw[:2] != b"MZ":
        return "", ""
    pe_off = struct.unpack_from("<I", raw, 0x3C)[0]
    if pe_off + 24 > len(raw) or raw[pe_off : pe_off + 4] != b"PE\x00\x00":
        return "", ""
    num_sec = struct.unpack_from("<H", raw, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", raw, pe_off + 20)[0]
    opt_off = pe_off + 24
    if opt_off + opt_size > len(raw) or opt_size < 2:
        return "", ""
    magic = struct.unpack_from("<H", raw, opt_off)[0]
    dd_rel = {0x10B: 96, 0x20B: 112}.get(magic, -1)
    if dd_rel < 0:
        return "", ""
    sections = _parse_pe_sections(raw, opt_off + opt_size, num_sec)
    code_hasher = hashlib.sha256()
    has_code = False
    for sec_name, _, _, rsize, rptr, chars in sections:
        is_code = (chars & 0x20000020) != 0 or sec_name == ".text"
        if is_code and rsize > 0 and rptr + rsize <= len(raw):
            code_hasher.update(sec_name.encode("utf-8") + b"\x00")
            code_hasher.update(raw[rptr : rptr + rsize])
            has_code = True
    code_sha = code_hasher.hexdigest() if has_code else ""
    import_rva = 0
    if opt_size >= dd_rel + 16:
        import_rva = struct.unpack_from("<I", raw, opt_off + dd_rel + 8)[0]
    iat_sha = _extract_pe_imports(raw, import_rva, sections)
    return code_sha, iat_sha


def _scan_single_file(root: Path, file_path: Path) -> dict[str, Any]:
    rel = file_path.relative_to(root).as_posix()
    norm_path = normalize_path(rel)
    raw = file_path.read_bytes()
    sha256_hex = hashlib.sha256(raw).hexdigest()
    suffix = file_path.suffix.lower()
    is_dll = suffix in DLL_EXTENSIONS
    category = "dll" if is_dll else "resource"
    opcode = OP_CHECK_DLL_HASH if is_dll else OP_CHECK_RESOURCE_HASH
    code_sha, iat_sha = inspect_pe_digests(raw) if is_dll else ("", "")
    entry = {
        "category": category, "code_section_sha256": code_sha, "file_size": len(raw),
        "iat_sha256": iat_sha, "opcode": opcode, "path": norm_path,
        "security_flags": 0, "sha256": sha256_hex,
    }
    validate_entry_contract(entry)
    return entry


def scan_directory(root: Path) -> list[dict[str, Any]]:
    if not root.is_dir():
        raise ManifestError(f"scan root is not a directory: {root}")
    entries: list[dict[str, Any]] = []
    for item in sorted(root.rglob("*")):
        if item.is_file():
            entries.append(_scan_single_file(root, item))
    entries.sort(key=lambda item: (item["path"], item["category"]))
    return entries


def compute_manifest_seal(manifest_body: dict[str, Any]) -> str:
    payload = {k: v for k, v in manifest_body.items() if k != "manifest_sha256"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _wrap_manifest(entries: list[dict[str, Any]], whitelist_version: str = "1") -> dict[str, Any]:
    contract = {
        "dll_opcode": f"0x{OP_CHECK_DLL_HASH:04X}", "max_body_bytes": MAX_BODY_BYTES,
        "resource_opcode": f"0x{OP_CHECK_RESOURCE_HASH:04X}",
    }
    manifest: dict[str, Any] = {
        "entries": entries, "manifest_version": MANIFEST_VERSION,
        "protocol_contract": contract, "whitelist_version": str(whitelist_version),
    }
    manifest["manifest_sha256"] = compute_manifest_seal(manifest)
    return manifest


def build_manifest(root: Path, whitelist_version: str = "1") -> dict[str, Any]:
    return _wrap_manifest(scan_directory(root), whitelist_version=whitelist_version)


def encode_json_manifest(manifest: dict[str, Any]) -> bytes:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (canonical + "\n").encode("utf-8")


def _validate_manifest_entries(entries: Any) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise ManifestError("manifest entries must be a list")
    seen_paths: set[str] = set()
    prev_key: tuple[str, str] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError("manifest entry must be an object")
        validate_entry_contract(entry)
        key = (entry["path"], entry["category"])
        if entry["path"] in seen_paths:
            raise ManifestError(f"duplicate manifest path: {entry['path']}")
        if prev_key is not None and key < prev_key:
            raise ManifestError("manifest entries are not deterministically sorted")
        seen_paths.add(entry["path"])
        prev_key = key
    return entries


def decode_json_manifest(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"malformed JSON manifest: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("JSON manifest root must be an object")
    if data.get("manifest_version") != MANIFEST_VERSION:
        raise ManifestError(f"unsupported manifest_version: {data.get('manifest_version')!r}")
    declared_seal = validate_sha256_hex(data.get("manifest_sha256", ""), "manifest_sha256")
    computed_seal = compute_manifest_seal(data)
    if declared_seal != computed_seal:
        raise ManifestError("JSON manifest_sha256 seal mismatch")
    _validate_manifest_entries(data.get("entries"))
    return data


def _encode_optional_sha(buf: bytearray, hex_digest: str) -> None:
    if not hex_digest:
        buf.append(0)
        return
    buf.append(1)
    buf.extend(bytes.fromhex(validate_sha256_hex(hex_digest)))


def encode_binary_manifest(manifest: dict[str, Any]) -> bytes:
    entries = _validate_manifest_entries(manifest.get("entries"))
    buf = bytearray()
    buf.extend(struct.pack(BINARY_HEADER_FMT, BINARY_MAGIC, MANIFEST_VERSION, 0, len(entries)))
    for entry in entries:
        cat_code = 1 if entry["category"] == "dll" else 2
        path_bytes = entry["path"].encode("utf-8")
        header = struct.pack(
            "<BHIQH", cat_code, entry["opcode"], entry["security_flags"], entry["file_size"], len(path_bytes)
        )
        buf.extend(header)
        buf.extend(path_bytes)
        buf.extend(bytes.fromhex(entry["sha256"]))
        _encode_optional_sha(buf, entry.get("code_section_sha256", ""))
        _encode_optional_sha(buf, entry.get("iat_sha256", ""))
    seal = hashlib.sha256(buf).digest()
    buf.extend(seal)
    return bytes(buf)


def _read_optional_sha(payload: bytes, offset: int) -> tuple[str, int]:
    if offset >= len(payload):
        raise ManifestError("truncated binary entry digest flag")
    present = payload[offset]
    offset += 1
    if present == 0:
        return "", offset
    if present != 1 or offset + 32 > len(payload):
        raise ManifestError("invalid or truncated binary entry digest")
    return payload[offset : offset + 32].hex(), offset + 32


def _decode_binary_entry(payload: bytes, offset: int) -> tuple[dict[str, Any], int]:
    fixed_fmt = "<BHIQH"
    fixed_size = struct.calcsize(fixed_fmt)
    if offset + fixed_size > len(payload):
        raise ManifestError("truncated binary entry header")
    cat_code, opcode, sec_flags, file_size, path_len = struct.unpack_from(fixed_fmt, payload, offset)
    offset += fixed_size
    if offset + path_len + 32 > len(payload):
        raise ManifestError("truncated binary entry path or sha256")
    category = {1: "dll", 2: "resource"}.get(cat_code, "")
    path_str = payload[offset : offset + path_len].decode("utf-8")
    offset += path_len
    sha_hex = payload[offset : offset + 32].hex()
    offset += 32
    code_sha, offset = _read_optional_sha(payload, offset)
    iat_sha, offset = _read_optional_sha(payload, offset)
    entry = {
        "category": category, "code_section_sha256": code_sha, "file_size": file_size,
        "iat_sha256": iat_sha, "opcode": opcode, "path": path_str,
        "security_flags": sec_flags, "sha256": sha_hex,
    }
    validate_entry_contract(entry)
    return entry, offset


def decode_binary_manifest(raw: bytes) -> dict[str, Any]:
    if len(raw) < BINARY_HEADER_SIZE + BINARY_SEAL_SIZE:
        raise ManifestError("binary manifest truncated below minimum header+seal size")
    payload, seal = raw[:-BINARY_SEAL_SIZE], raw[-BINARY_SEAL_SIZE:]
    if hashlib.sha256(payload).digest() != seal:
        raise ManifestError("binary manifest trailing SHA-256 seal mismatch")
    magic, version, _, count = struct.unpack_from(BINARY_HEADER_FMT, payload, 0)
    if magic != BINARY_MAGIC or version != MANIFEST_VERSION:
        raise ManifestError(f"invalid binary header magic={magic!r} version={version}")
    offset = BINARY_HEADER_SIZE
    entries: list[dict[str, Any]] = []
    for _ in range(count):
        entry, offset = _decode_binary_entry(payload, offset)
        entries.append(entry)
    if offset != len(payload):
        raise ManifestError(f"unconsumed trailing bytes in binary manifest: {len(payload) - offset}")
    _validate_manifest_entries(entries)
    return _wrap_manifest(entries)


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    raw = manifest_path.read_bytes()
    if raw.startswith(BINARY_MAGIC) or manifest_path.suffix.lower() == ".bin":
        return decode_binary_manifest(raw)
    return decode_json_manifest(raw)


def export_whitelist_text(manifest: dict[str, Any]) -> str:
    entries = _validate_manifest_entries(manifest.get("entries"))
    lines = [f"{entry['category']}|{entry['path']}|{entry['sha256']}" for entry in entries]
    return "\n".join(lines) + ("\n" if lines else "")


def _compare_existing_entry(expected: dict[str, Any], actual: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    path, is_dll = expected["path"], expected["category"] == "dll"
    flag = FLAG_CRITICAL_INJECTION if is_dll else 0
    if actual["file_size"] != expected["file_size"]:
        findings.append({"kind": "file_size_mismatch", "path": path, "flags": flag})
    if actual["sha256"] != expected["sha256"]:
        findings.append({"kind": "hash_mismatch", "path": path, "flags": flag})
    if expected["code_section_sha256"] != actual["code_section_sha256"]:
        findings.append({"kind": "pe_code_section_tamper", "path": path, "flags": FLAG_CRITICAL_INJECTION})
    if expected["iat_sha256"] != actual["iat_sha256"]:
        findings.append({"kind": "pe_iat_tamper", "path": path, "flags": FLAG_CRITICAL_INJECTION})
    return findings


def verify_directory(
    root: Path, manifest: dict[str, Any], allow_dxvk_hashes: set[str] | None = None
) -> dict[str, Any]:
    allowed_dxvk = {validate_sha256_hex(h, "allow_dxvk_sha256") for h in (allow_dxvk_hashes or set())}
    expected_map = {item["path"]: item for item in _validate_manifest_entries(manifest["entries"])}
    actual_map = {item["path"]: item for item in scan_directory(root)}
    findings: list[dict[str, Any]] = []
    allowed_extra: list[str] = []
    for path, expected in sorted(expected_map.items()):
        actual = actual_map.get(path)
        if actual is None:
            flag = FLAG_CRITICAL_INJECTION if expected["category"] == "dll" else 0
            findings.append({"kind": "missing_file", "path": path, "flags": flag})
            continue
        findings.extend(_compare_existing_entry(expected, actual))
    for path, actual in sorted(actual_map.items()):
        if path in expected_map:
            continue
        basename = Path(path).name.lower()
        if actual["category"] == "dll" and basename in DXVK_DLL_NAMES and actual["sha256"] in allowed_dxvk:
            allowed_extra.append(path)
            continue
        kind = "wild_dll" if actual["category"] == "dll" else "unexpected_resource"
        flag = FLAG_CRITICAL_INJECTION if actual["category"] == "dll" else 0
        findings.append({"kind": kind, "path": path, "flags": flag})
    critical = any((item["flags"] & FLAG_CRITICAL_INJECTION) != 0 for item in findings)
    return {
        "allowed_dxvk": allowed_extra, "critical_injection": critical, "findings": findings,
        "status": "PASS" if not findings else "FAIL", "verified_count": len(expected_map),
    }


def diff_manifests(base: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    base_map = {item["path"]: item for item in _validate_manifest_entries(base["entries"])}
    target_map = {item["path"]: item for item in _validate_manifest_entries(target["entries"])}
    all_paths = sorted(set(base_map) | set(target_map))
    changes: list[dict[str, Any]] = []
    for path in all_paths:
        old = base_map.get(path)
        new = target_map.get(path)
        if old is None and new is not None:
            flag = FLAG_CRITICAL_INJECTION if new["category"] == "dll" else 0
            changes.append({"kind": "added", "path": path, "category": new["category"], "flags": flag})
            continue
        if new is None and old is not None:
            changes.append({"kind": "removed", "path": path, "category": old["category"], "flags": 0})
            continue
        if old is not None and new is not None:
            _collect_entry_diff(path, old, new, changes)
    return {"changes": changes, "has_diff": bool(changes), "total_changes": len(changes)}


def _collect_entry_diff(
    path: str, old: dict[str, Any], new: dict[str, Any], changes: list[dict[str, Any]]
) -> None:
    if old["sha256"] != new["sha256"] or old["file_size"] != new["file_size"]:
        changes.append({"kind": "hash_changed", "path": path, "flags": new["security_flags"]})
    if old["code_section_sha256"] != new["code_section_sha256"]:
        changes.append({"kind": "section_changed", "path": path, "flags": FLAG_CRITICAL_INJECTION})
    if old["iat_sha256"] != new["iat_sha256"]:
        changes.append({"kind": "iat_changed", "path": path, "flags": FLAG_CRITICAL_INJECTION})
    if old["security_flags"] != new["security_flags"]:
        changes.append({
            "kind": "flags_changed", "path": path, "old_flags": old["security_flags"],
            "new_flags": new["security_flags"],
            "critical_injection": (new["security_flags"] & FLAG_CRITICAL_INJECTION) != 0,
        })


def _run_generate(args: argparse.Namespace) -> int:
    manifest = build_manifest(Path(args.root), whitelist_version=args.whitelist_version)
    json_bytes = encode_json_manifest(manifest)
    _write_bytes(Path(args.out_json), json_bytes)
    outputs: dict[str, str] = {"json_sha256": hashlib.sha256(json_bytes).hexdigest()}
    if args.out_bin:
        bin_bytes = encode_binary_manifest(manifest)
        _write_bytes(Path(args.out_bin), bin_bytes)
        outputs["bin_sha256"] = hashlib.sha256(bin_bytes).hexdigest()
    if args.out_whitelist:
        wl_bytes = export_whitelist_text(manifest).encode("utf-8")
        _write_bytes(Path(args.out_whitelist), wl_bytes)
        outputs["whitelist_sha256"] = hashlib.sha256(wl_bytes).hexdigest()
    print(json.dumps({"entries": len(manifest["entries"]), "outputs": outputs}, sort_keys=True))
    return 0


def _write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _run_verify(args: argparse.Namespace) -> int:
    manifest = load_manifest(Path(args.manifest))
    allow_set = {p.strip().lower() for item in args.allow_dxvk_sha256 for p in item.split(",") if p.strip()}
    report = verify_directory(Path(args.root), manifest, allow_dxvk_hashes=allow_set)
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


def _run_diff(args: argparse.Namespace) -> int:
    report = diff_manifests(load_manifest(Path(args.base)), load_manifest(Path(args.target)))
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    return 1 if report["has_diff"] else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SecuritySystem (0xA14C/0x35DF) manifest CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    specs = {
        "generate": [("--root", True), ("--out-json", True), ("--out-bin", False), ("--out-whitelist", False)],
        "verify": [("--root", True), ("--manifest", True)],
        "diff": [("--base", True), ("--target", True)],
    }
    parsers = {}
    for cmd, opts in specs.items():
        cmd_p = sub.add_parser(cmd)
        for flag, req in opts:
            cmd_p.add_argument(flag, required=req)
        parsers[cmd] = cmd_p
    parsers["generate"].add_argument("--whitelist-version", default="1")
    parsers["verify"].add_argument("--allow-dxvk-sha256", action="append", default=[])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {"generate": _run_generate, "verify": _run_verify, "diff": _run_diff}
    try:
        return handlers[args.command](args)
    except (ManifestError, OSError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
