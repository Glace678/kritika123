#!/usr/bin/env python3
# 【模块职责】零依赖纯 Python 离线精析 DDS 二进制头（含 DX10 扩展），精确核算显存并执行四类红线审计。
# 【上游入口与下游输出】接收目录或 DDS 文件列表，输出确定性 JSON 审计报告与 Top-N 显存罪魁清单，只读不写回。
# 【线程模型与不变量】单进程纯函数式离线只读扫描；所有畸形或截断头均捕获为结构化告警条目，绝不抛出未处理异常。
# 【安全修改指南】修改格式表或红线阈值后，运行 python3 -m unittest tools/asset_auditor/test_l193_texture_shader_budget_audit.py 验证。

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import struct
import sys
from typing import Iterable, Sequence

DDS_MAGIC = b"DDS "
DDS_HEADER_SIZE = 124
DDS_BASE_BYTES = 128
DDS_PIXELFORMAT_SIZE = 32
DDS_DXT10_BYTES = 20
DDS_DX10_TOTAL_BYTES = DDS_BASE_BYTES + DDS_DXT10_BYTES

DDPF_ALPHAPIXELS = 0x1
DDPF_ALPHA = 0x2
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDPF_LUMINANCE = 0x20000

DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_CUBEMAP_ALLFACES = 0xFC00
DDSCAPS2_VOLUME = 0x200000
DX10_MISC_TEXTURECUBE = 0x4

ALERT_CORRUPT_HEADER = "CORRUPT_OR_TRUNCATED_HEADER"
ALERT_NON_POWER_OF_TWO = "NON_POWER_OF_TWO"
ALERT_MISSING_MIPMAP_CHAIN = "MISSING_MIPMAP_CHAIN"
ALERT_UNCOMPRESSED_OVER_BUDGET = "UNCOMPRESSED_OVER_BUDGET"


@dataclass(frozen=True)
class BudgetThresholds:
    uncompressed_max_dim: int = 1024
    uncompressed_max_vram_bytes: int = 4 * 1024 * 1024


@dataclass(frozen=True)
class DdsFormatInfo:
    format_name: str
    is_compressed: bool
    block_bytes: int
    bytes_per_pixel: int
    dxgi_format: int | None = None
    fourcc: str | None = None


@dataclass
class DdsAuditEntry:
    path: str
    valid: bool
    header_bytes: int = 0
    width: int = 0
    height: int = 0
    depth: int = 1
    mip_count: int = 0
    expected_mip_count: int = 0
    array_size: int = 1
    face_count: int = 1
    format_name: str = "UNKNOWN"
    is_compressed: bool = False
    block_bytes: int = 0
    bytes_per_pixel: int = 0
    dxgi_format: int | None = None
    fourcc: str | None = None
    actual_vram_bytes: int = 0
    full_mip_vram_bytes: int = 0
    violations: list[str] = field(default_factory=list)
    error_detail: str = ""


@dataclass
class AuditReport:
    total_files: int
    valid_files: int
    violation_files: int
    passed: bool
    total_vram_bytes: int
    total_full_mip_vram_bytes: int
    violation_counts: dict[str, int]
    top_offenders: list[dict[str, object]]
    entries: list[dict[str, object]]


FOURCC_FORMATS: dict[bytes, tuple[str, bool, int, int]] = {
    b"DXT1": ("DXT1", True, 8, 0),
    b"DXT2": ("DXT2", True, 16, 0),
    b"DXT3": ("DXT3", True, 16, 0),
    b"DXT4": ("DXT4", True, 16, 0),
    b"DXT5": ("DXT5", True, 16, 0),
    b"ATI1": ("ATI1", True, 8, 0),
    b"BC4U": ("BC4U", True, 8, 0),
    b"BC4S": ("BC4S", True, 8, 0),
    b"ATI2": ("ATI2", True, 16, 0),
    b"BC5U": ("BC5U", True, 16, 0),
    b"BC5S": ("BC5S", True, 16, 0),
}

