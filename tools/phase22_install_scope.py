"""【职责】Windows 独立演练目录内以整目录交付/撤回自有 WinForms 设置启动器。
【上下游】install-p22-launcher.cmd / restore-p22-launcher.cmd；只接受显式标记的隔离根。
【不变量】预览不写；从不替换既有目录、玩家设置、原版程序；改动内容不得被回滚覆盖。
【复核】独立校验固定的两个成员、带外清单、安装后 UI 和回滚前后整树字节。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

FILES = ("KritikaLauncher.exe", "画面设置.cmd")
MARKER = "P22-ISOLATED-MARKER"
MANIFEST = "launcher-manifest.json"
DESTINATION = "KritikaSettingsTools"


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def plain(path, directory=False):
    if path.is_symlink() or not path.exists():
        raise ValueError("Missing or linked entry: " + path.name)
    attrs = getattr(path.lstat(), "st_file_attributes", 0)
    if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Not a plain local entry: " + path.name)
    ok = path.is_dir() if directory else path.is_file()
    if not ok:
        raise ValueError("Unexpected entry type: " + path.name)


def target(root):
    if os.name != "nt":
        raise ValueError("This rehearsal requires Windows local rename semantics")
    root = root.absolute()
    if root.name != "isolated_install_test":
        raise ValueError("Expected a dedicated isolated_install_test directory")
    for part in (root, *root.parents):
        plain(part, True)
    marker = root / MARKER
    plain(marker)
    if not re.fullmatch(
        r"Phase22 isolated launcher rehearsal [0-9a-f]{32}\n", marker.read_text(encoding="ascii")
    ):
        raise ValueError("Missing rehearsal authorization marker")
    return root


def verify(directory, expected_digest):
    plain(directory, True)
    if {p.name for p in directory.iterdir()} != set(FILES) | {MANIFEST}:
        raise ValueError("Package or installed tree has missing/extra members")
    for name in (*FILES, MANIFEST):
        plain(directory / name)
    if sha(directory / MANIFEST) != expected_digest:
        raise ValueError("Manifest changed")
    listing = json.loads((directory / MANIFEST).read_text(encoding="utf8"))
    if set(listing) != set(FILES):
        raise ValueError("Unexpected package member")
    for name in FILES:
        item = directory / name
        if listing[name] != {"bytes": item.stat().st_size, "sha256": sha(item)}:
            raise ValueError("Modified member; leaving it untouched: " + name)
    return listing


def install(root, digest, preview):
    source = root / "package"
    members = verify(source, digest)
    final = root / DESTINATION
    if final.exists() or final.is_symlink():
        raise ValueError("Destination already exists; no overwrite")
    if preview:
        return {"action": "preview", "writes": 0, "members": list(members)}
    # Work is below the selected root on the same volume. On Windows rename refuses an existing target.
    stage = Path(tempfile.mkdtemp(prefix=".p22-stage-", dir=root))
    for name in (*FILES, MANIFEST):
        shutil.copyfile(source / name, stage / name)
    verify(stage, digest)
    stage.rename(final)
    return {"action": "installed", "members": list(members)}


def rollback(root, digest):
    installed = root / DESTINATION
    verify(installed, digest)
    holding = root / (".p22-verified-rollback-" + uuid.uuid4().hex)
    installed.rename(holding)
    verify(holding, digest)
    for name in (*FILES, MANIFEST):
        (holding / name).unlink()
    holding.rmdir()
    return {"action": "restored", "members_removed": list(FILES)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("preview", "install", "restore"))
    p.add_argument("root", type=Path)
    p.add_argument("expected_manifest_sha256")
    args = p.parse_args()
    if not re.fullmatch("[0-9a-f]{64}", args.expected_manifest_sha256):
        p.error("Provide the independent authorized manifest digest")
    try:
        root = target(args.root)
        if args.action == "restore":
            result = rollback(root, args.expected_manifest_sha256)
        else:
            result = install(root, args.expected_manifest_sha256, args.action == "preview")
    except (OSError, ValueError) as error:
        p.exit(2, str(error) + "\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
