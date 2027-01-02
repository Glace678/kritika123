#!/usr/bin/env python3
"""
职责：提供 fast_overlay_turbo 共享的只读安全目录遍历原语，统一拦截目录/文件/悬空符号链接与遍历异常。
上下游：被 l172_manifest_gate.py、l172_xml_integrity_gate.py 与 l172_action_anticheat_gate.py 共同调用。
线程不变量：纯标准库无状态只读实现，不修改或删除任何文件系统条目，可安全并发调用。
修改后的验证方法：执行 python3 -m unittest discover -s kritika_test/fast_overlay_turbo -p "test_l172_*.py" -v。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class SymlinkEntry:
    rel_path: str
    path: Path
    entry_type: str
    target: str


@dataclass(frozen=True)
class SafeWalkResult:
    root: Path
    files: tuple[Path, ...]
    symlinks: tuple[SymlinkEntry, ...]
    walk_errors: tuple[tuple[str, str], ...]


def _read_link_target(full_path: str) -> str:
    try:
        return os.readlink(full_path)
    except OSError:
        return "<unreadable>"


def _classify_symlink(full_path: str, from_dirnames: bool) -> str:
    if from_dirnames:
        return "dir_symlink"
    if not os.path.exists(full_path):
        return "dangling_symlink"
    if os.path.isdir(full_path):
        return "dir_symlink"
    return "file_symlink"


def _make_symlink_entry(root: Path, full_path: str, from_dirnames: bool) -> SymlinkEntry:
    path_obj = Path(full_path)
    rel_path = path_obj.relative_to(root).as_posix()
    entry_type = _classify_symlink(full_path, from_dirnames)
    return SymlinkEntry(
        rel_path=rel_path,
        path=path_obj,
        entry_type=entry_type,
        target=_read_link_target(full_path),
    )


def _format_walk_error_path(root: Path, err: OSError) -> str:
    filename = getattr(err, "filename", None)
    if not filename:
        return "."
    try:
        return Path(filename).relative_to(root).as_posix() or "."
    except ValueError:
        return str(filename)


def safe_walk_directory(root: Path) -> SafeWalkResult:
    """Deterministically walk root without following symlinks, collecting all symlink violations."""
    root_path = Path(root)
    files: list[Path] = []
    symlinks: list[SymlinkEntry] = []
    walk_errors: list[tuple[str, str]] = []

    def _on_error(err: OSError) -> None:
        walk_errors.append((_format_walk_error_path(root_path, err), str(err)))

    for dirpath, dirnames, filenames in os.walk(
        root_path, topdown=True, onerror=_on_error, followlinks=False
    ):
        dirnames.sort()
        filenames.sort()

        kept_dirs: list[str] = []
        for dirname in dirnames:
            full_dir = os.path.join(dirpath, dirname)
            if os.path.islink(full_dir):
                symlinks.append(_make_symlink_entry(root_path, full_dir, from_dirnames=True))
            else:
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in filenames:
            full_file = os.path.join(dirpath, filename)
            if os.path.islink(full_file):
                symlinks.append(_make_symlink_entry(root_path, full_file, from_dirnames=False))
            elif os.path.isfile(full_file):
                files.append(Path(full_file))

    files.sort(key=lambda item: item.relative_to(root_path).as_posix())
    symlinks.sort(key=lambda item: item.rel_path)
    walk_errors.sort()
    return SafeWalkResult(
        root=root_path,
        files=tuple(files),
        symlinks=tuple(symlinks),
        walk_errors=tuple(walk_errors),
    )


def find_symlink_in_rel_path(root: Path, rel_path: str) -> str | None:
    """Return the first POSIX relative component under root that is a symlink, or None."""
    current = Path(root)
    parts: list[str] = []
    for part in rel_path.split("/"):
        if not part:
            continue
        current = current / part
        parts.append(part)
        if os.path.islink(current):
            return "/".join(parts)
    return None


def format_symlink_message(entry: SymlinkEntry) -> str:
    """Return a structured human-readable rejection message for a symlink entry."""
    return (
        f"Symlink rejected ({entry.entry_type}): {entry.rel_path} -> {entry.target}"
    )


def read_bytes_safe(path: Path) -> tuple[bytes | None, str | None]:
    """Read file bytes without raising OSError; returns (data, None) or (None, error)."""
    try:
        return path.read_bytes(), None
    except OSError as exc:
        return None, str(exc)
