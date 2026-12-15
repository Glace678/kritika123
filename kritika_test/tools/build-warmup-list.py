#!/usr/bin/env python3
# 【模块职责】为 Launcher FileCacheWarmer 生成优先级预热文件清单。
# 【上游入口与下游输出】只读扫描指定 Resource，按优先桶写 p9_warmup_paths.txt。
# 【线程模型与不变量】不预读实际文件内容；条数和估计容量由显式上限控制。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整优先桶后使用合成目录核对排序、行数与容量上限。
r"""Generate p9_warmup_paths.txt for KritikaLauncher FileCacheWarmer.

Scans ..\Resource read-only and ranks hot runtime assets (.dds, .exportedmap,
.mesh, .modelinfo) into kritika_test\p9_warmup_paths.txt so Windows Standby
Page Cache pre-warms combat effects, town/starter maps, and UI textures during
local server boot (reducing first-encounter 0.1% Low page-fault hitches).
"""

import argparse
import json
import re
from pathlib import Path

VALID_REL = re.compile(r"^[\w /.-]{1,224}\.(?:dds|mesh|exportedmap|modelinfo)$", re.IGNORECASE)


def priority_bucket(rel_low: str, size: int):
    # Lower tuple sorts earlier (warmed first within FileCacheWarmer's budgetMiB).
    if rel_low.startswith("applemain/damage") or rel_low.startswith("applemain/ui2/"):
        return (0, -size)
    if "effect" in rel_low and rel_low.endswith(".dds"):
        return (1, -size)
    if rel_low.endswith(".exportedmap"):
        if any(k in rel_low for k in ("town", "village", "hub", "ep01", "ep02", "rg01", "rg02")):
            return (2, -size)
        return (4, -size)
    if rel_low.startswith("applemain/textures/") and rel_low.endswith(".dds"):
        return (3, -size)
    if rel_low.startswith("applemain/model/") and rel_low.endswith((".mesh", ".modelinfo")):
        return (5, -size)
    return (6, -size)


def build_list(resource_root: Path, out_file: Path, max_entries: int, max_total_mib: int) -> dict:
    if not resource_root.is_dir():
        raise SystemExit(f"Resource directory not found: {resource_root}")
    rows = []
    for p in resource_root.rglob("*"):
        if not p.is_file():
            continue
        suf = p.suffix.lower()
        if suf not in (".dds", ".mesh", ".exportedmap", ".modelinfo"):
            continue
        rel = p.relative_to(resource_root).as_posix()
        if ".." in rel or rel.startswith("/") or not VALID_REL.match(rel):
            continue
        sz = p.stat().st_size
        if sz <= 0 or sz > 40 * 1024 * 1024:
            continue
        rows.append((priority_bucket(rel.lower(), sz), sz, rel))

    rows.sort(key=lambda r: (r[0], r[2]))
    selected = []
    total_bytes = 0
    budget = max_total_mib * 1024 * 1024
    for _, sz, rel in rows:
        if len(selected) >= max_entries or total_bytes + sz > budget:
            if len(selected) >= max_entries:
                break
            continue
        selected.append(rel)
        total_bytes += sz

    out_file.write_text("\n".join(selected) + ("\n" if selected else ""), encoding="utf-8", newline="\n")
    return {
        "out": str(out_file),
        "scanned_candidates": len(rows),
        "selected_files": len(selected),
        "selected_mib": round(total_bytes / (1024 * 1024), 2),
    }


def main() -> int:
    default_client = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resource", type=Path, default=default_client.parent / "Resource")
    ap.add_argument("--out", type=Path, default=default_client / "p9_warmup_paths.txt")
    ap.add_argument("--max-entries", type=int, default=2500)
    ap.add_argument("--max-total-mib", type=int, default=512)
    args = ap.parse_args()
    info = build_list(args.resource.resolve(), args.out.resolve(), args.max_entries, args.max_total_mib)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
