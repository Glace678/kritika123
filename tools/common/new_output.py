"""【模块职责】向一个尚不存在的文件名公布完整的新文件。
【上游入口与下游输出】GLB 和手柄结果各自在同目录暂存；正文关闭后才出现最终文件名。
【线程模型与不变量】并发输出不覆盖，异常会移走暂存目录，不接触已有用户文件。
【安全修改指南】Windows 使用不替换的 rename；其他平台使用同一文件系统内的 create-new 硬链接。
"""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def new_output_path(target, prefix, staged_name):
    with TemporaryDirectory(prefix=prefix, dir=target.parent) as scratch:
        staged = Path(scratch) / staged_name
        yield staged
        if os.name == "nt":
            staged.rename(target)
        else:
            os.link(staged, target)
