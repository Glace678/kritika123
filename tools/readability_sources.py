# 【模块职责】仅按受检源码后缀从 Git 读字节，不为基线展开整仓游戏资源。
# 【上游入口与下游输出】readability_lint 传入基线或当前工作树；返回普通源码的相对路径和字节。
# 【线程模型与不变量】依次读取明确的 blob；稀疏签出未落地的源码使用索引，未合并状态拒绝审计。
# 【安全修改指南】不能以磁盘上没有稀疏文件为由漏检，也绝不沿符号链接读取工作区外的数据。
import os
from pathlib import Path
import re
import subprocess

NORMAL = {b"100644", b"100755"}


def records(root, *command):
    raw = subprocess.check_output(["git", *command], cwd=root)
    return (entry for entry in raw.split(b"\0") if entry)


def included(name, languages):
    return Path(os.fsdecode(name)).suffix.lower() in languages


def blob_sources(root, pairs):
    result = {}
    if not pairs:
        return result
    by_oid = {}
    for path, oid in pairs:
        if not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise ValueError("invalid Git source object")
        by_oid.setdefault(oid, []).append(os.fsdecode(path))
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as git:
        try:
            for oid, paths in by_oid.items():
                data = read_blob(git, oid)
                result.update(dict.fromkeys(paths, data))
        finally:
            git.stdin.close()
        if git.wait():
            raise ValueError("Git source inventory failed")
    return result


def read_blob(git, oid):
    git.stdin.write(oid + b"\n")
    git.stdin.flush()
    header = git.stdout.readline().split()
    if len(header) != 3 or header[:2] != [oid, b"blob"]:
        raise ValueError("missing required tracked source: " + oid.decode("ascii"))
    size = int(header[2])
    data = git.stdout.read(size)
    if len(data) != size or git.stdout.read(1) != b"\n":
        raise ValueError("truncated Git source object")
    return data


def pinned(root, ref, languages):
    if not re.fullmatch(r"[a-f0-9]{40}", ref):
        raise ValueError("baseline must be a complete commit ID")
    wanted = []
    for entry in records(root, "ls-tree", "-r", "-z", "--full-tree", ref):
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if mode in NORMAL and kind == b"blob" and included(name, languages):
            wanted.append((name, oid))
    return blob_sources(root, wanted)


def checked_index(root, languages):
    skipped = {
        entry[2:] for entry in records(root, "ls-files", "-t", "-z") if entry.startswith(b"S ")
    }
    files, missing = {}, []
    for entry in records(root, "ls-files", "--stage", "-z"):
        meta, name = entry.split(b"\t", 1)
        mode, oid, stage = meta.split()
        if mode not in NORMAL or not included(name, languages):
            continue
        if stage != b"0":
            raise ValueError("unmerged tracked source: " + os.fsdecode(name))
        path = root / os.fsdecode(name)
        if path.is_file() and not path.is_symlink():
            files[os.fsdecode(name)] = path.read_bytes()
        elif name in skipped:
            missing.append((name, oid))
    files.update(blob_sources(root, missing))
    return files


def working(root, languages):
    if (root / ".git").exists():
        files = checked_index(root, languages)
        paths = (
            root / os.fsdecode(n)
            for n in records(root, "ls-files", "--others", "--exclude-standard", "-z")
        )
    else:
        files = {}
        paths = root.rglob("*")
    for path in paths:
        if path.suffix.lower() in languages and path.is_file() and not path.is_symlink():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    if not files:
        raise ValueError("empty source inventory")
    return files
