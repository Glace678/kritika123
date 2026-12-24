"""【模块职责】统计 Linux 上当前进程及其子进程实际可读的 PSS，而非猜测其他平台的工作集。
【上游入口与下游输出】光学观察工具按画质档记录这一时点的进程树样本，单位为字节。
【线程模型与不变量】一次遍历只计算同一进程一次；退出的子进程可跳过，活进程数据缺失必须报错。
【安全修改指南（供人类与轻量 AI 阅读）】保留已有预算，不把读取失败、不同计量或零样本算作通过。
"""

import os
from pathlib import Path


def _children(proc, pid):
    tasks = proc / str(pid) / "task"
    try:
        threads = list(tasks.iterdir())
    except (FileNotFoundError, ProcessLookupError) as missing:
        if tasks.parent.is_dir():
            raise RuntimeError(f"Cannot enumerate live process {pid}") from missing
        return set()
    children = set()
    for thread in threads:
        try:
            listing = (thread / "children").read_text().split()
        except (FileNotFoundError, ProcessLookupError) as missing:
            if thread.is_dir():
                raise RuntimeError(f"Cannot enumerate live thread {thread.name}") from missing
            continue
        children.update(map(int, listing))
    return children


def _pss_kib(proc, pid):
    directory = proc / str(pid)
    try:
        rows = (directory / "smaps_rollup").read_text().splitlines()
    except (FileNotFoundError, ProcessLookupError) as missing:
        if directory.is_dir():
            raise RuntimeError(f"PSS unavailable for live process {pid}") from missing
        return None
    for row in rows:
        if row.startswith("Pss:"):
            fields = row.split()
            if len(fields) == 3 and fields[2] == "kB" and fields[1].isdigit():
                return int(fields[1])
            break
    raise RuntimeError(f"Missing or invalid PSS in live process {pid}")


def private_resident(proc=Path("/proc"), owner=None):
    root = os.getpid() if owner is None else owner
    remaining, measured = {root}, set()
    memory_kib = 0
    while remaining:
        pid = remaining.pop()
        if pid in measured:
            continue
        kib = _pss_kib(proc, pid)
        if kib is None:
            if pid == root:
                raise RuntimeError("Linux process-tree PSS is unavailable")
            continue
        measured.add(pid)
        memory_kib += kib
        remaining.update(_children(proc, pid) - measured)
    total = memory_kib * 1024
    if total >= 1288490188:
        raise RuntimeError("Concurrent browser process-tree PSS exceeded 1.2 GiB")
    return total
