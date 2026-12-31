"""【模块职责】向目标文件名原子公布完整的新文件，并提供确定性 UTF-8 无 BOM + LF 文本原子写盘接口。
【上游入口与下游输出】GLB、手柄回执及文本报告在同目录暂存、fsync 落盘后再发布到最终文件名。
【线程模型与不变量】进入暂存前即拦截符号链接与冲突目标；异常自动清理暂存目录，不留下半截损坏文件。
【安全修改指南】改后运行 tools/tests_p20/test_l187_new_output.py；保持非覆盖语义与跨平台 fsync 降级行为。
"""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
from tempfile import TemporaryDirectory

_DIR_FSYNC_IGNORED_ERRNOS = frozenset({
    errno.EINVAL,
    errno.EBADF,
    errno.EACCES,
    errno.EPERM,
    errno.EROFS,
})


def _validate_target(target, *, overwrite=False, base_dir=None):
    target_path = Path(target)
    if base_dir is not None:
        root = Path(base_dir).resolve()
        if not target_path.is_absolute():
            target_path = root / target_path
        resolved_candidate = target_path.parent.resolve() / target_path.name
        if not resolved_candidate.is_relative_to(root):
            raise ValueError(f"output target escapes base_dir: {target_path}")
    if target_path.is_symlink():
        raise ValueError(f"output target must not be a symlink: {target_path}")
    if target_path.exists():
        if target_path.is_dir():
            raise IsADirectoryError(f"output target is a directory: {target_path}")
        if not overwrite:
            raise FileExistsError(f"output target already exists: {target_path}")
    return target_path


def _fsync_regular_file(path):
    if path.is_symlink():
        raise ValueError(f"staged output must not be a symlink: {path}")
    if not path.exists():
        raise FileNotFoundError(f"staged output was not created: {path}")
    if not path.is_file():
        raise ValueError(f"staged output must be a regular file: {path}")
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(directory):
    dir_flag = getattr(os, "O_DIRECTORY", None)
    if dir_flag is None:
        return
    fd = None
    try:
        fd = os.open(directory, os.O_RDONLY | dir_flag)
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _DIR_FSYNC_IGNORED_ERRNOS:
            raise
    finally:
        if fd is not None:
            os.close(fd)


def _publish_new_file(staged, target):
    if os.name == "nt":
        staged.rename(target)
    else:
        os.link(staged, target)


def _normalize_text(content):
    if not isinstance(content, str):
        raise TypeError("atomic_write_text requires str content")
    return content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


@contextmanager
def new_output_path(target, prefix, staged_name):
    target_path = _validate_target(target, overwrite=False)
    with TemporaryDirectory(prefix=prefix, dir=target_path.parent) as scratch:
        staged = Path(scratch) / staged_name
        yield staged
        _fsync_regular_file(staged)
        _publish_new_file(staged, target_path)
        _fsync_directory(target_path.parent)


def atomic_write_text(
    target,
    content,
    *,
    overwrite=False,
    base_dir=None,
    prefix=".tmp-output-",
):
    normalized = _normalize_text(content)
    target_path = _validate_target(target, overwrite=overwrite, base_dir=base_dir)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=prefix, dir=target_path.parent) as scratch:
        staged = Path(scratch) / "payload.tmp"
        with staged.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(normalized)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(staged, target_path)
        else:
            _publish_new_file(staged, target_path)
        _fsync_directory(target_path.parent)
    return target_path

