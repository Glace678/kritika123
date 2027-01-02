# 【模块职责】统一客户端 PE32/PE32+ 与 IAT 反注入取证、双格式确定性哈希清单及服务端白名单导出。
# 【上游入口与下游输出】CLI 提供 generate/verify/diff 子命令，输出 JSON、KSEC0188 二进制与白名单文本。
# 【线程模型与不变量】纯标准库无状态只读扫描，严守 0xA14C/0x35DF 契约、路径规范化与 32 字节封签校验。
# 【安全修改指南】严禁引入 DevEnvSystem 协议号或墙钟时间戳；修改后运行 test_l188 与 readability 检查。

from __future__ import annotations

import argparse, hashlib, json, re, struct, sys
from pathlib import Path
from typing import Any, Mapping

BINARY_MAGIC, BINARY_HEADER_FMT, BINARY_HEADER_SIZE, BINARY_SEAL_SIZE = b"KSEC0188", "<8sHHI", 16, 32
MANIFEST_VERSION, OP_CHECK_RESOURCE_HASH, OP_CHECK_DLL_HASH = 1, 0x35DF, 0xA14C
DEV_ENV_OPCODES = frozenset((0x0019, 0x764E, 0xA528))
MAX_BODY_BYTES, MAX_PATH_CODE_UNITS, MAX_MODULE_CODE_UNITS, MAX_HASH_CODE_UNITS = 8192, 512, 256, 128
FLAG_CRITICAL_INJECTION, SPOOFED_HASH_WEIGHT, ZERO_SHA256 = 0x02, 85, "0" * 64
PE_ARCH_MAP = {0x010B: ("PE32", 96, 92, 96, False), 0x020B: ("PE32+", 112, 108, 112, True)}
DLL_EXTENSIONS, HASHED_SECTIONS = frozenset((".dll", ".exe", ".sys", ".ocx")), frozenset((".text", ".rdata"))
DXVK_DLL_NAMES = frozenset(("d3d9.dll", "d3d10core.dll", "d3d11.dll", "dxgi.dll"))
PROXY_HIJACK_DLLS = DXVK_DLL_NAMES | frozenset(("version.dll", "winmm.dll", "dbghelp.dll", "wsock32.dll"))
SUSPICIOUS_SECTIONS = frozenset(
    ".hook .inject .detour .cheat .hack .shell .stub .patch .payload .upx upx0 upx1".split()
)
DIRECT_INJECTION_APIS = frozenset((
    "VirtualAllocEx", "WriteProcessMemory", "CreateRemoteThread", "NtCreateThreadEx",
    "QueueUserAPC", "SetWindowsHookExA", "SetWindowsHookExW",
))
LOAD_LIBRARY_APIS = frozenset(("LoadLibraryA", "LoadLibraryW"))
REMOTE_HELPER_APIS = DIRECT_INJECTION_APIS | frozenset(("OpenProcess", "VirtualProtectEx"))
SHA256_RE, WHITELIST_PATH_RE = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^[a-z0-9_./-]+$")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class ManifestError(ValueError):
    """Raised when a manifest, path, or entry violates protocol or integrity contracts."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_path(raw_path: str) -> str:
    if not isinstance(raw_path, str) or CONTROL_RE.search(raw_path):
        raise ManifestError(f"path contains NUL or ISO control characters: {raw_path!r}")
    stack: list[str] = []
    for seg in raw_path.strip().replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if not stack:
                raise ManifestError(f"path traversal escape rejected: {raw_path!r}")
            stack.pop()
            continue
        stack.append(seg.lower())
    norm = "/".join(stack)
    if not norm or not WHITELIST_PATH_RE.fullmatch(norm):
        raise ManifestError(f"invalid normalized path: {raw_path!r}")
    return norm


def validate_sha256_hex(raw_hash: str, field_name: str = "sha256") -> str:
    if not isinstance(raw_hash, str) or CONTROL_RE.search(raw_hash) or not SHA256_RE.fullmatch(raw_hash):
        raise ManifestError(f"{field_name} must be 64 lowercase hex chars: {raw_hash!r}")
    if raw_hash == ZERO_SHA256:
        raise ManifestError(f"{field_name} is all-zero spoofed hash (weight={SPOOFED_HASH_WEIGHT})")
    return raw_hash


def utf16le_code_units(text: str) -> int:
    if CONTROL_RE.search(text):
        raise ManifestError("string contains NUL or control characters")
    return len(text.encode("utf-16-le")) // 2 + 1


def projected_packet_bytes(category: str, path: str, sha256_hex: str) -> int:
    path_units, hash_units = utf16le_code_units(path), utf16le_code_units(sha256_hex)
    limit = MAX_MODULE_CODE_UNITS if category == "dll" else MAX_PATH_CODE_UNITS
    if path_units > limit or hash_units > MAX_HASH_CODE_UNITS:
        raise ManifestError(f"UTF-16LE code units exceeded: path={path_units}/{limit}, hash={hash_units}")
    return (2 + path_units * 2) + 2 * (2 + hash_units * 2) + 12


def validate_entry_contract(entry: dict[str, Any]) -> None:
    cat, opcode = entry.get("category"), entry.get("opcode")
    expected_op = {"dll": OP_CHECK_DLL_HASH, "resource": OP_CHECK_RESOURCE_HASH}.get(cat)
    if expected_op is None or opcode in DEV_ENV_OPCODES or opcode != expected_op:
        raise ManifestError(f"invalid category/opcode: {cat!r}/{opcode!r}")
    path = entry.get("path")
    if not isinstance(path, str) or normalize_path(path) != path:
        raise ManifestError(f"non-canonical path in manifest: {path!r}")
    sha_hex = validate_sha256_hex(entry.get("sha256", ""), "sha256")
    size, flags = entry.get("file_size"), entry.get("security_flags")
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (size, flags)) or flags > 0xFFFFFFFF:
        raise ManifestError(f"invalid file_size={size!r} or security_flags={flags!r}")
    sec_hashes = entry.get("section_hashes", {})
    if not isinstance(sec_hashes, dict) or any(not isinstance(k, str) or not k for k in sec_hashes):
        raise ManifestError("invalid section_hashes mapping")
    for key, val in [("code_section_sha256", entry.get("code_section_sha256", "")),
                     ("iat_sha256", entry.get("iat_sha256", "")), *sec_hashes.items()]:
        if val or key in sec_hashes:
            validate_sha256_hex(val, key)
    if projected_packet_bytes(cat, path, sha_hex) > MAX_BODY_BYTES:
        raise ManifestError(f"telemetry packet exceeds {MAX_BODY_BYTES} bytes")


def _finding(code: str, msg: str, target: str = "") -> dict[str, Any]:
    return {"code": code, "severity": "high", "flags": FLAG_CRITICAL_INJECTION, "message": msg, "target": target}


def _parse_pe_headers(data: bytes) -> tuple[tuple[Any, ...] | None, str | None]:
    if len(data) < 64 or struct.unpack_from("<H", data, 0)[0] != 0x5A4D:
        return None, "Invalid or truncated DOS header"
    e_lfanew = struct.unpack_from("<I", data, 60)[0]
    if e_lfanew < 64 or e_lfanew + 24 > len(data) or struct.unpack_from("<I", data, e_lfanew)[0] != 0x4550:
        return None, f"Invalid e_lfanew or PE signature: {e_lfanew}"
    machine, num_sec, _, _, _, opt_size, _ = struct.unpack_from("<HHIIIHH", data, e_lfanew + 4)
    opt_off = e_lfanew + 24
    if opt_size < 2 or opt_off + opt_size > len(data):
        return None, f"Out-of-bounds Optional Header: size={opt_size}"
    spec = PE_ARCH_MAP.get(struct.unpack_from("<H", data, opt_off)[0])
    if spec is None or opt_size < spec[1]:
        return None, "Unsupported or truncated Optional Header"
    return (spec[0], machine, num_sec, opt_off, opt_size, opt_off + opt_size, spec[2], spec[3], spec[4]), None


def _parse_pe_sections(data: bytes, table_off: int, num_sec: int, findings: list[dict[str, Any]]):
    if num_sec == 0 or table_off + num_sec * 40 > len(data):
        return [], {}, f"Invalid section table bounds: count={num_sec}"
    sections, sec_hashes = [], {}
    for off in range(table_off, table_off + num_sec * 40, 40):
        vsize, vaddr, rsize, rptr, _, _, _, _, chars = struct.unpack_from("<IIIIIIHHI", data, off + 8)
        raw_name = data[off : off + 8].rstrip(b"\x00")
        printable = bool(raw_name) and all(32 <= b <= 126 for b in raw_name)
        name = raw_name.decode("ascii" if printable else "latin-1", errors="replace")
        if not printable or not name.strip() or name.lower() in SUSPICIOUS_SECTIONS:
            findings.append(_finding("SUSPICIOUS_SECTION_NAME", f"Suspicious section: {name!r}", name))
        sections.append((name, vsize, vaddr, rsize, rptr, chars))
        if rsize > 0 and (rptr == 0 or rptr + rsize > len(data)):
            findings.append(_finding("SECTION_OUT_OF_BOUNDS", f"Section {name!r} exceeds file", name))
            continue
        if name.lower() in HASHED_SECTIONS or bool(chars & 0x20000000):
            sec_hashes[name] = sha256_bytes(data[rptr : rptr + rsize])
    return sections, dict(sorted(sec_hashes.items())), None


def _rva_to_off(rva: int, sections: list[tuple[str, int, int, int, int, int]], size: int) -> int | None:
    for _, vsize, vaddr, rsize, rptr, _ in sections:
        if vaddr <= rva < vaddr + max(vsize, rsize):
            delta = rva - vaddr
            return rptr + delta if delta < rsize and rptr + delta < size else None
    return None


def _read_cstr(data: bytes, off: int | None) -> str | None:
    end = -1 if off is None or not 0 <= off < len(data) else data.find(b"\x00", off, min(len(data), off + 256))
    return None if end == -1 else data[off:end].decode("ascii", errors="replace")


def _parse_thunks(
    data: bytes, thunk_rva: int, is_plus: bool, sections: list[Any], findings: list[dict[str, Any]], dll: str,
) -> tuple[list[str], list[int]]:
    offset = _rva_to_off(thunk_rva, sections, len(data))
    if offset is None:
        findings.append(_finding("INVALID_IMPORT_THUNK", f"Bad thunk RVA in {dll}", dll))
        return [], []
    step, fmt, ord_flag = (8, "<Q", 1 << 63) if is_plus else (4, "<I", 1 << 31)
    funcs, ordinals = [], []
    for pos in range(offset, offset + 4096 * step, step):
        if pos + step > len(data):
            findings.append(_finding("TRUNCATED_IMPORT_THUNK", f"Truncated IAT in {dll}", dll))
            break
        val = struct.unpack_from(fmt, data, pos)[0]
        if val == 0:
            break
        if val & ord_flag:
            ordinals.append(val & 0xFFFF)
            funcs.append(f"ordinal#{val & 0xFFFF}")
            continue
        name_off = _rva_to_off(val, sections, len(data))
        fn = _read_cstr(data, None if name_off is None else name_off + 2)
        if not fn:
            findings.append(_finding("INVALID_IMPORT_NAME", f"Bad import name in {dll}", dll))
            break
        funcs.append(fn)
    return funcs, ordinals


def _parse_imports(
    data: bytes, hdr: tuple[Any, ...], sections: list[Any], findings: list[dict[str, Any]],
) -> tuple[dict[str, list[str]], dict[str, list[int]]]:
    _, _, _, opt_off, opt_size, _, count_off, dir_off, is_plus = hdr
    if opt_size < dir_off + 16 or struct.unpack_from("<I", data, opt_off + count_off)[0] < 2:
        return {}, {}
    import_rva = struct.unpack_from("<I", data, opt_off + dir_off + 8)[0]
    table_off = None if import_rva == 0 else _rva_to_off(import_rva, sections, len(data))
    if import_rva == 0 or table_off is None:
        if import_rva != 0:
            findings.append(_finding("INVALID_IMPORT_DIRECTORY", f"Bad Import RVA: 0x{import_rva:X}"))
        return {}, {}
    imports, ordinals = {}, {}
    for pos in range(table_off, table_off + 256 * 20, 20):
        if pos + 20 > len(data):
            findings.append(_finding("TRUNCATED_IMPORT_TABLE", "Truncated import descriptor"))
            break
        oft, _, _, name_rva, ft = struct.unpack_from("<IIIII", data, pos)
        if oft == 0 and name_rva == 0 and ft == 0:
            break
        dll_raw = _read_cstr(data, _rva_to_off(name_rva, sections, len(data)))
        if not dll_raw:
            findings.append(_finding("INVALID_IMPORT_DLL", "Unreadable imported DLL name"))
            break
        dll = dll_raw.lower()
        funcs, ords = _parse_thunks(data, oft or ft, is_plus, sections, findings, dll)
        imports.setdefault(dll, []).extend(funcs)
        if ords:
            ordinals.setdefault(dll, []).extend(ords)
    return dict(sorted(imports.items())), dict(sorted(ordinals.items()))


def analyze_pe_bytes(
    data: bytes, filename: str = "", proxy_whitelist: Mapping[str, Any] | None = None, check_proxy: bool = True,
) -> dict[str, Any]:
    digest, findings, lower_name = sha256_bytes(data), [], filename.lower()
    wl = {k.strip().lower(): {x.strip().lower() for x in ([v] if isinstance(v, str) else v) if x.strip()}
          for k, v in (proxy_whitelist or {}).items()}
    whitelisted = check_proxy and lower_name in PROXY_HIJACK_DLLS and digest in wl.get(lower_name, set())
    if check_proxy and lower_name in PROXY_HIJACK_DLLS and not whitelisted:
        findings.append(_finding("UNREGISTERED_PROXY_DLL", f"Unregistered proxy: {filename}", filename))
    hdr, err = _parse_pe_headers(data)
    secs, sec_hashes, sec_err = ([], {}, None) if err or hdr is None else _parse_pe_sections(
        data, hdr[5], hdr[2], findings
    )
    errors = [e for e in (err, sec_err) if e]
    imports, ordinals = ({}, {}) if errors or hdr is None else _parse_imports(data, hdr, secs, findings)
    all_funcs = {fn for funcs in imports.values() for fn in funcs}
    for api in sorted(all_funcs & DIRECT_INJECTION_APIS):
        findings.append(_finding("SUSPICIOUS_INJECTION_API", f"Suspicious API: {api}", api))
    loaders, helpers = sorted(all_funcs & LOAD_LIBRARY_APIS), sorted(all_funcs & REMOTE_HELPER_APIS)
    if loaders and helpers:
        findings.append(_finding("INJECTION_API_COMBO", "LoadLibrary combo", ", ".join(loaders + helpers)))
    code_canon = "\n".join(f"{k}:{v}" for k, v in sorted(sec_hashes.items()))
    iat_canon = "\n".join(f"{dll}:{','.join(fns)}" for dll, fns in sorted(imports.items()))
    status = "error" if errors else "ok"
    if not errors and findings:
        status = "alert"
    arch, machine = ("", 0) if errors or hdr is None else (hdr[0], hdr[1])
    return {
        "filename": filename, "file_sha256": digest, "status": status, "architecture": arch, "machine": machine,
        "sections": [s[0] for s in secs], "section_hashes": sec_hashes, "imports": imports, "errors": errors,
        "code_section_sha256": sha256_bytes(code_canon.encode("utf-8")) if code_canon else "",
        "ordinal_imports": ordinals, "iat_sha256": sha256_bytes(iat_canon.encode("utf-8")) if iat_canon else "",
        "imported_proxy_dlls": sorted(dll for dll in imports if dll in PROXY_HIJACK_DLLS),
        "whitelisted_proxy": whitelisted, "findings": findings}


def _scan_tree(root: Path) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    if not root.is_dir():
        raise ManifestError(f"scan root is not a directory: {root}")
    entries, pe_alerts = [], {}
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        norm_path, raw = normalize_path(item.relative_to(root).as_posix()), item.read_bytes()
        is_dll = item.suffix.lower() in DLL_EXTENSIONS
        pe = analyze_pe_bytes(raw, item.name, check_proxy=False) if is_dll else None
        errs = [] if pe is None else [_finding("MALFORMED_PE_HEADER", e, norm_path) for e in pe["errors"]]
        alerts = [] if pe is None else pe["findings"] + errs
        entry = {
            "category": "dll" if is_dll else "resource", "file_size": len(raw), "path": norm_path,
            "code_section_sha256": "" if pe is None else pe["code_section_sha256"],
            "iat_sha256": "" if pe is None else pe["iat_sha256"], "sha256": sha256_bytes(raw),
            "opcode": OP_CHECK_DLL_HASH if is_dll else OP_CHECK_RESOURCE_HASH,
            "section_hashes": {} if pe is None else pe["section_hashes"],
            "security_flags": FLAG_CRITICAL_INJECTION if alerts else 0,
        }
        validate_entry_contract(entry)
        entries.append(entry)
        if alerts:
            pe_alerts[norm_path] = alerts
    entries.sort(key=lambda x: (x["path"], x["category"]))
    return entries, pe_alerts


def scan_directory(root: Path) -> list[dict[str, Any]]:
    return _scan_tree(root)[0]


def compute_manifest_seal(manifest_body: dict[str, Any]) -> str:
    payload = {k: v for k, v in manifest_body.items() if k != "manifest_sha256"}
    return sha256_bytes(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def _wrap_manifest(entries: list[dict[str, Any]], whitelist_version: str = "1") -> dict[str, Any]:
    manifest = {
        "entries": entries, "manifest_version": MANIFEST_VERSION, "whitelist_version": str(whitelist_version),
        "protocol_contract": {"dll_opcode": f"0x{OP_CHECK_DLL_HASH:04X}", "max_body_bytes": MAX_BODY_BYTES,
                              "resource_opcode": f"0x{OP_CHECK_RESOURCE_HASH:04X}"},
    }
    manifest["manifest_sha256"] = compute_manifest_seal(manifest)
    return manifest


def build_manifest(root: Path, whitelist_version: str = "1") -> dict[str, Any]:
    return _wrap_manifest(scan_directory(root), whitelist_version=whitelist_version)


def encode_json_manifest(manifest: dict[str, Any]) -> bytes:
    return (json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def _validate_manifest_entries(entries: Any) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise ManifestError("manifest entries must be a list")
    seen, prev_key = set(), None
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError("manifest entry must be an object")
        validate_entry_contract(entry)
        key = (entry["path"], entry["category"])
        if entry["path"] in seen or (prev_key is not None and key < prev_key):
            raise ManifestError(f"duplicate or unsorted manifest path: {entry['path']}")
        seen.add(entry["path"])
        prev_key = key
    return entries


def decode_json_manifest(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"malformed JSON manifest: {exc}") from exc
    if not isinstance(data, dict) or data.get("manifest_version") != MANIFEST_VERSION:
        raise ManifestError("invalid JSON manifest root or unsupported manifest_version")
    if validate_sha256_hex(data.get("manifest_sha256", ""), "manifest_sha256") != compute_manifest_seal(data):
        raise ManifestError("JSON manifest_sha256 seal mismatch")
    _validate_manifest_entries(data.get("entries"))
    return data


def _read_slice(payload: bytes, offset: int, size: int) -> tuple[bytes, int]:
    if offset + size > len(payload):
        raise ManifestError("truncated binary manifest payload")
    return payload[offset : offset + size], offset + size


def encode_binary_manifest(manifest: dict[str, Any]) -> bytes:
    entries = _validate_manifest_entries(manifest.get("entries"))
    buf = bytearray(struct.pack(BINARY_HEADER_FMT, BINARY_MAGIC, MANIFEST_VERSION, 0, len(entries)))
    for e in entries:
        path_b = e["path"].encode("utf-8")
        cat = 1 if e["category"] == "dll" else 2
        buf.extend(struct.pack("<BHIQH", cat, e["opcode"], e["security_flags"], e["file_size"], len(path_b)))
        buf.extend(path_b + bytes.fromhex(e["sha256"]))
        for opt_key in ("code_section_sha256", "iat_sha256"):
            val = e.get(opt_key, "")
            buf.extend(b"\x01" + bytes.fromhex(validate_sha256_hex(val)) if val else b"\x00")
        sec_items = sorted(e.get("section_hashes", {}).items())
        buf.extend(struct.pack("<H", len(sec_items)))
        for sec_name, digest in sec_items:
            nb = sec_name.encode("utf-8")
            buf.extend(bytes([len(nb)]) + nb + bytes.fromhex(digest))
    return bytes(buf + hashlib.sha256(buf).digest())


def _decode_binary_entry(payload: bytes, offset: int) -> tuple[dict[str, Any], int]:
    hdr_b, offset = _read_slice(payload, offset, 17)
    cat_code, opcode, sec_flags, file_size, path_len = struct.unpack("<BHIQH", hdr_b)
    path_b, offset = _read_slice(payload, offset, path_len)
    sha_b, offset = _read_slice(payload, offset, 32)
    opt_vals: list[str] = []
    for _ in range(2):
        flag_b, offset = _read_slice(payload, offset, 1)
        if flag_b[0] not in (0, 1):
            raise ManifestError("invalid binary digest flag")
        dig_b, offset = _read_slice(payload, offset, 32 if flag_b[0] else 0)
        opt_vals.append(dig_b.hex())
    cnt_b, offset = _read_slice(payload, offset, 2)
    sec_hashes: dict[str, str] = {}
    for _ in range(struct.unpack("<H", cnt_b)[0]):
        nlen_b, offset = _read_slice(payload, offset, 1)
        pair_b, offset = _read_slice(payload, offset, nlen_b[0] + 32)
        sec_hashes[pair_b[:-32].decode("utf-8")] = pair_b[-32:].hex()
    entry = {
        "category": {1: "dll", 2: "resource"}.get(cat_code, ""), "code_section_sha256": opt_vals[0],
        "file_size": file_size, "iat_sha256": opt_vals[1], "opcode": opcode, "path": path_b.decode("utf-8"),
        "section_hashes": sec_hashes, "security_flags": sec_flags, "sha256": sha_b.hex()}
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
    offset, entries = BINARY_HEADER_SIZE, []
    for _ in range(count):
        entry, offset = _decode_binary_entry(payload, offset)
        entries.append(entry)
    if offset != len(payload):
        raise ManifestError(f"unconsumed trailing bytes in binary manifest: {len(payload) - offset}")
    return _wrap_manifest(_validate_manifest_entries(entries))


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    raw = manifest_path.read_bytes()
    is_bin = raw.startswith(BINARY_MAGIC) or manifest_path.suffix.lower() == ".bin"
    return decode_binary_manifest(raw) if is_bin else decode_json_manifest(raw)


def export_whitelist_text(manifest: dict[str, Any]) -> str:
    entries = _validate_manifest_entries(manifest.get("entries"))
    lines = [f"{e['category']}|{e['path']}|{e['sha256']}" for e in entries]
    return "\n".join(lines) + ("\n" if lines else "")


def verify_directory(root: Path, manifest: dict[str, Any], allow_dxvk_hashes: set[str] | None = None):
    allowed_dxvk = {validate_sha256_hex(h, "allow_dxvk_sha256") for h in (allow_dxvk_hashes or set())}
    expected_map = {item["path"]: item for item in _validate_manifest_entries(manifest["entries"])}
    actual_list, pe_alerts = _scan_tree(root)
    actual_map, findings, allowed_extra = {item["path"]: item for item in actual_list}, [], []
    checks = (("file_size", "file_size_mismatch", False), ("sha256", "hash_mismatch", False),
              ("code_section_sha256", "pe_code_section_tamper", True),
              ("section_hashes", "pe_section_hash_mismatch", True), ("iat_sha256", "pe_iat_tamper", True))
    for path, exp in sorted(expected_map.items()):
        act, flag = actual_map.get(path), FLAG_CRITICAL_INJECTION if exp["category"] == "dll" else 0
        if act is None:
            findings.append({"kind": "missing_file", "path": path, "flags": flag})
            continue
        for field, kind, crit in checks:
            if exp.get(field) != act.get(field):
                findings.append({"kind": kind, "path": path, "flags": FLAG_CRITICAL_INJECTION if crit else flag})
    for path, act in sorted(actual_map.items()):
        alerts = pe_alerts.get(path, [])
        findings.extend({"kind": x["code"].lower(), "path": path, "flags": x["flags"]} for x in alerts)
        if path in expected_map:
            continue
        is_dll = act["category"] == "dll"
        if is_dll and Path(path).name.lower() in DXVK_DLL_NAMES and act["sha256"] in allowed_dxvk:
            allowed_extra.append(path)
            continue
        kind = "wild_dll" if is_dll else "unexpected_resource"
        findings.append({"kind": kind, "path": path, "flags": FLAG_CRITICAL_INJECTION if is_dll else 0})
    return {"allowed_dxvk": allowed_extra, "findings": findings, "verified_count": len(expected_map),
            "critical_injection": any((x["flags"] & FLAG_CRITICAL_INJECTION) != 0 for x in findings),
            "status": "PASS" if not findings else "FAIL"}


def diff_manifests(base: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    base_map = {item["path"]: item for item in _validate_manifest_entries(base["entries"])}
    target_map = {item["path"]: item for item in _validate_manifest_entries(target["entries"])}
    changes: list[dict[str, Any]] = []
    for path in sorted(set(base_map) | set(target_map)):
        old, new = base_map.get(path), target_map.get(path)
        if old is None:
            changes.append({"kind": "added", "path": path, "category": new["category"],
                            "flags": FLAG_CRITICAL_INJECTION if new["category"] == "dll" else 0})
            continue
        if new is None:
            changes.append({"kind": "removed", "path": path, "category": old["category"], "flags": 0})
            continue
        if old["sha256"] != new["sha256"] or old["file_size"] != new["file_size"]:
            changes.append({"kind": "hash_changed", "path": path, "flags": new["security_flags"]})
        for field, kind in (("code_section_sha256", "section_changed"), ("iat_sha256", "iat_changed")):
            if old[field] != new[field]:
                changes.append({"kind": kind, "path": path, "flags": FLAG_CRITICAL_INJECTION})
        if old["security_flags"] != new["security_flags"]:
            nf = new["security_flags"]
            changes.append({"kind": "flags_changed", "path": path, "old_flags": old["security_flags"],
                            "new_flags": nf, "critical_injection": bool(nf & 2)})
    return {"changes": changes, "has_diff": bool(changes), "total_changes": len(changes)}


def _run_generate(args: argparse.Namespace) -> int:
    manifest = build_manifest(Path(args.root), whitelist_version=args.whitelist_version)
    outputs: dict[str, str] = {}
    for key, out_path, builder in (
        ("json_sha256", args.out_json, lambda: encode_json_manifest(manifest)),
        ("bin_sha256", args.out_bin, lambda: encode_binary_manifest(manifest)),
        ("whitelist_sha256", args.out_whitelist, lambda: export_whitelist_text(manifest).encode("utf-8")),
    ):
        if out_path:
            blob = builder()
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(blob)
            outputs[key] = sha256_bytes(blob)
    print(json.dumps({"entries": len(manifest["entries"]), "outputs": outputs}, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Unified PE/IAT & SecuritySystem manifest CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd, flags in (
        ("generate", ("--root*", "--out-json*", "--out-bin", "--out-whitelist")),
        ("verify", ("--root*", "--manifest*")), ("diff", ("--base*", "--target*")),
    ):
        p = sub.add_parser(cmd)
        for flag in flags:
            p.add_argument(flag.rstrip("*"), required=flag.endswith("*"))
        if cmd == "generate":
            p.add_argument("--whitelist-version", default="1")
        if cmd == "verify":
            p.add_argument("--allow-dxvk-sha256", action="append", default=[])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "generate":
            return _run_generate(args)
        if args.command == "verify":
            allow = {p.strip().lower() for i in args.allow_dxvk_sha256 for p in i.split(",") if p.strip()}
            rep = verify_directory(Path(args.root), load_manifest(Path(args.manifest)), allow_dxvk_hashes=allow)
            code = 0 if rep["status"] == "PASS" else 1
        else:
            rep = diff_manifests(load_manifest(Path(args.base)), load_manifest(Path(args.target)))
            code = 1 if rep["has_diff"] else 0
        print(json.dumps(rep, sort_keys=True, ensure_ascii=False))
        return code
    except (ManifestError, OSError) as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