DXGI_FORMATS: dict[int, tuple[str, bool, int, int]] = {
    1: ("DXGI_R32G32B32A32_TYPELESS", False, 0, 16),
    2: ("DXGI_R32G32B32A32_FLOAT", False, 0, 16),
    3: ("DXGI_R32G32B32A32_UINT", False, 0, 16),
    4: ("DXGI_R32G32B32A32_SINT", False, 0, 16),
    9: ("DXGI_R16G16B16A16_TYPELESS", False, 0, 8),
    10: ("DXGI_R16G16B16A16_FLOAT", False, 0, 8),
    11: ("DXGI_R16G16B16A16_UNORM", False, 0, 8),
    12: ("DXGI_R16G16B16A16_UINT", False, 0, 8),
    13: ("DXGI_R16G16B16A16_SNORM", False, 0, 8),
    14: ("DXGI_R16G16B16A16_SINT", False, 0, 8),
    24: ("DXGI_R10G10B10A2_UNORM", False, 0, 4),
    26: ("DXGI_R11G11B10_FLOAT", False, 0, 4),
    27: ("DXGI_R8G8B8A8_TYPELESS", False, 0, 4),
    28: ("DXGI_R8G8B8A8_UNORM", False, 0, 4),
    29: ("DXGI_R8G8B8A8_UNORM_SRGB", False, 0, 4),
    30: ("DXGI_R8G8B8A8_UINT", False, 0, 4),
    31: ("DXGI_R8G8B8A8_SNORM", False, 0, 4),
    32: ("DXGI_R8G8B8A8_SINT", False, 0, 4),
    34: ("DXGI_R16G16_FLOAT", False, 0, 4),
    41: ("DXGI_R32_FLOAT", False, 0, 4),
    49: ("DXGI_R8G8_UNORM", False, 0, 2),
    56: ("DXGI_R16_UNORM", False, 0, 2),
    61: ("DXGI_R8_UNORM", False, 0, 1),
    70: ("DXGI_BC1_TYPELESS", True, 8, 0),
    71: ("DXGI_BC1_UNORM", True, 8, 0),
    72: ("DXGI_BC1_UNORM_SRGB", True, 8, 0),
    73: ("DXGI_BC2_TYPELESS", True, 16, 0),
    74: ("DXGI_BC2_UNORM", True, 16, 0),
    75: ("DXGI_BC2_UNORM_SRGB", True, 16, 0),
    76: ("DXGI_BC3_TYPELESS", True, 16, 0),
    77: ("DXGI_BC3_UNORM", True, 16, 0),
    78: ("DXGI_BC3_UNORM_SRGB", True, 16, 0),
    79: ("DXGI_BC4_TYPELESS", True, 8, 0),
    80: ("DXGI_BC4_UNORM", True, 8, 0),
    81: ("DXGI_BC4_SNORM", True, 8, 0),
    82: ("DXGI_BC5_TYPELESS", True, 16, 0),
    83: ("DXGI_BC5_UNORM", True, 16, 0),
    84: ("DXGI_BC5_SNORM", True, 16, 0),
    87: ("DXGI_B8G8R8A8_UNORM", False, 0, 4),
    88: ("DXGI_B8G8R8X8_UNORM", False, 0, 4),
    90: ("DXGI_B8G8R8A8_TYPELESS", False, 0, 4),
    91: ("DXGI_B8G8R8A8_UNORM_SRGB", False, 0, 4),
    92: ("DXGI_B8G8R8X8_TYPELESS", False, 0, 4),
    93: ("DXGI_B8G8R8X8_UNORM_SRGB", False, 0, 4),
    94: ("DXGI_BC6H_TYPELESS", True, 16, 0),
    95: ("DXGI_BC6H_UF16", True, 16, 0),
    96: ("DXGI_BC6H_SF16", True, 16, 0),
    97: ("DXGI_BC7_TYPELESS", True, 16, 0),
    98: ("DXGI_BC7_UNORM", True, 16, 0),
    99: ("DXGI_BC7_UNORM_SRGB", True, 16, 0),
}


