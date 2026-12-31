# 【模块职责】纯标准库 PE32/PE32+ 节区哈希、导入表解析与代理 DLL 侧载取证引擎。
# 【上游入口与下游输出】供命令行与单元测试调用，只读扫描 PE 文件或目录并输出结构化取证报告。
# 【线程模型与不变量】全程只读磁盘与内存字节，无全局可变状态，不修改任何原版客户端二进制。
# 【安全修改指南】增改检测规则后运行 test_l188_dll_resource_hash_manifest.py 与 readability_lint 门禁。

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import struct
import sys
from typing import Iterable, Mapping, Sequence

DOS_MAGIC = 0x5A4D
PE_SIGNATURE = 0x00004550
PE32_MAGIC = 0x010B
PE32PLUS_MAGIC = 0x020B
IMAGE_SCN_MEM_EXECUTE = 0x20000000

PE_EXTENSIONS = frozenset({".exe", ".dll", ".sys", ".ocx"})
HASHED_SECTION_NAMES = frozenset({".text", ".rdata"})
PROXY_HIJACK_DLLS = frozenset({"d3d9.dll", "dxgi.dll", "version.dll", "winmm.dll", "dbghelp.dll", "wsock32.dll"})
SUSPICIOUS_SECTION_NAMES = frozenset({
    ".hook", ".inject", ".detour", ".cheat", ".hack", ".shell", ".stub", ".patch",
    ".payload", ".upx", "upx0", "upx1",
})
DIRECT_INJECTION_APIS = frozenset({
    "VirtualAllocEx", "WriteProcessMemory", "CreateRemoteThread", "NtCreateThreadEx",
    "QueueUserAPC", "SetWindowsHookExA", "SetWindowsHookExW",
})
LOAD_LIBRARY_APIS = frozenset({"LoadLibraryA", "LoadLibraryW"})
REMOTE_HELPER_APIS = DIRECT_INJECTION_APIS | frozenset({"OpenProcess", "VirtualProtectEx"})
MAX_IMPORT_DESCRIPTORS = 256
MAX_THUNKS_PER_DLL = 4096
MAX_CSTRING_LEN = 256


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    target: str = ""


@dataclass(frozen=True)
class SectionInfo:
    name: str
    virtual_size: int
    virtual_address: int
    size_of_raw_data: int
    pointer_to_raw_data: int
    characteristics: int
    executable: bool
    sha256: str | None = None


@dataclass
class PeAnalysisReport:
    path: str
    filename: str
    status: str
    file_sha256: str
    architecture: str = ""
    machine: int = 0
    sections: list[SectionInfo] = field(default_factory=list)
    section_hashes: dict[str, str] = field(default_factory=dict)
    imports: dict[str, list[str]] = field(default_factory=dict)
    ordinal_imports: dict[str, list[int]] = field(default_factory=dict)
    imported_proxy_dlls: list[str] = field(default_factory=list)
    whitelisted_proxy: bool = False
    errors: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def has_alerts(self) -> bool:
        return bool(self.errors or any(item.severity == "high" for item in self.findings))


@dataclass
class DirectoryScanReport:
    root: str
    status: str
    files: dict[str, PeAnalysisReport] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    def has_alerts(self) -> bool:
        file_alert = any(report.has_alerts() for report in self.files.values())
        return file_alert or any(item.severity == "high" for item in self.findings)


