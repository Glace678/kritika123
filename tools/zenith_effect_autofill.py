"""【模块职责】扫描副本配置中引用的缺失 .effectInfo 特效，在独立输出目录生成无破坏性安全兜底清单。
【上游入口与下游输出】只读扫描 Resource/Common/Database/Stage 与 Resource/AppleMain/Effect，写入 JSON 与补全清单。
【线程模型与不变量】单进程纯只读扫描；严禁修改原版 Resource 目录下的任何文件。
【安全修改指南（供人类与轻量 AI 阅读）】仅做缺失特效补位清单生成，禁止注入脚本逻辑或覆盖官方原件。
"""
import argparse
import json
import re
from pathlib import Path

EFFECT_REF_RE = re.compile(r"([A-Za-z0-9_./\\-]+\.effectInfo)", re.IGNORECASE)
SAFE_FALLBACK_EFFECT = "Effect/Common/Zenith_SafeFallback_Aura.effectInfo"


def scan_missing_effects(resource_root: Path) -> dict:
    effect_root = resource_root / "AppleMain" / "Effect"
    stage_root = resource_root / "Common" / "Database" / "Stage"
    existing = set()
    if effect_root.is_dir():
        for p in effect_root.rglob("*"):
            if p.is_file():
                low = p.name.lower()
                if low.endswith(".effectinfo") or low.endswith(".xml"):
                    existing.add(low)

    missing_map = {}
    scanned_stages = 0
    if stage_root.is_dir():
        for xml_path in sorted(stage_root.rglob("*.xml")):
            scanned_stages += 1
            text = xml_path.read_bytes().decode("latin-1", errors="ignore")
            for match in EFFECT_REF_RE.finditer(text):
                ref = match.group(1).replace("\\", "/")
                base = ref.rsplit("/", 1)[-1].lower()
                if base not in existing and ref not in missing_map:
                    missing_map[ref] = {
                        "stage": xml_path.name,
                        "missing_ref": ref,
                        "fallback_effect": SAFE_FALLBACK_EFFECT,
                        "preset": "zenith_ambient_shimmer_v1",
                    }
    return {
        "schema": "zenith-effect-autofill-v1",
        "resource_root": str(resource_root),
        "scanned_stages": scanned_stages,
        "indexed_effects": len(existing),
        "missing_count": len(missing_map),
        "bindings": list(missing_map.values()),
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
