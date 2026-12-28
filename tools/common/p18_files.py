"""【模块职责】只向明确允许的独立资源位置提交本机文件，并保留可校验的私有冷备。
【上游入口与下游输出】运维入口传游戏根、明确的暂存文件与单独备份根；返回本次恢复凭据目录。
【线程模型与不变量】单次独占锁；首次落盘前保存清单和旧字节；回滚拒绝覆盖玩家后来的编辑。
【安全修改指南】不部署 EXE、DLL、登录、保护或启动服务配置，切勿扩大相对路径许可范围。
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import uuid

LANG = r"[a-z]{2}-[A-Za-z]{2,4}"
RESOURCE = re.compile(
    r"(?:kritika_test/(?:PatchConfig\.ini|ItemName_[a-z]{2}-[a-z]{2,4}|"
    r"resource/Common/Database/FontConfig_" + LANG + r"\.txt)|"
    r"kritika_test/p18_assets/(?:shaders/[A-Za-z0-9_-]+\.(?:dxil|spv|msl)|"
    r"stock/(?:ArmorGaugeInfo|ToughnessGaugeInfo|StageCorrectSettingInfo|RoleCombatInfo|"
    r"EnhanceFailRewardInfo|InheritEnhanceInfo|PracticeStageInfo|AvatarDyePaletteInfo|DBList|ActionList)\.xml|"
    r"stock/p18_stock_index\.sqlite))"
)


def digest(path):
    with path.open("rb") as raw:
        return hashlib.file_digest(raw, "sha256").hexdigest()


def checked(path, sha, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("ordinary bounded local input required")
    if digest(path) != sha:
        raise ValueError("input file SHA-256 differs")
    return path.resolve()



def linklike(path):
    if path.is_symlink():
        return True
    if os.name != "nt" or not path.exists():
        return False
    return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def regular(path):
    if linklike(path) or (path.exists() and not path.is_file()):
        raise ValueError("expected a normal file: " + path.name)
    return digest(path) if path.exists() else None


def destination(root, name):
    if not RESOURCE.fullmatch(name):
        raise ValueError("not a Phase 18 language or standalone shader asset: " + name)
    target = root
    for part in PurePosixPath(name).parts:
        target = target / part
        if linklike(target):
            raise ValueError("symlink in destination: " + name)
    return target


def copy_planned(src, out, expected):
    checksum = hashlib.sha256()
    with src.open("rb") as inp:
        while block := inp.read(262144):
            checksum.update(block)
            out.write(block)
    if checksum.hexdigest() != expected:
        raise ValueError("planned source bytes changed: " + src.name)
    out.flush()
    os.fsync(out.fileno())


def put(src, dst, planned, original):
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
        stage = Path(tmp.name)
    try:
        with stage.open("wb") as out:
            copy_planned(src, out, planned)
        shutil.copystat(src, stage)
        if regular(stage) != planned:
            raise OSError("staged resource verification failed: " + dst.name)
        if regular(dst) != original:
            raise ValueError("destination changed before commit: " + dst.name)
        if original is not None:
            stage.chmod(stat.S_IMODE(dst.stat().st_mode))
        os.replace(stage, dst)
    finally:
        stage.unlink(missing_ok=True)


def journal(folder, state):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as out:
        path = Path(out.name)
        json.dump(state, out, ensure_ascii=False, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(path, folder / "P18_RESTORE.json")
    finally:
        path.unlink(missing_ok=True)


def root_check(root):
    root = Path(root)
    if linklike(root) or not root.is_dir():
        raise ValueError("game root must be an existing ordinary directory")
    root = root.resolve()
    if not (root / "kritika_test").is_dir() or linklike(root / "kritika_test"):
        raise ValueError("expected the directory which contains the original kritika_test folder")
    return root


@contextmanager
def write_lock(root):
    home = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".cache"))
    locks = Path(os.environ.get("P18_LOCK_DIR") or home / "kritika-p18" / "locks")
    locks.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
    with (locks / (key + ".lock")).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if not lock.seek(0, os.SEEK_END):
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the handle also releases the OS lock after a process crash.


def prepare(root, sources, expected=None, expected_sources=None):
    if expected_sources is not None and set(expected_sources) != set(sources):
        raise ValueError("approved source set differs from the requested resources")
    rows = []
    for name, source in sorted(sources.items(), key=lambda item: (item[0].endswith("/PatchConfig.ini"), item[0])):
        path = destination(root, name)
        before = regular(path)
        if expected and name in expected and expected[name] != before:
            raise ValueError("source changed while planning: " + name)
        after = regular(source)
        if after is None:
            raise ValueError("missing candidate: " + name)
        if expected_sources is not None and after != expected_sources[name]:
            raise ValueError("approved resource bytes changed: " + name)
        rows.append({"path": name, "before": before, "after": after})
    return rows


def new_backup(root, backups, rows):
    backups = Path(backups).resolve()
    if backups.is_relative_to(root) or root.is_relative_to(backups):
        raise ValueError("choose a separate private backup location outside the game directory")
    backups.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("p18_%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
    folder = backups / name
    (folder / "original").mkdir(mode=0o700, parents=True)
    folder.chmod(0o700)
    for row in rows:
        if row["before"] is None:
            continue
        file = destination(root, row["path"])
        saved = destination(folder / "original", row["path"])
        put(file, saved, row["before"], None)
        if regular(saved) != row["before"]:
            raise ValueError("new backup failed verification: " + row["path"])
    return folder


def validate_restore(root, folder, state):
    if state.get("version") != 1 or state.get("root") != str(root):
        raise ValueError("backup does not belong to this game directory")
    seen = set()
    for row in state["files"]:
        name = row["path"]
        if name in seen:
            raise ValueError("repeated backup path")
        seen.add(name)
        if regular(destination(root, name)) not in (row["before"], row["after"]):
            raise ValueError("file edited since this transaction: " + name)
        expected = row["before"]
        if expected is not None and regular(destination(folder / "original", name)) != expected:
            raise ValueError("original backup changed: " + name)


def allowed_parents(rows):
    parents = set()
    for row in rows:
        for p in PurePosixPath(row["path"]).parents:
            if len(p.parts) > 1:
                parents.add(p.as_posix())
    return parents


def remove_empty_new_dirs(root, state):
    allowed = allowed_parents(state["files"])
    claimed = set(state.get("new_dirs", []))
    if not claimed.issubset(allowed):
        raise ValueError("backup contains an unrelated directory")
    for name in sorted(claimed, key=lambda p: (-p.count("/"), p)):
        path = root / name
        if path.is_dir() and not linklike(path) and next(path.iterdir(), None) is None:
            path.rmdir()


def restore_row(root, folder, row):
    target = destination(root, row["path"])
    current = regular(target)
    if current == row["before"]:
        return
    if current != row["after"]:
        raise ValueError("file edited since this transaction: " + row["path"])
    if row["before"] is None:
        target.unlink()
    else:
        original = destination(folder / "original", row["path"])
        put(original, target, row["before"], current)
    if regular(target) != row["before"]:
        raise OSError("restore verification failed: " + row["path"])


def restore_locked(root, folder, state):
    validate_restore(root, folder, state)
    for row in reversed(state["files"]):
        restore_row(root, folder, row)
    remove_empty_new_dirs(root, state)
    state["status"] = "restored"
    journal(folder, state)


def recover_partial(root, folder, state, applied):
    """Only undo files this invocation actually replaced; leave later user edits alone."""
    errors = []
    for row in reversed(applied):
        try:
            restore_row(root, folder, row)
        except (OSError, ValueError) as error:
            errors.append(str(error))
    remove_empty_new_dirs(root, state)
    state["status"] = "needs_review" if errors else "restored"
    if errors:
        state["restore_errors"] = errors
    journal(folder, state)
    return errors


def rollback(game_root, backup, apply=False):
    root = root_check(game_root)
    folder = Path(backup).resolve(strict=True)
    state = json.loads((folder / "P18_RESTORE.json").read_text(encoding="utf-8"))
    if not apply:
        validate_restore(root, folder, state)
        return {"mode": "preview", "files": len(state["files"])}
    with write_lock(root):
        restore_locked(root, folder, state)
    return {"mode": "restored", "files": len(state["files"])}


def install(game_root, backups, sources, apply=False, expected=None, expected_sources=None):
    root = root_check(game_root)
    if not apply:
        return {"mode": "preview", "files": prepare(root, sources, expected, expected_sources)}
    with write_lock(root):
        rows = prepare(root, sources, expected, expected_sources)
        folder = new_backup(root, backups, rows)
        state = {"version": 1, "status": "prepared", "root": str(root), "files": rows}
        state["new_dirs"] = sorted(p for p in allowed_parents(rows) if not (root / p).exists())
        journal(folder, state)
        install_prepared(root, folder, state, sources)
    return {"mode": "installed", "backup": str(folder), "files": rows}


def install_prepared(root, folder, state, sources):
    applied = []
    try:
        install_rows(root, sources, state["files"], applied)
        state["status"] = "installed"
        journal(folder, state)
    except Exception as failure:
        try:
            for detail in recover_partial(root, folder, state, applied):
                failure.add_note(detail)
        except (OSError, ValueError) as error:
            failure.add_note("recovery could not finish: " + str(error))
        raise


def install_rows(root, sources, rows, applied):
    for row in rows:
        path = row["path"]
        target = destination(root, path)
        if row["before"] != row["after"]:
            put(sources[path], target, row["after"], row["before"])
            applied.append(row)
        if regular(target) != row["after"]:
            raise OSError("install verification failed: " + path)
