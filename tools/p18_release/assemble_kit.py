"""【模块职责】打包隔离的 P18 玩家资料包、着色器安装与可选的本项目演示。
【上游入口与下游输出】固定 PSF 便携包、新烘焙资产、明确列名的可选自有媒体与文档；输出新目录和 ZIP。
【线程模型与不变量】逐项 SHA-256 并全包解压流验证；不递归遍历玩家目录，不输出商业原件或账户。
【安全修改指南】只把已获准分发的自有产物加入白名单；冷备在玩家本机创建，不分发任何人的冷备字节。
"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PY_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-win32.zip"
PY_SHA = "f1543601436a99754e06c366269424551fe78fd204a17d08b159ff6e64ac0128"


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cp(src, dst):
    if src.is_symlink() or not src.is_file():
        raise ValueError("打包源必须为普通文件")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def runtime(source, dest):
    if digest(source) != PY_SHA:
        raise ValueError("Windows Python 与 PSF 公布的 SHA256 不符")
    dest.mkdir()
    with ZipFile(source) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or "python.exe" not in names:
            raise ValueError("运行时结构不同")
        for n in names:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", n) or n in (".", ".."):
                raise ValueError("非扁平官方包")
            (dest / n).write_bytes(z.read(n))
    if not any("license" in n.lower() for n in names):
        raise ValueError("缺少运行时许可证")


def only_shaders(src, dst):
    index = src / "P18_ASSETS.json"
    data = json.loads(index.read_text())
    if (
        data["format"] != "KRITIKA-P18-ASSETS-1"
        or data["kind"] != "authored-shader-outputs"
    ):
        raise ValueError("只打包项目着色器")
    keys = set()
    for row in data["files"]:
        rel = row["path"]
        f = src / rel
        if (
            not re.fullmatch(r"shaders/[a-z0-9-]+\.(?:dxil|msl|spv)", rel)
            or rel in keys
        ):
            raise ValueError("着色器条目非法")
        if digest(f) != row["sha256"] or f.stat().st_size != row["bytes"]:
            raise ValueError("交叉编译产物变更")
        keys.add(rel)
        cp(f, dst / rel)
    cp(index, dst / index.name)
    return {
        "kind": "P18-owned-shaders-only",
        "asset_count": len(keys),
        "asset_manifest_sha256": digest(index),
        "runtime_package_sha256": PY_SHA,
        "runtime_source": PY_URL,
    }


def script(mode):
    msg = "安装" if mode == "install" else "还原"
    return "\r\n".join(
        [
            "@echo off",
            "setlocal",
            "chcp 65001 >nul",
            "echo 仅" + msg + "独立工作副本，不会更改已安装的游戏。",
            '"%~dp0runtime\\python.exe" -I "%~dp0phase18_delivery.py" '
            + mode
            + " --apply",
            "set P18_EXIT=%ERRORLEVEL%",
            "echo.",
            "pause",
            "exit /b %P18_EXIT%",
            "",
        ]
    )


def support(dest):
    for n in ("__init__.py", "p18_files.py", "p18_shaders.py"):
        cp(ROOT / "tools/common" / n, dest / "support/common" / n)
    cp(HERE / "isolated_installer.py", dest / "phase18_delivery.py")
    for name, mode in [
        ("一键安装Phase18.cmd", "install"),
        ("一键还原原版.cmd", "rollback"),
    ]:
        (dest / name).write_bytes(script(mode).encode("utf-8"))


def extras(args, dest):
    choices = [
        (args.camera, "体验/双展品摄影台.html"),
        (args.apk, "体验/P18独立触控练习.apk"),
        (args.movie, "体验/独立道场高光4K.mp4"),
        (args.audio, "体验/自建声学试听.wav"),
        (args.report, "docs/PHASE18_FINAL_DELIVERY_REPORT.md"),
        (args.matrix, "docs/PHASE18_ACCEPTANCE_MATRIX.md"),
        (args.devices, "docs/PHASE18_DEVICE_EVIDENCE.md"),
        (args.receipts, "docs/PHASE18_CHECKPOINT_LEDGER.md"),
    ]
    for src, rel in choices:
        if src:
            cp(src, dest / rel)
    cp(HERE / "README_CN.md", dest / "请先阅读.md")


def inventory(dest):
    return {
        p.relative_to(dest).as_posix(): {"bytes": p.stat().st_size, "sha256": digest(p)}
        for p in sorted(dest.rglob("*"))
        if p.is_file()
    }


def require_fresh_paths(directory, output):
    if any(path.exists() or path.is_symlink() for path in (directory, output)):
        raise ValueError("打包必须使用两个新路径")
    folder, archive = directory.resolve(), output.resolve()
    # ZIP cannot be inside its own input tree, and a file cannot be a parent directory.
    if folder.is_relative_to(archive) or archive.is_relative_to(folder):
        raise ValueError("目录与 ZIP 路径不得重叠")


def write_verified_zip(dest, output, entries, manifest):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for file in sorted(dest.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(dest).as_posix())
    with ZipFile(output) as archive:
        expected = set(entries) | {"SHA256SUMS.json"}
        if len(archive.namelist()) != len(expected) or set(archive.namelist()) != expected:
            raise RuntimeError("ZIP 清单不一致")
        if archive.read("SHA256SUMS.json") != manifest:
            raise RuntimeError("ZIP 校验清单字节不符")
        for name, row in entries.items():
            require_zip_member(archive, name, row["sha256"])


def require_zip_member(archive, name, expected):
    with archive.open(name) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise RuntimeError("实际 ZIP 字节不符：" + name)


def package(args):
    dest = args.directory
    require_fresh_paths(dest, args.output)
    dest.mkdir(parents=True)
    runtime(args.python, dest / "runtime")
    support(dest)
    extras(args, dest)
    data = only_shaders(args.shaders, dest / "authored-shaders")
    (dest / "P18_RELEASE.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    entries = inventory(dest)
    manifest = dest / "SHA256SUMS.json"
    manifest.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_verified_zip(dest, args.output, entries, manifest.read_bytes())
    return {
        "files_including_index": len(entries) + 1,
        "bytes": args.output.stat().st_size,
        "sha256": digest(args.output),
        **data,
    }

def main():
    p = argparse.ArgumentParser()
    for k in ("python", "directory", "output", "shaders"):
        p.add_argument("--" + k, type=Path, required=True)
    for k in (
        "camera",
        "apk",
        "movie",
        "audio",
        "report",
        "matrix",
        "devices",
        "receipts",
    ):
        p.add_argument("--" + k, type=Path)
    print(json.dumps(package(p.parse_args()), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
