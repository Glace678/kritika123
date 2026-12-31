"""【模块职责】向一个尚不存在的文件名公布完整的新文件。
【上游入口与下游输出】GLB 和手柄结果各自在同目录暂存；正文关闭后才出现最终文件名。
【线程模型与不变量】并发输出不覆盖，异常会移走暂存目录，不接触已有用户文件，入口拦截路径穿越与越界。
【安全修改指南】Windows 使用不替换的 rename；其他平台使用同一文件系统内的 create-new 硬链接；跑 tools/tests_p20/test_l187_new_output.py 验证。
"""
from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory


def _as_non_empty_str_path(value, label):
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{label} must be a str or os.PathLike")
    raw = os.fspath(value)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError(f"{label} must be a non-empty string path without NUL bytes")
    return raw


def _validate_staged_name(staged_name):
    if not isinstance(staged_name, str) or not staged_name or "\x00" in staged_name:
        raise ValueError("staged_name must be a non-empty string without NUL bytes")
    if "/" in staged_name or "\\" in staged_name or staged_name in (".", ".."):
        raise ValueError("staged_name must be a single-level filename")
    win = PureWindowsPath(staged_name)
    posix = PurePosixPath(staged_name)
    path = Path(staged_name)
    if win.drive or win.root or path.is_absolute():
        raise ValueError("staged_name must not contain a drive or root")
    if path.name != staged_name or posix.name != staged_name or win.name != staged_name:
        raise ValueError("staged_name must be a pure single-level filename")


def _validate_prefix(prefix):
    if not isinstance(prefix, str) or "\x00" in prefix:
        raise ValueError("prefix must be a string without NUL bytes")
    if "/" in prefix or "\\" in prefix or ".." in prefix:
        raise ValueError("prefix must not contain path separators or '..'")
    if PureWindowsPath(prefix).drive or PureWindowsPath(prefix).root:
        raise ValueError("prefix must not contain a drive or root")


def _resolve_base_dir(base_dir):
    if base_dir is None:
        return None
    raw = _as_non_empty_str_path(base_dir, "base_dir")
    base_path = Path(raw)
    if not base_path.exists() or not base_path.is_dir():
        raise ValueError("base_dir must be an existing directory")
    return base_path.resolve(strict=True)


def _resolve_target(target, resolved_base):
    raw = _as_non_empty_str_path(target, "target")
    if raw.endswith(("/", "\\")):
        raise ValueError("target must refer to a file, not a directory")
    last_segment = raw.replace("\\", "/").split("/")[-1]
    target_path = Path(raw)
    if last_segment in ("", ".", "..") or target_path.name in ("", ".", ".."):
        raise ValueError("target must not refer to '.' or '..'")
    if PureWindowsPath(raw).name in ("", ".", ".."):
        raise ValueError("target must include a valid filename")
    if target_path.is_symlink() or target_path.is_dir():
        raise ValueError("target must not be an existing symlink or directory")
    parent = target_path.parent
    if not parent.exists() or not parent.is_dir():
        raise ValueError("target parent directory must exist")
    resolved_parent = parent.resolve(strict=True)
    resolved_target = resolved_parent / target_path.name
    if resolved_base is not None:
        if not resolved_parent.is_relative_to(resolved_base):
            raise ValueError("target parent escapes base_dir")
        if not resolved_target.is_relative_to(resolved_base):
            raise ValueError("target escapes base_dir")
    return resolved_parent, resolved_target


@contextmanager
def new_output_path(target, prefix, staged_name, base_dir=None):
    _validate_staged_name(staged_name)
    _validate_prefix(prefix)
    resolved_base = _resolve_base_dir(base_dir)
    resolved_parent, resolved_target = _resolve_target(target, resolved_base)
    with TemporaryDirectory(prefix=prefix, dir=resolved_parent) as scratch:
        scratch_root = Path(scratch).resolve(strict=True)
        if resolved_base is not None and not scratch_root.is_relative_to(resolved_base):
            raise ValueError("temporary directory escapes base_dir")
        staged = (scratch_root / staged_name).resolve()
        if staged.parent != scratch_root:
            raise ValueError("staged path escapes temporary directory")
        yield staged
        if os.name == "nt":
            staged.rename(resolved_target)
        else:
            os.link(staged, resolved_target)
