"""Local, hash-guarded combat-feel install and rollback, separate from the base overlay."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from combat_feel_overlay import json_bytes, path_for, sha

MANIFEST = "combat-feel.manifest.json"
AUDIT = "combat-feel-audit.json"
BACKUPS = "kritika_test/combat_feel_backups"
LOCK = "kritika_test/.combat-feel.lock"


def checked(base, relative):
    path = base
    for part in Path(relative).parts:
        if part in (".", "..") or Path(part).is_absolute():
            raise ValueError("invalid local path")
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("unexpected link or reparse point: " + str(path))
    return path


def root(directory):
    p = Path(os.path.abspath(directory))
    if checked(Path(p.anchor), str(p.relative_to(p.anchor))) != p or not p.is_dir():
        raise ValueError("expected existing directory: " + str(p))
    return p


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def manifest_at(directory):
    raw = checked(directory, MANIFEST).read_bytes()
    data = json.loads(raw)
    if data.get("version") != 1 or not isinstance(data.get("files"), list) or not data["files"]:
        raise ValueError("invalid combat-feel manifest")
    known = set()
    for item in data["files"]:
        if set(item) != {"path", "originalSha256", "overlaySha256", "originalBytes", "overlayBytes"}:
            raise ValueError("unsupported manifest entry")
        path_for(item["path"])
        if item["path"].casefold() in known:
            raise ValueError("duplicate overlay path")
        known.add(item["path"].casefold())
        for k in ("originalSha256", "overlaySha256"):
            if not re.fullmatch("[0-9a-f]{64}", item[k]):
                raise ValueError("invalid file digest")
        for k in ("originalBytes", "overlayBytes"):
            if not isinstance(item[k], int) or not 0 < item[k] <= 64 * 1024 * 1024:
                raise ValueError("invalid file length")
    return raw, data


def verify(directory, prefix, rows, side):
    for row in rows:
        blob = checked(directory, prefix + "/" + row["path"]).read_bytes()
        if len(blob) != row[side + "Bytes"] or sha(blob) != row[side + "Sha256"]:
            raise ValueError(side + " checksum mismatch: " + row["path"])


def emit(source, destination, changes, report):
    source = root(source)
    path = Path(os.path.abspath(destination))
    if source == path or source in path.parents or path in source.parents:
        raise ValueError("overlay output must be disjoint from the original Resource tree")
    checked(Path(path.anchor), str(path.relative_to(path.anchor)))
    rows = []
    for rel, (old, new) in sorted(changes.items()):
        path_for(rel)
        if old != new:
            rows.append(
                {
                    "path": rel,
                    "originalSha256": sha(old),
                    "overlaySha256": sha(new),
                    "originalBytes": len(old),
                    "overlayBytes": len(new),
                }
            )
    if not rows:
        raise ValueError("empty combat-feel change set")
    raw = json_bytes({"version": 1, "preset": report["preset"], "files": rows})
    report = {**report, "editedFiles": len(rows)}
    audit = json_bytes(report)
    if path.exists():
        actual, _ = manifest_at(path)
        if actual != raw or checked(path, AUDIT).read_bytes() != audit:
            raise ValueError("output already exists and differs; create a new overlay directory")
        verify(path, "Resource", rows, "overlay")
        return report
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".combat-feel-build-", dir=path.parent) as temp:
        staged = Path(temp) / "ready"
        staged.mkdir()
        for row in rows:
            dst = checked(staged, "Resource/" + row["path"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(changes[row["path"]][1])
        checked(staged, MANIFEST).write_bytes(raw)
        checked(staged, AUDIT).write_bytes(audit)
        verify(staged, "Resource", rows, "overlay")
        staged.rename(path)
    return report


@contextmanager
def local_lock(game):
    lock = checked(game, LOCK)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(
            "another combat-feel install/rollback is in progress; inspect its journal"
        ) from exc
    try:
        yield
    finally:
        lock.rmdir()


def check_destination(game, rows, both=False):
    for row in rows:
        p = checked(game, "Resource/" + row["path"])
        digest = sha(p.read_bytes())
        if digest != row["originalSha256"] and not (both and digest == row["overlaySha256"]):
            raise ValueError("installed file different from originals or applied overlay: " + row["path"])


def copy_combat_originals(game, originals, rows, raw):
    check_destination(game, rows)
    originals.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=originals.parent, prefix=".combat-feel-backup-") as tmp:
        draft = Path(tmp) / "ready"
        draft.mkdir()
        for row in rows:
            rel = "Resource/" + row["path"]
            data = checked(game, rel).read_bytes()
            if sha(data) != row["originalSha256"]:
                raise ValueError("original changed while preparing backup: " + row["path"])
            atomic_write(checked(draft, rel), data)
        atomic_write(checked(draft, MANIFEST), raw)
        draft.rename(originals)


def prepare_combat_backup(game, originals, rows, raw):
    if originals.exists():
        previous, _ = manifest_at(originals)
        if previous != raw:
            raise ValueError("backup belongs to a different overlay")
        verify(originals, "Resource", rows, "original")
    else:
        copy_combat_originals(game, originals, rows, raw)


def apply(game_dir, overlay_dir):
    game, overlay = root(game_dir), root(overlay_dir)
    raw, data = manifest_at(overlay)
    rows = data["files"]
    verify(overlay, "Resource", rows, "overlay")
    originals = checked(game, BACKUPS + "/" + sha(raw))
    if game == overlay or overlay in game.parents or originals in overlay.parents:
        raise ValueError("overlay and installation storage overlap")
    with local_lock(game):
        prepare_combat_backup(game, originals, rows, raw)
        check_destination(game, rows, both=True)
        for row in rows:
            rel = "Resource/" + row["path"]
            dst = checked(game, rel)
            current = sha(dst.read_bytes())
            data = checked(overlay, rel).read_bytes()
            if (
                current not in (row["originalSha256"], row["overlaySha256"])
                or sha(data) != row["overlaySha256"]
            ):
                raise ValueError("file changed after install preflight: " + row["path"])
            if current != row["overlaySha256"]:
                atomic_write(dst, data)
        verify(game, "Resource", rows, "overlay")
    return originals


def rollback(game_dir, backup_dir):
    game, backup = root(game_dir), root(backup_dir)
    raw, data = manifest_at(backup)
    if backup != checked(game, BACKUPS + "/" + sha(raw)):
        raise ValueError("backup is not the expected journal under this game installation")
    rows = data["files"]
    with local_lock(game):
        verify(backup, "Resource", rows, "original")
        check_destination(game, rows, both=True)
        for row in rows:
            rel = "Resource/" + row["path"]
            dst = checked(game, rel)
            current = sha(dst.read_bytes())
            data = checked(backup, rel).read_bytes()
            if (
                current not in (row["originalSha256"], row["overlaySha256"])
                or sha(data) != row["originalSha256"]
            ):
                raise ValueError("file changed after rollback preflight: " + row["path"])
            if current != row["originalSha256"]:
                atomic_write(dst, data)
        verify(game, "Resource", rows, "original")