def normalize_whitelist(raw_whitelist: Mapping[str, str | Iterable[str]] | None) -> dict[str, set[str]]:
    if not raw_whitelist:
        return {}
    normalized: dict[str, set[str]] = {}
    for name, digests in raw_whitelist.items():
        key = name.strip().lower()
        if isinstance(digests, str):
            normalized[key] = {digests.strip().lower()}
            continue
        normalized[key] = {item.strip().lower() for item in digests if item.strip()}
    return normalized


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_headers(data: bytes) -> tuple[dict[str, int | str] | None, str | None]:
    if len(data) < 64:
        return None, "Truncated DOS header: file smaller than 64 bytes"
    dos_magic = struct.unpack_from("<H", data, 0)[0]
    if dos_magic != DOS_MAGIC:
        return None, f"Invalid DOS magic: 0x{dos_magic:04X}"
    e_lfanew = struct.unpack_from("<I", data, 60)[0]
    if e_lfanew < 64 or e_lfanew + 24 > len(data):
        return None, f"Out-of-bounds e_lfanew: {e_lfanew}"
    pe_sig = struct.unpack_from("<I", data, e_lfanew)[0]
    if pe_sig != PE_SIGNATURE:
        return None, f"Invalid PE signature: 0x{pe_sig:08X}"
    coff_off = e_lfanew + 4
    machine, num_sec, _, _, _, opt_size, _ = struct.unpack_from("<HHIIIHH", data, coff_off)
    opt_off = coff_off + 20
    if opt_size < 2 or opt_off + opt_size > len(data):
        return None, f"Out-of-bounds Optional Header: offset={opt_off}, size={opt_size}"
    magic = struct.unpack_from("<H", data, opt_off)[0]
    arch_map = {PE32_MAGIC: ("PE32", 96), PE32PLUS_MAGIC: ("PE32+", 112)}
    if magic not in arch_map:
        return None, f"Unsupported Optional Header magic: 0x{magic:04X}"
    arch, min_opt = arch_map[magic]
    if opt_size < min_opt:
        return None, f"Truncated {arch} Optional Header: size={opt_size}"
    return {
        "architecture": arch, "machine": machine, "num_sections": num_sec,
        "opt_offset": opt_off, "opt_size": opt_size,
        "sec_table_offset": opt_off + opt_size, "is_pe32_plus": int(magic == PE32PLUS_MAGIC),
    }, None


def _decode_section_name(raw_name: bytes) -> tuple[str, bool]:
    trimmed = raw_name.rstrip(b"\x00")
    if not trimmed:
        return "", True
    if not all(32 <= byte <= 126 for byte in trimmed):
        return trimmed.decode("latin-1", errors="replace"), True
    text = trimmed.decode("ascii")
    return text, not text.strip()


def _hash_and_check_section(
    data: bytes, name: str, bad_name: bool, raw_ptr: int, raw_size: int,
    executable: bool, findings: list[Finding],
) -> str | None:
    lower_name = name.lower()
    if bad_name or lower_name in SUSPICIOUS_SECTION_NAMES:
        findings.append(Finding("SUSPICIOUS_SECTION_NAME", "high", f"Suspicious section: {name!r}", name))
    if raw_size > 0 and (raw_ptr == 0 or raw_ptr + raw_size > len(data)):
        msg = f"Section {name!r} raw range [{raw_ptr}, {raw_ptr + raw_size}) exceeds file"
        findings.append(Finding("SECTION_OUT_OF_BOUNDS", "high", msg, name))
        return None
    if lower_name in HASHED_SECTION_NAMES or executable:
        return sha256_bytes(data[raw_ptr : raw_ptr + raw_size])
    return None


def _parse_sections(
    data: bytes, table_off: int, num_sec: int, findings: list[Finding],
) -> tuple[list[SectionInfo], dict[str, str], str | None]:
    table_end = table_off + num_sec * 40
    if num_sec == 0 or table_end > len(data):
        return [], {}, f"Invalid section table bounds: count={num_sec}, end={table_end}"
    sections: list[SectionInfo] = []
    sec_hashes: dict[str, str] = {}
    for index in range(num_sec):
        off = table_off + index * 40
        vsize, vaddr, rsize, rptr, _, _, _, _, chars = struct.unpack_from("<IIIIIIHHI", data, off + 8)
        name, bad_name = _decode_section_name(data[off : off + 8])
        executable = bool(chars & IMAGE_SCN_MEM_EXECUTE)
        digest = _hash_and_check_section(data, name, bad_name, rptr, rsize, executable, findings)
        sections.append(SectionInfo(name, vsize, vaddr, rsize, rptr, chars, executable, digest))
        if digest is not None:
            sec_hashes[name] = digest
    return sections, sec_hashes, None