def is_power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def expected_mip_levels(width: int, height: int) -> int:
    max_dim = max(width, height)
    if max_dim <= 0:
        return 0
    return max_dim.bit_length()


def calculate_surface_vram(
    width: int,
    height: int,
    depth: int,
    mip_count: int,
    fmt: DdsFormatInfo,
    array_size: int = 1,
    face_count: int = 1,
) -> int:
    total_per_slice = 0
    for level in range(mip_count):
        mw = max(1, width >> level)
        mh = max(1, height >> level)
        md = max(1, depth >> level)
        if fmt.is_compressed:
            level_bytes = ((mw + 3) // 4) * ((mh + 3) // 4) * fmt.block_bytes * md
        else:
            level_bytes = mw * mh * fmt.bytes_per_pixel * md
        total_per_slice += level_bytes
    return total_per_slice * max(1, array_size) * max(1, face_count)


def _corrupt_entry(path_label: str, detail: str) -> DdsAuditEntry:
    return DdsAuditEntry(
        path=path_label,
        valid=False,
        violations=[ALERT_CORRUPT_HEADER],
        error_detail=detail,
    )


def _resolve_rgb_format(
    pf_flags: int, bit_count: int, r_mask: int, g_mask: int, b_mask: int, a_mask: int
) -> DdsFormatInfo | None:
    if bit_count <= 0 or bit_count % 8 != 0:
        return None
    bpp = bit_count // 8
    if pf_flags & DDPF_RGB:
        if bit_count == 32 and r_mask == 0x000000FF and g_mask == 0x0000FF00 and b_mask == 0x00FF0000:
            name = "RGBA8" if a_mask == 0xFF000000 else "RGBX8"
            return DdsFormatInfo(name, False, 0, 4)
        if bit_count == 32 and r_mask == 0x00FF0000 and g_mask == 0x0000FF00 and b_mask == 0x000000FF:
            name = "A8R8G8B8" if a_mask == 0xFF000000 else "X8R8G8B8"
            return DdsFormatInfo(name, False, 0, 4)
        if bit_count == 24:
            return DdsFormatInfo("R8G8B8", False, 0, 3)
        return DdsFormatInfo(f"RGB_{bit_count}BPP", False, 0, bpp)
    if pf_flags & DDPF_LUMINANCE:
        return DdsFormatInfo(f"LUMINANCE_{bit_count}BPP", False, 0, bpp)
    if pf_flags & DDPF_ALPHA:
        return DdsFormatInfo(f"ALPHA_{bit_count}BPP", False, 0, bpp)
    return None


def _parse_format_and_ext(
    data: bytes, pf_flags: int, fourcc: bytes, caps2: int
) -> tuple[DdsFormatInfo | None, int, int, int, str]:
    face_count = 1
    if caps2 & DDSCAPS2_CUBEMAP:
        face_bits = bin(caps2 & DDSCAPS2_CUBEMAP_ALLFACES).count("1")
        face_count = face_bits if face_bits > 0 else 6

    if pf_flags & DDPF_FOURCC:
        if fourcc == b"DX10":
            if len(data) < DDS_DX10_TOTAL_BYTES:
                return None, 0, 1, 1, f"DX10 header truncated: {len(data)} < {DDS_DX10_TOTAL_BYTES}"
            dxgi_fmt, _res_dim, misc_flag, array_size, _misc2 = struct.unpack_from("<5I", data, 128)
            spec = DXGI_FORMATS.get(dxgi_fmt)
            if spec is None:
                return None, 0, 1, 1, f"unsupported DXGI format: {dxgi_fmt}"
            dx10_faces = 6 if (misc_flag & DX10_MISC_TEXTURECUBE) else 1
            fmt = DdsFormatInfo(spec[0], spec[1], spec[2], spec[3], dxgi_format=dxgi_fmt, fourcc="DX10")
            return fmt, DDS_DX10_TOTAL_BYTES, max(1, array_size), dx10_faces, ""
        spec = FOURCC_FORMATS.get(fourcc)
        if spec is None:
            label = fourcc.decode("ascii", errors="replace")
            return None, 0, 1, 1, f"unsupported FourCC: {label}"
        fmt = DdsFormatInfo(spec[0], spec[1], spec[2], spec[3], fourcc=spec[0])
        return fmt, DDS_BASE_BYTES, 1, face_count, ""

    bit_count, r_mask, g_mask, b_mask, a_mask = struct.unpack_from("<5I", data, 88)
    fmt = _resolve_rgb_format(pf_flags, bit_count, r_mask, g_mask, b_mask, a_mask)
    if fmt is None:
        return None, 0, 1, 1, f"unsupported pixel format flags=0x{pf_flags:x} bpp={bit_count}"
    return fmt, DDS_BASE_BYTES, 1, face_count, ""


def _evaluate_violations(entry: DdsAuditEntry, thresholds: BudgetThresholds) -> list[str]:
    violations: list[str] = []
    if not is_power_of_two(entry.width) or not is_power_of_two(entry.height):
        violations.append(ALERT_NON_POWER_OF_TWO)
    if max(entry.width, entry.height) > 1 and entry.mip_count < entry.expected_mip_count:
        violations.append(ALERT_MISSING_MIPMAP_CHAIN)
    over_dim = max(entry.width, entry.height) >= thresholds.uncompressed_max_dim
    over_vram = entry.actual_vram_bytes > thresholds.uncompressed_max_vram_bytes
    if not entry.is_compressed and (over_dim or over_vram):
        violations.append(ALERT_UNCOMPRESSED_OVER_BUDGET)
    return violations


def parse_dds_bytes(
    data: bytes, path_label: str = "<memory>", thresholds: BudgetThresholds | None = None
) -> DdsAuditEntry:
    active_thresholds = thresholds or BudgetThresholds()
    if len(data) < DDS_BASE_BYTES:
        return _corrupt_entry(path_label, f"header truncated: {len(data)} < {DDS_BASE_BYTES}")
    if data[:4] != DDS_MAGIC:
        return _corrupt_entry(path_label, f"invalid magic: {data[:4]!r}")
    dw_size, _flags, height, width, _pitch, raw_depth, raw_mips = struct.unpack_from("<7I", data, 4)
    if dw_size != DDS_HEADER_SIZE or width == 0 or height == 0:
        return _corrupt_entry(path_label, f"invalid header/dims: size={dw_size} {width}x{height}")
    pf_size, pf_flags = struct.unpack_from("<2I", data, 76)
    if pf_size != DDS_PIXELFORMAT_SIZE:
        return _corrupt_entry(path_label, f"invalid DDS_PIXELFORMAT.dwSize: {pf_size}")
    caps2 = struct.unpack_from("<I", data, 112)[0]
    fmt, hdr_bytes, array_size, face_count, err = _parse_format_and_ext(data, pf_flags, data[84:88], caps2)
    if fmt is None:
        return _corrupt_entry(path_label, err)
    depth = raw_depth if (caps2 & DDSCAPS2_VOLUME) and raw_depth > 1 else 1
    mip_count = raw_mips if raw_mips >= 1 else 1
    exp_mips = expected_mip_levels(width, height)
    entry = DdsAuditEntry(
        path=path_label,
        valid=True,
        header_bytes=hdr_bytes,
        width=width,
        height=height,
        depth=depth,
        mip_count=mip_count,
        expected_mip_count=exp_mips,
        array_size=array_size,
        face_count=face_count,
        format_name=fmt.format_name,
        is_compressed=fmt.is_compressed,
        block_bytes=fmt.block_bytes,
        bytes_per_pixel=fmt.bytes_per_pixel,
        dxgi_format=fmt.dxgi_format,
        fourcc=fmt.fourcc,
        actual_vram_bytes=calculate_surface_vram(
            width, height, depth, mip_count, fmt, array_size, face_count
        ),
        full_mip_vram_bytes=calculate_surface_vram(
            width, height, depth, exp_mips, fmt, array_size, face_count
        ),
    )
    entry.violations = _evaluate_violations(entry, active_thresholds)
    return entry


def audit_dds_file(path: Path, thresholds: BudgetThresholds | None = None) -> DdsAuditEntry:
    label = path.as_posix()
    try:
        with path.open("rb") as handle:
            head = handle.read(DDS_DX10_TOTAL_BYTES)
    except OSError as exc:
        return _corrupt_entry(label, f"io error: {exc}")
    return parse_dds_bytes(head, label, thresholds)


def _iter_target_dds(target: Path) -> Iterable[Path]:
    if not target.is_dir():
        return (target,)
    return (p for p in target.rglob("*") if p.is_file() and p.suffix.lower() == ".dds")


def discover_dds_files(targets: Iterable[Path]) -> list[Path]:
    found: set[Path] = set()
    for target in targets:
        found.update(_iter_target_dds(target))
    return sorted(found, key=lambda item: item.as_posix())


def build_audit_report(entries: Sequence[DdsAuditEntry], top_n: int = 10) -> AuditReport:
    violation_counts = {
        ALERT_CORRUPT_HEADER: 0,
        ALERT_NON_POWER_OF_TWO: 0,
        ALERT_MISSING_MIPMAP_CHAIN: 0,
        ALERT_UNCOMPRESSED_OVER_BUDGET: 0,
    }
    valid_files = 0
    violation_files = 0
    total_vram = 0
    total_full_vram = 0

    for entry in entries:
        if entry.valid:
            valid_files += 1
            total_vram += entry.actual_vram_bytes
            total_full_vram += entry.full_mip_vram_bytes
        if entry.violations:
            violation_files += 1
            for code in entry.violations:
                violation_counts[code] = violation_counts.get(code, 0) + 1

    ranked = sorted(
        (item for item in entries if item.valid),
        key=lambda item: (-item.actual_vram_bytes, item.path),
    )
    top_offenders = [
        {
            "path": item.path,
            "format_name": item.format_name,
            "width": item.width,
            "height": item.height,
            "mip_count": item.mip_count,
            "actual_vram_bytes": item.actual_vram_bytes,
            "violations": list(item.violations),
        }
        for item in ranked[: max(0, top_n)]
    ]
    return AuditReport(
        total_files=len(entries),
        valid_files=valid_files,
        violation_files=violation_files,
        passed=violation_files == 0,
        total_vram_bytes=total_vram,
        total_full_mip_vram_bytes=total_full_vram,
        violation_counts=violation_counts,
        top_offenders=top_offenders,
        entries=[asdict(item) for item in entries],
    )


def audit_targets(
    targets: Iterable[Path],
    thresholds: BudgetThresholds | None = None,
    top_n: int = 10,
) -> AuditReport:
    files = discover_dds_files(targets)
    entries = [audit_dds_file(item, thresholds) for item in files]
    return build_audit_report(entries, top_n=top_n)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="零依赖离线 DDS 二进制头精析与显存红线审计器")
    parser.add_argument("targets", nargs="*", default=["."], help="待扫描目录或 DDS 文件路径")
    parser.add_argument("--top-n", type=int, default=10, help="Top-N 显存罪魁输出条数")
    parser.add_argument("--uncompressed-max-dim", type=int, default=1024, help="未压缩贴图尺寸红线")
    parser.add_argument(
        "--uncompressed-max-vram-mb", type=float, default=4.0, help="未压缩单张显存红线（MiB）"
    )
    parser.add_argument("--json-out", type=Path, default=None, help="可选 JSON 报告输出路径")
    parser.add_argument("--no-fail", action="store_true", help="存在违规时仍返回 0")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    thresholds = BudgetThresholds(
        uncompressed_max_dim=args.uncompressed_max_dim,
        uncompressed_max_vram_bytes=int(args.uncompressed_max_vram_mb * 1024 * 1024),
    )
    report = audit_targets([Path(item) for item in args.targets], thresholds=thresholds, top_n=args.top_n)
    payload = json.dumps(asdict(report), ensure_ascii=False, indent=2)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    if not report.passed and not args.no_fail:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
