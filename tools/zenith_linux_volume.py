# 【模块职责】给 Linux 练习入口和已校验 CHD 缓存提供一致的只读、大小写无关资源查询。
# 【上游入口与下游输出】pad 读取显式资源根内的反馈表；fold 两端对照源清单与缓存中的混合拼写。
# 【线程模型与不变量】每次打开独有目录描述符。只根据枚举出的原名逐层进入，不向系统提交虚拟路径。
# 【安全修改指南（供人类与轻量 AI 阅读）】遇到大小写歧义或链接必须拒绝，不要按枚举先后选文件。

from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import stat
import sys
import unicodedata


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def spelling(name):
    require(isinstance(name, str) and 0 < len(name) <= 2048, "invalid virtual name")
    parts = name.replace("\\", "/").split("/")
    require(len(parts) <= 128, "virtual name too deep")
    for item in parts:
        require(item and item.strip(" .") == item and ":" not in item, "ambiguous path component")
        require(not any(unicodedata.category(ch)[0] == "C" for ch in item), "control in virtual name")
    return parts


def folded(key):
    return "/".join(spelling(key)).casefold()


def names(values):
    table = {}
    for label in values:
        key = folded(label)
        require(key not in table, "case-fold collision")
        table[key] = label
    return table


class CachedNames:
    def __init__(self, cache, known):
        self.by_key = names(known)
        self.cache = cache
        require(len(self.by_key) == cache.index.total, "different directory and index sizes")

    def lookup(self, name):
        label = self.by_key.get(folded(name))
        if label is None:
            raise KeyError(name)
        return label

    def read(self, name):
        return self.cache.read(self.lookup(name))


@contextmanager
def descriptor(path, flags, parent=None):
    handle = os.open(path, flags | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield handle
    finally:
        os.close(handle)


def unique_child(folder, segment):
    key = segment.casefold()
    found = [item for item in os.listdir(folder) if item.casefold() == key]
    require(len(found) == 1, "missing or ambiguous component: " + segment)
    return found[0]


def bounded_read(folder, segment, limit):
    label = unique_child(folder, segment)
    before = os.stat(label, dir_fd=folder, follow_symlinks=False)
    require(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= limit, "invalid loose resource")
    with descriptor(label, os.O_RDONLY | os.O_NONBLOCK, folder) as file:
        opened = os.fstat(file)
        require(os.path.samestat(before, opened) and before.st_ctime_ns == opened.st_ctime_ns, "file replaced")
        with os.fdopen(file, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        after = os.fstat(file)
        require(len(data) == before.st_size and before.st_ctime_ns == after.st_ctime_ns, "resource changed")
        return data


def loose_bytes(root, name, limit):
    if not sys.platform.startswith("linux"):
        raise RuntimeError("loose case-fold reader requires Linux")
    require(type(limit) is int and 0 < limit <= 128 << 20, "invalid resource budget")
    parts = spelling(name)
    root = Path(root).absolute()
    require(root.resolve(strict=True) == root, "directory aliases are not supported")
    flags = os.O_RDONLY | os.O_DIRECTORY
    with ExitStack() as files:
        folder = files.enter_context(descriptor(root, flags))
        for segment in parts[:-1]:
            child = unique_child(folder, segment)
            folder = files.enter_context(descriptor(child, flags, folder))
        return bounded_read(folder, parts[-1], limit)