def rva_to_offset(rva: int, sections: Sequence[SectionInfo], file_size: int) -> int | None:
    for sec in sections:
        span = max(sec.virtual_size, sec.size_of_raw_data)
        if sec.virtual_address <= rva < sec.virtual_address + span:
            delta = rva - sec.virtual_address
            if delta >= sec.size_of_raw_data:
                return None
            file_off = sec.pointer_to_raw_data + delta
            return file_off if file_off < file_size else None
    return None


def _read_cstring(data: bytes, offset: int) -> str | None:
    if offset < 0 or offset >= len(data):
        return None
    end = data.find(b"\x00", offset, min(len(data), offset + MAX_CSTRING_LEN))
    if end == -1:
        return None
    return data[offset:end].decode("ascii", errors="replace")


def _read_import_dir_rva(data: bytes, header: Mapping[str, int | str]) -> tuple[int, int]:
    is_plus = bool(header["is_pe32_plus"])
    opt_off = int(header["opt_offset"])
    opt_size = int(header["opt_size"])
    count_off = 108 if is_plus else 92
    dir_off = 112 if is_plus else 96
    if opt_size < dir_off + 16:
        return 0, 0
    if struct.unpack_from("<I", data, opt_off + count_off)[0] < 2:
        return 0, 0
    return struct.unpack_from("<II", data, opt_off + dir_off + 8)


def _parse_thunks(
    data: bytes, thunk_rva: int, is_plus: bool, sections: Sequence[SectionInfo],
    findings: list[Finding], dll_name: str,
) -> tuple[list[str], list[int]]:
    offset = rva_to_offset(thunk_rva, sections, len(data))
    if offset is None:
        findings.append(Finding("INVALID_IMPORT_THUNK", "high", f"Bad thunk RVA in {dll_name}", dll_name))
        return [], []
    step = 8 if is_plus else 4
    fmt = "<Q" if is_plus else "<I"
    ord_flag = 1 << 63 if is_plus else 1 << 31
    funcs: list[str] = []
    ordinals: list[int] = []
    for index in range(MAX_THUNKS_PER_DLL):
        pos = offset + index * step
        if pos + step > len(data):
            findings.append(Finding("TRUNCATED_IMPORT_THUNK", "high", f"Truncated IAT in {dll_name}", dll_name))
            break
        entry = struct.unpack_from(fmt, data, pos)[0]
        if entry == 0:
            break
        if entry & ord_flag:
            ordinal = entry & 0xFFFF
            ordinals.append(ordinal)
            funcs.append(f"ordinal#{ordinal}")
            continue
        name_off = rva_to_offset(entry, sections, len(data))
        fn_name = None if name_off is None else _read_cstring(data, name_off + 2)
        if not fn_name:
            findings.append(Finding("INVALID_IMPORT_NAME", "high", f"Bad import name in {dll_name}", dll_name))
            break
        funcs.append(fn_name)
    return funcs, ordinals


def _parse_imports(
    data: bytes, header: Mapping[str, int | str], sections: Sequence[SectionInfo], findings: list[Finding],
) -> tuple[dict[str, list[str]], dict[str, list[int]]]:
    import_rva, _ = _read_import_dir_rva(data, header)
    if import_rva == 0:
        return {}, {}
    table_off = rva_to_offset(import_rva, sections, len(data))
    if table_off is None:
        findings.append(Finding("INVALID_IMPORT_DIRECTORY", "high", f"Bad Import RVA: 0x{import_rva:X}"))
        return {}, {}
    imports: dict[str, list[str]] = {}
    ordinals: dict[str, list[int]] = {}
    is_plus = bool(header["is_pe32_plus"])
    for index in range(MAX_IMPORT_DESCRIPTORS):
        pos = table_off + index * 20
        if pos + 20 > len(data):
            findings.append(Finding("TRUNCATED_IMPORT_TABLE", "high", "Truncated import descriptor"))
            break
        orig_first, _, _, name_rva, first_thunk = struct.unpack_from("<IIIII", data, pos)
        if orig_first == 0 and name_rva == 0 and first_thunk == 0:
            break
        name_off = rva_to_offset(name_rva, sections, len(data))
        dll_raw = None if name_off is None else _read_cstring(data, name_off)
        if not dll_raw:
            findings.append(Finding("INVALID_IMPORT_DLL", "high", "Unreadable imported DLL name"))
            break
        dll_name = dll_raw.lower()
        funcs, ords = _parse_thunks(data, orig_first or first_thunk, is_plus, sections, findings, dll_name)
        imports.setdefault(dll_name, []).extend(funcs)
        if ords:
            ordinals.setdefault(dll_name, []).extend(ords)
    return imports, ordinals


