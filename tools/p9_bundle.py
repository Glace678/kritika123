"""【模块职责】离线自有资源差异打包；按内容摘要核对并提供可恢复的本地版本。
【上下游】编译器提交资源名和前后字节；调用者指定三个独立目录。
【不变量】逐批校验全部文件，重复应用/恢复不得额外改写；失败按实际完成顺序逆向回退。
【复核】不改商业可执行文件，不重建已修改资源的缺失原件。
"""

import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from p6_assets import key, digest, checked, exclusive, atomic_write, js

EXTS = {
    ".xml",
    ".fx",
    ".ascp",
    ".effectinfo",
    ".particleinfo2",
    ".decalinfo",
    ".camerashakeinfo",
    ".trailinfo",
    ".exportedmap",
    ".json",
    ".txt",
    ".alp",
    ".alph",
}


def safe(path):
    key(path)
    if Path(path).suffix.lower() not in EXTS:
        raise ValueError("unexpected overlay extension")
    if path.endswith((".alp", ".alph")) and Path(path).stem != "Shaders":
        raise ValueError("only Shaders pairs")
    return path


def stage(out, changes):
    out = Path(out).absolute()
    files = []
    for name, (old, new) in sorted(changes.items()):
        if old == new:
            continue
        safe(name)
        files.append(
            dict(
                path=name,
                before=digest(old) if old is not None else None,
                after=digest(new),
                bytes=len(new),
            )
        )
    if len({r["path"].casefold() for r in files}) != len(files):
        raise ValueError("case collision")
    manifest = js(dict(version=9, files=files))
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        if checked(out, "manifest.json").read_bytes() != manifest:
            raise ValueError("output differs; choose a new folder")
        for row in files:
            read_hash(checked(out, "files/" + row["path"]), row["after"])
        return files
    with TemporaryDirectory(dir=out.parent) as temp:
        path = Path(temp) / "bundle"
        for row in files:
            name = row["path"]
            atomic_write(checked(path, "files/" + name), changes[name][1])
        atomic_write(path / "manifest.json", manifest)
        path.rename(out)
    return files


def read_hash(path, expected):
    if expected is None:
        if path.exists():
            raise ValueError("would overwrite a local file: " + str(path))
        return None
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError("SHA-256 mismatch: " + str(path))
    return data


def create_rollback_point(root, backup, restore, rows, raw):
    if backup.exists():
        if checked(backup, "manifest.json").read_bytes() != raw:
            raise ValueError("different rollback point")
        return
    if restore:
        raise ValueError("no backup")
    with TemporaryDirectory(dir=backup.parent) as temp:
        base = Path(temp) / "point"
        for row in rows:
            path = row["path"]
            original = read_hash(checked(root, path), row["before"])
            if original is not None:
                atomic_write(checked(base, "files/" + path), original)
        atomic_write(base / "manifest.json", raw)
        base.rename(backup)


def transfer_plan(root, pack, backup, rows, restore):
    plan = []
    for row in rows:
        name = row["path"]
        original, patched = checked(backup, "files/" + name), checked(pack, "files/" + name)
        a, b = row["before"], row["after"]
        read_hash(original, a)
        read_hash(patched, b)
        if restore:
            a, b, original, patched = b, a, patched, original
        dst = checked(root, name)
        if (digest(dst.read_bytes()) if dst.exists() else None) == b:
            continue
        read_hash(dst, a)
        plan.append((dst, original, a, patched, b))
    return plan


def process_transfer_plan(plan):
    changed = []
    try:
        for dst, old, a, new, b in plan:
            read_hash(dst, a)
            if b is None:
                dst.unlink()
            else:
                atomic_write(dst, read_hash(new, b))
            changed.append((dst, old, a, b))
    except BaseException:
        for dst, old, a, b in reversed(changed):
            read_hash(dst, b)
            if a is None:
                dst.unlink()
            else:
                atomic_write(dst, read_hash(old, a))
        raise
    return len(changed)


def transfer(root, pack, backup, restore=False):
    root = Path(root).resolve(strict=True)
    pack = Path(pack).resolve(strict=True)
    backup = Path(backup).absolute()
    if backup.resolve() != backup or any(
        x == y or x in y.parents or y in x.parents
        for x, y in ((pack, root), (root, backup), (pack, backup))
    ):
        raise ValueError("use three independent paths")
    raw = checked(pack, "manifest.json").read_bytes()
    spec = json.loads(raw)
    rows = spec["files"]
    if spec["version"] != 9 or len({safe(f["path"]).lower() for f in rows}) != len(rows):
        raise ValueError("bad manifest")
    backup.parent.mkdir(parents=True, exist_ok=True)
    with exclusive(backup.parent / (backup.name + ".lock")):
        create_rollback_point(root, backup, restore, rows, raw)
        plan = transfer_plan(root, pack, backup, rows, restore)
        return process_transfer_plan(plan)


def exercise(root, pack, backup):
    counts = [transfer(root, pack, backup, undo) for undo in (False, False, True, True)]
    assert counts[0] == counts[2] and counts[1] == counts[3] == 0
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["apply", "rollback", "exercise"])
    for name in ("resource", "bundle", "backup"):
        parser.add_argument(name, type=Path)
    opts = parser.parse_args()
    args = opts.resource, opts.bundle, opts.backup
    print(exercise(*args) if opts.action == "exercise" else transfer(*args, opts.action == "rollback"))
