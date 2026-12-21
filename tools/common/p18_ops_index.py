"""【模块职责】统计两个固定基线与当前特性分支的历史工具，不把文件数算作运维子命令。
【上游入口与下游输出】lint-all 的可选清册读取 Git 跟踪路径，只给出数量和被核实的转发入口。
【线程模型与不变量】只读两仓树，不加载或执行发现的脚本，不跟随路径和符号链接。
【安全修改指南】只登记一一核对过的归档；不能为达到蓝图的数字而重分类或删除实际工具。
"""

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


def inventory(roots, bases):
    data = {}
    for side, root in roots.items():
        before = grouped_names(root, bases[side])
        current = grouped_names(root, "HEAD")
        pairs = [name for name in ARCHIVE[side] if archived(current, name)]
        data[side] = {
            "baseline": counts(before),
            "feature_head": counts(current),
            "verified_forwarder_names_present": pairs,
        }
    return {
        "scope": "tracked .py/.ps1 below any directory named tools; not the number of operating commands",
        "mode": "inventory only; no repository script was executed and no acceptance gate was run",
        "baseline_total": sum(row["baseline"]["any_tools_directory"] for row in data.values()),
        "repos": data,
    }


def archived(paths, name):
    return (
        PurePosixPath("tools", name) in paths
        and PurePosixPath("tools", "archive_legacy", name) in paths
    )
