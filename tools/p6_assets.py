# 【模块职责】处理自有散装视觉输入及可恢复的素材覆盖包。
# 【上下游】通过导出包、清单和备份交换自有文件；失败时不覆盖之后的本地修改。
# 【不变量】只改清单内明确资源，原始与目标内容均按 SHA 校验。
# 【复核】普通构建/应用/还原、写入故障和用户后来编辑保留测试。
"""Bounded input views and reversible source-only overlays (no protected-index decoding)."""

from contextlib import contextmanager
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import zipfile

from combat_feel_install import atomic_write, checked

MAX = 32 << 20


def digest(b):
    return sha256(b).hexdigest()


def js(x):
    return (json.dumps(x, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def key(s):
    if not isinstance(s, str) or not s or "\\" in s or ":" in s or "\0" in s or s.startswith("/"):
        raise ValueError("invalid inventory path")
    if any(p in (".", "..", "") or p.rstrip(" .") != p for p in s.split("/")):
        raise ValueError("noncanonical inventory path")
    return s


class Source:
    def scan_loose(self, add):
        for root, dirs, names in os.walk(self.path, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(root) / d).is_symlink())
            for n in sorted(names):
                p = Path(root) / n
                if not p.is_symlink() and p.is_file():
                    add(p.relative_to(self.path).as_posix(), p)

    def scan_zip(self, add):
        self.zip = zipfile.ZipFile(self.path)
        for i in self.zip.infolist():
            if i.is_dir():
                continue
            key(i.filename)
            if i.flag_bits & 1 or (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("unsupported ZIP member")
            add(i.filename, i)
        self.meta["format"] = "zip"

    def scan_plain_archive_index(self, add):
        spec = importlib.util.spec_from_file_location(
            "p6_gkpa", Path(__file__).with_name("inspect-alp-archive.py")
        )
        g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(g)
        idx = self.path.with_suffix(".alph")
        data = self.path.with_suffix(".alp")
        if idx.stat().st_size > g.MAX_INDEX:
            raise ValueError("index too large")
        with data.open("rb") as f:
            result = g.index_info(idx.read_bytes(), f.read(10), data.stat().st_size, limit=g.MAX_RECORDS)
        self.meta = {
            "format": "gkpa",
            "mode": result["mode"],
            "records": result["records"],
            "opaque": not result["mode"].startswith("plain"),
        }
        self.index = data
        if not self.meta["opaque"]:
            for row in result["entries"]:
                if row["kind"] == "file":
                    add(row["label"], row)

    def __init__(self, path, include):
        self.path = Path(path).resolve(strict=True)
        self.items = {}
        self.zip = None
        self.index = None
        self.meta = {"format": "loose", "opaque": False}

        def add(name, target):
            logical = key(name)
            if logical.casefold().startswith("resource/"):
                logical = key(logical[9:])
            if include(logical):
                k = logical.casefold()
                if k in self.items:
                    raise ValueError("case collision: " + logical)
                self.items[k] = (logical, target)

        if self.path.is_dir():
            self.scan_loose(add)
        elif self.path.suffix.lower() == ".zip":
            self.scan_zip(add)
        elif self.path.suffix.lower() in (".alp", ".alph"):
            self.scan_plain_archive_index(add)
        else:
            raise ValueError("expected loose directory, ZIP, or stock archive pair")

    def close(self):
        if self.zip:
            self.zip.close()

    def read(self, name):
        name, obj = self.items[key(name).casefold()]
        if isinstance(obj, Path):
            if obj.stat().st_size > MAX:
                raise ValueError("loose input too large")
            return obj.read_bytes()
        if self.zip:
            if obj.file_size > MAX or obj.file_size > max(1, obj.compress_size) * 2000:
                raise ValueError("excess ZIP expansion")
            return self.zip.read(obj)
        a, b = obj["length_fields"]
        start = obj["data_offset"]
        if not 0 < a == b <= MAX or start < 10 or start + a > self.index.stat().st_size:
            raise ValueError("not a directly readable stored entry")
        with self.index.open("rb") as fp:
            fp.seek(start)
            out = fp.read(a)
        if len(out) != a:
            raise ValueError("truncated ordinary payload")
        return out


def legal(s):
    s = key(s)
    low = s.casefold()
    if low.startswith("applemain/effect/") and low.endswith(
        (".particleinfo2", ".trailinfo", ".zoomblurinfo")
    ):
        return s
    if low.startswith(("applemain/shaders/", "shaders/")) and low.endswith((".ascp", ".fx")):
        return s
    raise ValueError("not an allowed P6 numeric resource: " + s)


def emit(out, changes, report):
    out = Path(out).absolute()
    rows = [
        {"path": legal(n), "before": digest(a), "after": digest(b), "bytes": len(b)}
        for n, (a, b) in sorted(changes.items())
        if a != b
    ]
    manifest = js({"version": 1, "files": rows, "preset": report["preset"]})
    if out.exists():
        if checked(out, "manifest.json").read_bytes() != manifest or checked(
            out, "audit.json"
        ).read_bytes() != js(report):
            raise ValueError("different build already exists")
        inspect_package(out)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        stage = Path(td) / "p6"
        stage.mkdir()
        for row in rows:
            atomic_write(checked(stage, "Resource/" + row["path"]), changes[row["path"]][1])
        atomic_write(stage / "manifest.json", manifest)
        atomic_write(stage / "audit.json", js(report))
        inspect_package(stage)
        stage.rename(out)


def inspect_package(folder):
    manifest = json.loads(checked(folder, "manifest.json").read_bytes())
    rows = manifest["files"]
    names = set()
    if manifest["version"] != 1 or len(rows) > 100000:
        raise ValueError("invalid package")
    for r in rows:
        name = legal(r["path"])
        if name.casefold() in names or not all(
            re.fullmatch("[0-9a-f]{64}", r[k]) for k in ("before", "after")
        ):
            raise ValueError("invalid manifest row")
        names.add(name.casefold())
        file = checked(folder, "Resource/" + name)
        if (
            not 0 <= r["bytes"] <= MAX
            or file.stat().st_size != r["bytes"]
            or digest(file.read_bytes()) != r["after"]
        ):
            raise ValueError("invalid overlay payload")
    return rows


@contextmanager
def exclusive(path):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        yield
    finally:
        path.unlink()


def snapshot_assets(root, backup, restore, rows, manifest):
    if backup.exists():
        if checked(backup, "manifest.json").read_bytes() != manifest:
            raise ValueError("different backup")
    else:
        if restore:
            raise ValueError("missing original backup")
        with tempfile.TemporaryDirectory(dir=backup.parent) as t:
            stage = Path(t) / "snapshot"
            stage.mkdir()
            for r in rows:
                p = checked(root, r["path"])
                raw = p.read_bytes()
                if digest(raw) != r["before"]:
                    raise ValueError("original drift: " + r["path"])
                atomic_write(checked(stage, "Resource/" + r["path"]), raw)
            atomic_write(stage / "manifest.json", manifest)
            stage.rename(backup)


def asset_switch_plan(root, pack, backup, rows, restore):
    plan = []
    want, prior = ("before", "after") if restore else ("after", "before")
    for row in rows:
        old = checked(backup, "Resource/" + row["path"])
        new = checked(pack, "Resource/" + row["path"])
        if digest(old.read_bytes()) != row["before"]:
            raise ValueError("damaged backup")
        path = checked(root, row["path"])
        current = digest(path.read_bytes())
        if current == row[want]:
            continue
        if current != row[prior]:
            raise ValueError("user changed " + row["path"])
        target, previous = (old, new) if restore else (new, old)
        plan.append((path, target, previous, row[want], row[prior]))
    return plan


def rollback_assets(done, failure):
    for dest, undo, applied_sha, prior_sha in reversed(done):
        try:
            if digest(dest.read_bytes()) != applied_sha:
                failure.add_note("Rollback preserved later local edit: " + str(dest))
                continue
            previous = undo.read_bytes()
            if digest(previous) != prior_sha:
                failure.add_note("Rollback preserved file because its backup changed: " + str(dest))
                continue
            atomic_write(dest, previous)
        except OSError as error:
            failure.add_note("Rollback could not restore " + str(dest) + ": " + str(error))


def transfer_assets(plan):
    done = []
    try:
        for dest, wanted, undo, applied_sha, prior_sha in plan:
            if digest(dest.read_bytes()) != prior_sha:
                raise ValueError("resource changed while switching: " + str(dest))
            payload = wanted.read_bytes()
            if digest(payload) != applied_sha:
                raise ValueError("overlay changed while switching: " + str(wanted))
            atomic_write(dest, payload)
            done.append((dest, undo, applied_sha, prior_sha))
    except BaseException as failure:
        rollback_assets(done, failure)
        raise
    return len(plan)


def switch(resource, bundle, backup, restore=False):
    root = Path(resource).resolve(strict=True)
    pack = Path(bundle).resolve(strict=True)
    backup = Path(backup).absolute()
    if any(
        a == b or a in b.parents
        for a, b in (
            (root, backup),
            (backup, root),
            (root, pack),
            (pack, root),
            (pack, backup),
            (backup, pack),
        )
    ):
        raise ValueError("bundle, backup and resources must be separate")
    backup.parent.mkdir(parents=True, exist_ok=True)
    if backup.is_symlink() or backup.parent.resolve() != backup.parent:
        raise ValueError("linked backup path")
    with exclusive(backup.parent / (backup.name + ".lock")):
        rows = inspect_package(pack)
        manifest = checked(pack, "manifest.json").read_bytes()
        snapshot_assets(root, backup, restore, rows, manifest)
        plan = asset_switch_plan(root, pack, backup, rows, restore)
        return transfer_assets(plan)