def _detect_suspicious_apis(imports: Mapping[str, Sequence[str]], findings: list[Finding]) -> None:
    all_funcs = {func for funcs in imports.values() for func in funcs}
    for api in sorted(all_funcs & DIRECT_INJECTION_APIS):
        findings.append(Finding("SUSPICIOUS_INJECTION_API", "high", f"Suspicious API: {api}", api))
    loaders = sorted(all_funcs & LOAD_LIBRARY_APIS)
    helpers = sorted(all_funcs & REMOTE_HELPER_APIS)
    if loaders and helpers:
        combo = ", ".join(loaders + helpers)
        findings.append(Finding("INJECTION_API_COMBO", "high", f"LoadLibrary + injection combo: {combo}", combo))


def _check_proxy_filename(
    filename: str, file_sha256: str, whitelist: Mapping[str, set[str]], findings: list[Finding],
) -> bool:
    lower_name = filename.lower()
    if lower_name not in PROXY_HIJACK_DLLS:
        return False
    if file_sha256 in whitelist.get(lower_name, set()):
        return True
    msg = f"Unregistered proxy sideload DLL: {filename} (sha256={file_sha256})"
    findings.append(Finding("UNREGISTERED_PROXY_DLL", "high", msg, filename))
    return False


def analyze_pe_bytes(
    data: bytes,
    filename: str,
    path: str = "",
    proxy_whitelist: Mapping[str, str | Iterable[str]] | None = None,
) -> PeAnalysisReport:
    whitelist = normalize_whitelist(proxy_whitelist)
    digest = sha256_bytes(data)
    report = PeAnalysisReport(path=path or filename, filename=filename, status="ok", file_sha256=digest)
    report.whitelisted_proxy = _check_proxy_filename(filename, digest, whitelist, report.findings)
    header, header_err = _parse_headers(data)
    if header_err is not None or header is None:
        report.errors.append(header_err or "Failed to parse PE headers")
        report.status = "error"
        return report
    report.architecture = str(header["architecture"])
    report.machine = int(header["machine"])
    sections, sec_hashes, sec_err = _parse_sections(
        data, int(header["sec_table_offset"]), int(header["num_sections"]), report.findings
    )
    if sec_err is not None:
        report.errors.append(sec_err)
        report.status = "error"
        return report
    report.sections = sections
    report.section_hashes = sec_hashes
    report.imports, report.ordinal_imports = _parse_imports(data, header, sections, report.findings)
    report.imported_proxy_dlls = sorted(dll for dll in report.imports if dll in PROXY_HIJACK_DLLS)
    _detect_suspicious_apis(report.imports, report.findings)
    if report.has_alerts():
        report.status = "alert"
    return report


def analyze_pe_file(
    file_path: Path | str, proxy_whitelist: Mapping[str, str | Iterable[str]] | None = None,
) -> PeAnalysisReport:
    target = Path(file_path)
    return analyze_pe_bytes(target.read_bytes(), target.name, str(target), proxy_whitelist=proxy_whitelist)


def build_manifest(
    directory: Path | str, proxy_whitelist: Mapping[str, str | Iterable[str]] | None = None,
) -> dict[str, dict[str, object]]:
    manifest: dict[str, dict[str, object]] = {}
    for item in sorted(Path(directory).iterdir()):
        if not item.is_file() or item.suffix.lower() not in PE_EXTENSIONS:
            continue
        report = analyze_pe_file(item, proxy_whitelist=proxy_whitelist)
        manifest[item.name] = {
            "architecture": report.architecture,
            "file_sha256": report.file_sha256,
            "section_hashes": dict(sorted(report.section_hashes.items())),
            "sections": [sec.name for sec in report.sections],
            "imports": {dll: list(funcs) for dll, funcs in sorted(report.imports.items())},
        }
    return manifest


