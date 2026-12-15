#!/usr/bin/env python3
# 【模块职责】为 Eco 等档位生成跳过顶层 mip 的可逆 DDS 覆盖。
# 【上游入口与下游输出】读取 AppleMain 候选 DDS，写到独立覆盖目录及摘要，供 Launcher 挂载。
# 【线程模型与不变量】不重编码不改原件；UI、字体及伤害数字不应进入下采样候选。
# 【安全修改指南（供人类与轻量 AI 阅读）】改 DDS 布局或筛选规则先用合成 DDS 验证摘要与跳 mip 骨架。
r"""Build a 100% reversible Eco VRAM DDS overlay (1-level zero-reencode mip drop).

Reads ..\Resource\AppleMain strictly read-only and writes dropped-mip copies to
kritika_test\fast_overlay_eco_vram\ so KritikaLauncher.exe can mount it as
<path_8> on Eco/Ultrabook/Legacy profiles (-75% VRAM & upload bandwidth on
oversized 3D/effect/map textures while keeping UI/Fonts/Damage numbers untouched).
"""

import argparse
import hashlib
import json
import shutil
import struct
from pathlib import Path

BC = {
    b"DXT1": 8,
    b"DXT2": 16,
    b"DXT3": 16,
    b"DXT4": 16,
    b"DXT5": 16,
    b"ATI1": 8,
    b"ATI2": 16,
    b"BC4S": 8,
    b"BC4U": 8,
    b"BC5S": 16,
    b"BC5U": 16,
}
DXGI = {x: 8 if x in (70, 71, 72, 79, 80, 81) else 16 for x in (*range(70, 85), *range(94, 100))}
EXCLUDED_PREFIXES = ("ui2/", "fonts/", "guidebook/")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect_dds(b: bytes):
    def u(off: int) -> int:
        return struct.unpack_from("<I", b, off)[0]

    if len(b) < 128 or b[:4] != b"DDS " or u(4) != 124 or u(76) != 32:
        raise ValueError("bad_header")
    h, w, mips = u(12), u(16), u(28)
    if (u(8) & 0x21007) != 0x21007 or not (u(108) & 0x1000):
        raise ValueError("incomplete_flags")
    if u(24) > 1 or u(112) != 0:
        raise ValueError("cube_or_volume")
    if not (1 <= h <= 16384 and 1 <= w <= 16384 and 2 <= mips <= max(h, w).bit_length()):
        raise ValueError("invalid_mip_count")
    mode = b[84:88]
    stride = 0
    block = 0
    start = 128
    if u(80) & 4:
        if mode == b"DX10":
            if len(b) < 148 or u(132) != 3 or (u(136) & 4) != 0 or u(140) != 1:
                raise ValueError("not_dx10_2d")
            block = DXGI.get(u(128), 0)
            start = 148
        else:
            block = BC.get(mode, 0)
        if block <= 0:
            raise ValueError("unknown_bc")
    elif u(80) & 0x40:
        if u(88) != 32:
            raise ValueError("unsupported_rgb")
        stride = 4
    else:
        raise ValueError("unsupported_format")

    levels = []
    for i in range(mips):
        x, y = max(1, w >> i), max(1, h >> i)
        row = ((x + 3) // 4) * block if block else x * stride
        size = row * ((y + 3) // 4 if block else y)
        levels.append((x, y, size, size if block else row))
    if start + sum(lv[2] for lv in levels) != len(b):
        raise ValueError("noncanonical_chain")
    if u(20) != levels[0][3]:
        raise ValueError("noncanonical_pitch")
    return start, levels


def drop_one_mip(b: bytes) -> bytes:
    start, levels = inspect_dds(b)
    if len(levels) <= 2:
        raise ValueError("too_few_mips")
    cut = start + levels[0][2]
    out = bytearray(b[:start])
    width, height, _, pitch = levels[1]
    struct.pack_into("<III", out, 12, height, width, pitch)
    struct.pack_into("<I", out, 28, len(levels) - 1)
    data = bytes(out) + b[cut:]
    if inspect_dds(data)[1] != levels[1:]:
        raise ValueError("output_validation_failed")
    if b[:cut] + data[start:] != b:
        raise ValueError("reversibility_failed")
    return data


def is_excluded(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if any(low.startswith(p) for p in EXCLUDED_PREFIXES):
        return True
    name = low.rsplit("/", 1)[-1]
    if name.startswith("damage") or "font" in name:
        return True
    return False


def collect_dds_candidates(apple_main, min_bytes):
    candidates = []
    scanned = 0
    for p in apple_main.rglob("*"):
        if not p.is_file() or p.suffix.lower() != ".dds":
            continue
        scanned += 1
        rel = p.relative_to(apple_main).as_posix()
        if is_excluded(rel):
            continue
        sz = p.stat().st_size
        if sz >= min_bytes:
            candidates.append((-sz, rel, p))
    return candidates, scanned


def write_eco_mip_overlays(out_dir, candidates, max_files):
    written = []
    skipped = {}
    before_total = 0
    after_total = 0

    for _, rel, src in candidates[:max_files]:
        raw = src.read_bytes()
        try:
            dropped = drop_one_mip(raw)
        except ValueError as ex:
            key = str(ex)
            skipped[key] = skipped.get(key, 0) + 1
            continue
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(dropped)
        before_total += len(raw)
        after_total += len(dropped)
        written.append(
            {
                "path": rel,
                "orig_bytes": len(raw),
                "eco_bytes": len(dropped),
                "orig_sha256": sha256_bytes(raw),
                "eco_sha256": sha256_bytes(dropped),
            }
        )
    return written, skipped, before_total, after_total


def build(apple_main: Path, out_dir: Path, min_bytes: int, max_files: int) -> dict:
    if not apple_main.is_dir():
        raise SystemExit(f"AppleMain directory not found: {apple_main}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    candidates, scanned = collect_dds_candidates(apple_main, min_bytes)
    candidates.sort()
    written, skipped, before_total, after_total = write_eco_mip_overlays(out_dir, candidates, max_files)
    saving_pct = round((1.0 - after_total / before_total) * 100.0, 2) if before_total else 0.0
    manifest = {
        "schema": "kritika.eco_vram_overlay.v1",
        "source_root": str(apple_main),
        "min_bytes": min_bytes,
        "scanned_dds": scanned,
        "candidate_non_ui_dds": len(candidates),
        "overlay_files": len(written),
        "before_bytes": before_total,
        "after_bytes": after_total,
        "saved_bytes": before_total - after_total,
        "saving_pct": saving_pct,
        "skipped_reasons": skipped,
        "files": written,
    }
    (out_dir / "eco_vram.manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    default_client = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--resource-applemain", type=Path, default=default_client.parent / "Resource" / "AppleMain"
    )
    ap.add_argument("--out", type=Path, default=default_client / "fast_overlay_eco_vram")
    ap.add_argument(
        "--tier",
        choices=("standard", "ultra-eco"),
        default="standard",
        help="standard (>=512 KiB, 1080p crisp) or ultra-eco (>=256 KiB, max VRAM savings for 512MB-1GB GPUs)",
    )
    ap.add_argument("--min-bytes", type=int, default=0, help="Override minimum source DDS size in bytes")
    ap.add_argument("--max-files", type=int, default=6000)
    ap.add_argument("--clean", action="store_true", help="Remove fast_overlay_eco_vram cleanly")
    args = ap.parse_args()

    if args.clean:
        if args.out.exists():
            shutil.rmtree(args.out)
            print(f"REMOVED {args.out}")
        else:
            print(f"ALREADY_CLEAN {args.out}")
        return 0

    if args.min_bytes > 0:
        min_bytes = args.min_bytes
    else:
        if args.tier == "ultra-eco":
            min_bytes = 262144
        else:
            min_bytes = 524288
    m = build(args.resource_applemain.resolve(), args.out.resolve(), min_bytes, args.max_files)
    summary = {k: v for k, v in m.items() if k != "files"}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
