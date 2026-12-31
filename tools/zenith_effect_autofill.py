"""【模块职责】扫描副本配置中引用的缺失 .effectInfo 特效，在独立输出目录生成无破坏性安全兜底清单。
【上游入口与下游输出】只读扫描 Resource/Common/Database/Stage 与 Resource/AppleMain/Effect，写入 JSON 与补全清单。
【线程模型与不变量】单进程纯只读扫描；严禁修改原版 Resource 目录下的任何文件。
【安全修改指南（供人类与轻量 AI 阅读）】仅做缺失特效补位清单生成，禁止注入脚本逻辑或覆盖官方原件。
"""
import argparse
import json
import os
from pathlib import Path
from xml.etree import ElementTree as ET

SAFE_FALLBACK_EFFECT = "Effect/Common/Zenith_SafeFallback_Aura.effectInfo"


def effect_key(reference):
    value = reference.replace("\\", "/").removeprefix("/")
    if value.casefold().startswith("applemain/"):
        value = value[len("AppleMain/"):]
    if not value.casefold().startswith("effect/"):
        return None
    relative = value[len("Effect/"):]
    if any(part in ("", ".", "..") for part in relative.split("/")):
        return None
    return relative.casefold()


def effect_index(root):
    existing = set()
    for folder, _, names in os.walk(root):
        for name in names:
            path = Path(folder) / name
            if path.suffix.casefold() == ".effectinfo" and not path.is_symlink():
                existing.add(path.relative_to(root).as_posix().casefold())
    return existing


def stage_effects(path):
    # ElementTree respects the authored UTF-8/UTF-16 encoding and skips comments.
    for node in ET.parse(path).iter():
        reference = node.get("value", "")
        if node.get("type") == "resource" and reference.casefold().endswith(".effectinfo"):
            yield reference.replace("\\", "/")


def missing_effects(stages, existing):
    missing = {}
    for path in stages:
        for reference in stage_effects(path):
            key = effect_key(reference)
            if key in existing or reference in missing:
                continue
            missing[reference] = {
                "stage": path.name,
                "missing_ref": reference,
                "fallback_effect": SAFE_FALLBACK_EFFECT,
                "preset": "zenith_ambient_shimmer_v1",
                "reason": "unrecognized_effect_path" if key is None else "not_in_loose_effect_index",
            }
    return missing


def scan_missing_effects(resource_root: Path) -> dict:
    effect_root = resource_root / "AppleMain" / "Effect"
    stage_root = resource_root / "Common" / "Database" / "Stage"
    existing = effect_index(effect_root)
    stages = sorted(stage_root.rglob("*.xml"), key=lambda path: path.relative_to(stage_root).as_posix())
    missing = missing_effects(stages, existing)
    return {
        "schema": "zenith-effect-autofill-v1",
        "scope": "loose XML declarations and on-disk effect paths only; packed assets not resolved",
        "resource_root": str(resource_root),
        "scanned_stages": len(stages),
        "indexed_effects": len(existing),
        "fallback_available": effect_key(SAFE_FALLBACK_EFFECT) in existing,
        "missing_count": len(missing),
        "bindings": list(missing.values()),
    }

def write_overlay_manifest(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = out_dir / "zenith_effect_autofill_manifest.json"
    manifest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Non-destructive missing .effectInfo scanner")
    parser.add_argument("--resource-root", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    report = scan_missing_effects(args.resource_root)
    manifest = write_overlay_manifest(report, args.out_dir)
    print(json.dumps({"manifest": str(manifest), "scanned_stages": report["scanned_stages"],
                      "indexed_effects": report["indexed_effects"], "missing_count": report["missing_count"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