def _compare_report_to_baseline(
    name: str, report: PeAnalysisReport, expected: Mapping[str, object],
) -> None:
    if expected.get("file_sha256") != report.file_sha256:
        report.findings.append(Finding("BASELINE_FILE_HASH_MISMATCH", "high", f"File hash diff: {name}", name))
    exp_sections = expected.get("section_hashes", {})
    if isinstance(exp_sections, Mapping):
        for sec_name, exp_hash in exp_sections.items():
            if report.section_hashes.get(sec_name) != exp_hash:
                msg = f"Section {sec_name} hash mismatch in {name}"
                tag = f"{name}:{sec_name}"
                report.findings.append(Finding("BASELINE_SECTION_HASH_MISMATCH", "high", msg, tag))
    exp_names = expected.get("sections", [])
    if isinstance(exp_names, list) and [sec.name for sec in report.sections] != exp_names:
        msg = f"Sections changed: {name}"
        report.findings.append(Finding("BASELINE_SECTION_LIST_MISMATCH", "high", msg, name))
    exp_imports = expected.get("imports", {})
    if isinstance(exp_imports, Mapping) and dict(report.imports) != dict(exp_imports):
        report.findings.append(Finding("BASELINE_IAT_MISMATCH", "high", f"IAT changed: {name}", name))


def scan_directory(
    directory: Path | str,
    proxy_whitelist: Mapping[str, str | Iterable[str]] | None = None,
    baseline: Mapping[str, Mapping[str, object]] | None = None,
) -> DirectoryScanReport:
    root = Path(directory)
    scan = DirectoryScanReport(root=str(root), status="ok")
    for item in sorted(root.iterdir()):
        if not item.is_file() or item.suffix.lower() not in PE_EXTENSIONS:
            continue
        report = analyze_pe_file(item, proxy_whitelist=proxy_whitelist)
        if baseline and item.name in baseline:
            _compare_report_to_baseline(item.name, report, baseline[item.name])
            if report.has_alerts():
                report.status = "alert"
        scan.files[item.name] = report
    if baseline:
        for expected_name in sorted(baseline):
            if expected_name not in scan.files:
                msg = f"Missing baseline PE: {expected_name}"
                scan.findings.append(Finding("BASELINE_FILE_MISSING", "high", msg, expected_name))
    if scan.has_alerts():
        scan.status = "alert"
    return scan


def _load_json_map(path_str: str | None) -> dict[str, object]:
    if not path_str:
        return {}
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PE32/PE32+ section hash and IAT sideload forensics")
    parser.add_argument("target", help="PE file or directory to scan")
    parser.add_argument("--whitelist", help="JSON file mapping proxy DLL names to SHA-256 hashes")
    parser.add_argument("--baseline", help="JSON baseline manifest file for integrity verification")
    parser.add_argument("--build-baseline", action="store_true", help="Print baseline JSON manifest")
    args = parser.parse_args(argv)
    target = Path(args.target)
    whitelist = _load_json_map(args.whitelist)
    if args.build_baseline:
        print(json.dumps(build_manifest(target, proxy_whitelist=whitelist), indent=2, ensure_ascii=False))
        return 0
    if target.is_dir():
        result = scan_directory(target, proxy_whitelist=whitelist, baseline=_load_json_map(args.baseline))
        print(json.dumps(asdict(result), indent=2, ensure_ascii=False))
        return 1 if result.has_alerts() else 0
    report = analyze_pe_file(target, proxy_whitelist=whitelist)
    print(json.dumps(asdict(report), indent=2, ensure_ascii=False))
    return 1 if report.has_alerts() else 0


if __name__ == "__main__":
    sys.exit(main())
