"""【模块职责】为自有资源、地图与着色器三层做完整预检和精确回滚。
【上下游】显式独立根、标记包和备份点，输出实际发生变动的逐层文件数。
【不变量】同一备份独占锁；任何层预检失败不写入，混合状态仅保留可恢复记录。
【修改指南】在新私有测试树验证重复安装、回滚、用户编辑冲突和部分提交恢复，不碰只读原件。"""

from pathlib import Path
import argparse
import json
from p9_bundle import checked, read_hash, transfer, digest, safe
from p6_assets import exclusive


def inspect(root, pack, backup, undo):
    manifest = checked(pack, "manifest.json").read_bytes()
    if backup.exists():
        if checked(backup, "manifest.json").read_bytes() != manifest:
            raise ValueError("different restore point")
    elif undo:
        raise ValueError("no backup")
    spec = json.loads(manifest)
    if spec["version"] != 9:
        raise ValueError("manifest version")
    state = []
    for row in spec["files"]:
        key = safe(row["path"])
        old, after = row["before"], row["after"]
        if backup.exists():
            read_hash(checked(backup, "files/" + key), old)
        read_hash(checked(pack, "files/" + key), after)
        dest = checked(root, key)
        actual = digest(dest.read_bytes()) if dest.exists() else None
        if actual not in (old, after) or (not backup.exists() and actual != old):
            raise ValueError("preflight conflict " + key)
        state.append(actual == after)
    return state


def apply(roots, pack, backup, undo):
    pack = pack.resolve(strict=True)
    backup = backup.absolute()
    keys = ("resources", "maps", "shaders")
    roots = [r.resolve(strict=True) for r in roots]
    if len(set(roots)) != 3 or any(
        p == q or p in q.parents or q in p.parents for p in roots for q in (pack, backup)
    ):
        raise ValueError("independent layer roots and backup point required")
    layers = list(zip(roots, [pack / k for k in keys], [backup / k for k in keys]))
    backup.parent.mkdir(exist_ok=True, parents=True)
    with exclusive(backup.parent / (backup.name + ".p9lock")):
        states = [inspect(*layer, undo) for layer in layers]
        return transfer_layers(layers, states, keys, undo)


def transfer_layers(layers, states, keys, undo):
    done = []
    result = {}
    try:
        for index in range(2, -1, -1) if undo else range(3):
            result[keys[index]] = transfer(*layers[index], undo)
            if result[keys[index]] and all(value == undo for value in states[index]):
                done.append(index)
    except Exception:
        # Revert only layers which were previously in one uniform state; retain mixed
        # journals for recoverable replay rather than losing pre-existing local edits.
        for index in reversed(done):
            transfer(*layers[index], not undo)
        raise
    return result


if __name__ == "__main__":
    c = argparse.ArgumentParser()
    c.add_argument("action", choices=["apply", "rollback"])
    for name in ("bundle", "backup", "resources", "maps", "shaders"):
        c.add_argument(name, type=Path)
    a = c.parse_args()
    print(apply([a.resources, a.maps, a.shaders], a.bundle, a.backup, a.action == "rollback"))
