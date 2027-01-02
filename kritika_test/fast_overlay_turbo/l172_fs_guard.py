#!/usr/bin/env python3
# 【模块职责】提供基于 os.walk(followlinks=False) 的安全目录遍历原语，统一拦截目录/文件/悬空符号链接并安全读取文件字节。
# 【上游入口与下游输出】供 l172_manifest_gate、l172_xml_integrity_gate 与 l172_action_anticheat_gate 调用，输出有序常规文件与符号链接违规列表。
# 【线程模型与不变量】纯标准库无状态只读实现，绝不跟随符号链接、绝不修改或删除目标目录中的任何条目。
# 【安全修改指南（供人类与轻量 AI 阅读）】变更遍历或判定规则后须运行全部 test_l172_*.py 回归测试及三套门禁 CLI。
"""Read-only, symlink-rejecting directory traversal primitive for L172 turbo gates."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class SymlinkViolation:
    rel_path: str
    entry_type: str
    target: str
    message: str


@dataclass(frozen=True)
class SafeWalkResult:
    files: tuple[tuple[str, Path], ...]
    symlinks: tuple[SymlinkViolation, ...]


def _safe_readlink(path: str) -> str:
    try:
        return os.readlink(path)
    except OSError:
        return ""


def _classify_symlink(full_path: str, from_dirnames: bool) -> str:
    if not os.path.exists(full_path):
        return "dangling_symlink"
    if from_dirnames or os.path.isdir(full_path):
        return "dir_symlink"
    return "file_symlink"


def _make_symlink_violation(root_path: Path, full_path: str, from_dirnames: bool) -> SymlinkViolation:
    rel_path = Path(full_path).relative_to(root_path).as_posix()
    entry_type = _classify_symlink(full_path, from_dirnames)
    target = _safe_readlink(full_path)
    target_desc = f" -> {target}" if target else ""
    message = f"Symlink rejected ({entry_type}): {rel_path}{target_desc}"
    return SymlinkViolation(rel_path=rel_path, entry_type=entry_type, target=target, message=message)


def safe_walk_directory(root: Path) -> SafeWalkResult:
    """Deterministically walk root with followlinks=False, rejecting all symlinks before filtering."""
    root_path = Path(root)
    regular_files: list[tuple[str, Path]] = []
    symlinks: list[SymlinkViolation] = []

    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
        dirnames.sort()
        filenames.sort()

        kept_dirs: list[str] = []
        for name in dirnames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                symlinks.append(_make_symlink_violation(root_path, full, from_dirnames=True))
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs

        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                symlinks.append(_make_symlink_violation(root_path, full, from_dirnames=False))
                continue
            if os.path.isfile(full):
                rel_path = Path(full).relative_to(root_path).as_posix()
                regular_files.append((rel_path, Path(full)))

    regular_files.sort(key=lambda item: item[0])
    symlinks.sort(key=lambda item: item.rel_path)
    return SafeWalkResult(files=tuple(regular_files), symlinks=tuple(symlinks))


def find_symlink_component(root: Path, rel_path: str) -> str | None:
    """Return the first symlinked prefix component of rel_path under root, or None."""
    parts = [part for part in rel_path.split("/") if part]
    current = Path(root)
    for idx, part in enumerate(parts):
        current = current / part
        if os.path.islink(current):
            return "/".join(parts[: idx + 1])
    return None


def read_bytes_safe(path: Path) -> tuple[bytes | None, str | None]:
    """Read file bytes without raising OSError; return (bytes, None) or (None, error_message)."""
    try:
        return Path(path).read_bytes(), None
    except OSError as exc:
        return None, str(exc)
