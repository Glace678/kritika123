"""【模块职责】只在新建或本期专属标记的隔离工作副本里放置自有着色器，不覆盖真正游戏目录。
【上游入口与下游输出】配套离线 ZIP、明确目标与独立冷备目录；成功返回冷备流水号及逐文件摘要。
【线程模型与不变量】校验包内清单、固定白名单与路径；共用文件事务锁，保留修改后的文件，绝不强制回滚。
【安全修改指南】不扩展到 EXE、驱动、认证、原版资产或启动器；发布包不含玩家账户、旧安装脚本或商业客户端。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

MARKER = "P18_ISOLATED_TARGET.json"
MARK = {"kind": "Phase18 isolated authored shader target", "version": 1}
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "support"))
from common import p18_files as files
from common import p18_shaders as shaders


def user_home():
    return (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        / "KritikaPhase18"
    )


def absolute(path):
    x = Path(path).absolute()
    if any(files.linklike(p) for p in (x, *x.parents)):
        raise ValueError("目标路径含重定向或符号链接")
    return x.resolve()


def checked_package():
    data = json.loads((BASE / "P18_RELEASE.json").read_text(encoding="utf-8"))
    folder = (BASE / "authored-shaders").resolve(strict=True)
    path = folder / shaders.INDEX
    if data.get("kind") != "P18-owned-shaders-only" or files.digest(path) != data.get(
        "asset_manifest_sha256"
    ):
        raise ValueError("自有数据包摘要不同")
    table = json.loads(path.read_text(encoding="utf-8"))
    if table.get("kind") != "authored-shader-outputs":
        raise ValueError("只接受独立着色器")
    rows = shaders.validated_assets(folder, table)
    if len(rows) != data["asset_count"] or not rows:
        raise ValueError("着色器数量不符")
    return rows


def empty_or_owned(target):
    if not target.exists():
        return False
    if not target.is_dir():
        raise ValueError("不是可用的独立目录")
    mark = target / MARKER
    if mark.is_file() and not files.linklike(mark):
        if (
            mark.stat().st_size < 1000
            and json.loads(mark.read_text(encoding="utf-8")) == MARK
        ):
            if (
                not files.linklike(target / "kritika_test")
                and (target / "kritika_test").is_dir()
            ):
                return True
    if next(target.iterdir(), None) is not None:
        raise ValueError("拒绝非空且未标记的目录；请勿选择真正的游戏目录")
    return False


def fresh(target):
    target.mkdir(parents=True, exist_ok=True)
    if next(target.iterdir(), None) is not None:
        raise ValueError("目标创建期间发生变化")
    with (target / MARKER).open("x", encoding="utf-8") as f:
        json.dump(MARK, f)
    (target / "kritika_test").mkdir()


def pointer(backup, target):
    identity = hashlib.sha256(os.fsencode(os.path.normcase(str(target)))).hexdigest()
    return backup / ("P18_LATEST_" + identity + ".json")


def latest(backup, target):
    p = pointer(backup, target)
    if files.linklike(p) or p.stat().st_size > 400:
        raise ValueError("不可信的本地回执")
    name = json.loads(p.read_text(encoding="utf-8"))["folder"]
    if not re.fullmatch(r"p18_\d{8}_\d{6}_[0-9a-f]{8}", name):
        raise ValueError("冷备名称不符")
    folder = absolute(backup / name)
    if folder.parent != backup:
        raise ValueError("冷备不在此工作区")
    state = folder / "P18_RESTORE.json"
    if files.linklike(state) or state.stat().st_size > 256 * 1024:
        raise ValueError("非法冷备流水")
    data = json.loads(state.read_text(encoding="utf-8"))
    regex = r"kritika_test/p18_assets/shaders/[A-Za-z0-9_-]+\.(?:spv|dxil|msl)"
    if not 1 <= len(data["files"]) <= 96 or not all(
        re.fullmatch(regex, r["path"]) for r in data["files"]
    ):
        raise ValueError("冷备含非着色器项目")
    return folder


def save_latest(backups, target, folder):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=backups, delete=False
    ) as f:
        json.dump({"folder": Path(folder).name}, f)
        tmp = Path(f.name)
    try:
        os.replace(tmp, pointer(backups, target))
    finally:
        tmp.unlink(missing_ok=True)


def run(a):
    target, backups = absolute(a.target), absolute(a.backups)
    if target.is_relative_to(backups) or backups.is_relative_to(target):
        raise ValueError("目标和冷备必须分开")
    ready = empty_or_owned(target)
    if a.mode == "rollback":
        if not ready:
            raise ValueError("这不是安装过的隔离目标")
        return files.rollback(target, latest(backups, target), a.apply)
    sources = checked_package()
    if not a.apply:
        return {
            "mode": "preview",
            "isolated_target": str(target),
            "files": len(sources),
            "writes": 0,
        }
    if not ready:
        fresh(target)
    result = files.install(target, backups, sources, True)
    save_latest(backups, target, result["backup"])
    return {
        "mode": "installed",
        "files": len(sources),
        "backup": result["backup"],
        "game_launched": False,
    }


def main():
    p = argparse.ArgumentParser(description="独立数据演示；不修改已安装的疾风之刃。")
    p.add_argument("mode", choices=("install", "rollback"))
    p.add_argument("--target", type=Path, default=user_home() / "isolated-target")
    p.add_argument("--backups", type=Path, default=user_home() / "cold-backups")
    p.add_argument("--apply", action="store_true")
    try:
        print(json.dumps(run(p.parse_args()), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as e:
        print("Phase18: " + str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
