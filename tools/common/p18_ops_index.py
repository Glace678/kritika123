"""【模块职责】统计两个固定基线与当前特性分支的历史工具，不把文件数算作运维子命令。
【上游入口与下游输出】lint-all 的可选清册读取 Git 跟踪路径，只给出数量和被核实的转发入口。
【线程模型与不变量】只读两仓树，不加载或执行发现的脚本，不跟随路径和符号链接。
【安全修改指南】只登记一一核对过的归档；不能为达到蓝图的数字而重分类或删除实际工具。
"""

import ast
from hashlib import sha256
from pathlib import PurePosixPath
import subprocess

ARCHIVE = {
    "server": ("p10_fluid_plots.py", "p10_geometry_bench_report.py"),
    "client": (),
}


def grouped_names(root, reference):
    raw = subprocess.check_output(["git", "-C", str(root), "ls-tree", "-r", "-z", reference])
    selected = set()
    for record in raw.split(b"\0"):
        if not record:
            continue
        info, encoded = record.split(b"\t", 1)
        mode, kind, _ = info.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            continue
        path = PurePosixPath(encoded.decode("utf-8", errors="surrogateescape"))
        if path.suffix.lower() in (".py", ".ps1") and "tools" in path.parts[:-1]:
            selected.add(path)
    return selected


def counts(paths):
    return {
        "any_tools_directory": len(paths),
        "top_level_tools": sum(path.parts[0] == "tools" for path in paths),
        "python": sum(path.suffix.lower() == ".py" for path in paths),
        "powershell": sum(path.suffix.lower() == ".ps1" for path in paths),
    }


PRIMARY = (
    "switch-lang", "rollback", "build-turbo", "bake-shaders",
    "install", "tune-hardware", "lint-all", "verify-all",
)


def tracked_source(root, path):
    return subprocess.check_output(["git", "-C", str(root), "show", "HEAD:" + path])


def operator_registry(root):
    raw = tracked_source(root, "tools/kritika_ctl.py")
    tree = ast.parse(raw)
    assignments = [
        node.value for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "FAMILIES" for target in node.targets)
    ]
    if len(assignments) != 1:
        raise ValueError("operator family catalogue is not one explicit declaration")
    families = ast.literal_eval(assignments[0])
    entries = []
    for names, module, entry in families:
        for name in names.split():
            entries.append({"name": name, "module": module, "entry": entry})
    ordered = tuple(row["name"] for row in entries)
    if ordered[:len(PRIMARY)] != PRIMARY or len(set(ordered)) != len(ordered):
        raise ValueError("operator catalogue has duplicate or changed primary names")
    return {
        "registry_sha256": sha256(raw).hexdigest(),
        "primary": list(PRIMARY),
        "optional_workshop": entries[len(PRIMARY):],
        "registered_name_count": len(entries),
        "scope": "exact tracked CLI declarations; not claims of command execution",
    }


def matches_forwarder(raw, name):
    target = PurePosixPath(name).stem
    expected = (
        "from importlib import import_module as _load\n"
        "_impl = _load((__package__ + '.' if __package__ else '') + "
        + repr("archive_legacy." + target) + ")\n"
        "globals().update({key: val for key, val in vars(_impl).items() if not key.startswith('_')})\n"
        "if __name__ == '__main__':\n"
        "    _impl.main()\n"
    )
    return ast.dump(ast.parse(raw)) == ast.dump(ast.parse(expected))


def verified_forwarder(root, paths, name):
    if not archived(paths, name):
        return None
    wrapper = "tools/" + name
    implementation = "tools/archive_legacy/" + name
    public = tracked_source(root, wrapper)
    archived_raw = tracked_source(root, implementation)
    target = ast.parse(archived_raw)
    if not matches_forwarder(public, name) or not any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "main"
        for node in target.body
    ):
        return None
    return {"name": name, "forwarder_sha256": sha256(public).hexdigest(),
            "implementation_sha256": sha256(archived_raw).hexdigest(),
            "target": implementation, "scope": "exact static delegation and target main present"}


def inventory(roots, bases):
    data = {}
    for side, root in roots.items():
        before = grouped_names(root, bases[side])
        current = grouped_names(root, "HEAD")
        verified = [verified_forwarder(root, current, name) for name in ARCHIVE[side]]
        pairs = [row for row in verified if row is not None]
        data[side] = {
            "baseline": counts(before),
            "feature_head": counts(current),
            "verified_forwarder_names_present": [row["name"] for row in pairs],
            "verified_forwarders": pairs,
        }
    return {
        "scope": "tracked .py/.ps1 below any directory named tools; not the number of operating commands",
        "mode": "inventory only; no repository script was executed and no acceptance gate was run",
        "baseline_total": sum(row["baseline"]["any_tools_directory"] for row in data.values()),
        "repos": data,
        "operator_registry": operator_registry(roots["client"]),
    }


def archived(paths, name):
    return (
        PurePosixPath("tools", name) in paths
        and PurePosixPath("tools", "archive_legacy", name) in paths
    )
