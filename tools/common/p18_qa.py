"""【模块职责】串行复核双仓可读性，以及阶段三 60 门禁与 75 场景的同一轮实际证据。
【上游入口与下游输出】固定运行仓内 AST 工具；从指定证据根读文件，保留缺失/受阻/失败的区别。
【线程模型与不变量】不并发编译，不执行证据文档里的命令；模拟、静态与实机分列。
【安全修改指南】摘要只能证明字节一致，不能代替外部设备测试或把历史/自报成绩变成本轮实测。
"""

from collections import Counter
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

from .p18_files import digest
from .p18_shaders import new_stage

CLIENT = Path(__file__).resolve().parents[2]
BASES = {
    "client": "baf830a6d78d61e7dc578cee14247126fbe04c6c",
    "server": "0aabe0998a99464988816b4735070836d23e06c5",
}
WINCLOUD_LINT_BASES = {
    "client": "b03af370a2e11a6ffdb7fe6fc9f1639193e3b61f",
    "server": "6c792e87cc92664e2a1a5085481965c44a587482",
}
CASES = tuple(f"P18-G{i:02d}" for i in range(1, 61)) + tuple(
    f"S{i:02d}" for i in range(1, 76)
)
PHYSICAL = (
    {"P18-G36", "P18-G56", "S69"}
    | {f"P18-G{i}" for i in range(49, 53)}
    | {f"S{i}" for i in range(62, 67)}
)
PLATFORMS = {"physical", "simulator", "cross-build", "static", "local-runtime"}


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def checkouts(server):
    roots = {"client": CLIENT, "server": server.resolve(strict=True)}
    for side, root in roots.items():
        expected = "feat/p18-aether-immersion-" + side
        if git(root, "branch", "--show-current") != expected:
            raise ValueError("expected the Phase 18 " + side + " feature branch")
        if git(root, "cat-file", "-t", BASES[side]) != "commit":
            raise ValueError("missing the Phase 14 base for " + side)
    return roots


def phase22_ancestor(root, older, newer):
    check = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return check.returncode == 0


def published_feature(root, side, frozen):
    ref = "refs/heads/feat/p22-wincloud-" + side
    tracking = "refs/remotes/origin/feat/p22-wincloud-" + side
    cached = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", tracking],
                            capture_output=True, text=True, check=False)
    if cached.returncode == 0 and phase22_ancestor(root, frozen, cached.stdout.strip()):
        return
    # Detached published checkpoints may be ahead of the local tracking ref.
    # Read only the original feature ref; never fetch, reset or switch a checkout.
    try:
        remote = subprocess.run(
            ["git", "-C", str(root), "ls-remote", "--heads", "origin", ref],
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            capture_output=True, text=True, timeout=30, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("feature ref verification timed out: " + side) from error
    fields = remote.stdout.split()
    if (remote.returncode != 0 or len(fields) != 2 or fields[1] != ref
            or not re.fullmatch("[0-9a-f]{40}", fields[0])
            or not phase22_ancestor(root, frozen, fields[0])):
        raise ValueError("detached snapshot is not verified on the Phase 22 feature ref: " + side)


def detached_phase22(roots, frozen_heads):
    for side, expected in zip(("server", "client"), frozen_heads):
        root = roots[side]
        if (not re.fullmatch("[0-9a-f]{40}", expected)
                or git(root, "branch", "--show-current")
                or git(root, "rev-parse", "HEAD") != expected):
            raise ValueError("detached Phase 22 HEAD does not match the explicit SHA: " + side)
        if not phase22_ancestor(root, WINCLOUD_LINT_BASES[side], expected):
            raise ValueError("missing Phase 21 baseline ancestry: " + side)
        published_feature(root, side, expected)


def lint_pair(server, frozen_heads=None):
    """Allow either named paired features or explicit detached published checkpoints."""
    roots = {"client": CLIENT, "server": server.resolve(strict=True)}
    if frozen_heads is not None:
        detached_phase22(roots, frozen_heads)
        return roots, WINCLOUD_LINT_BASES
    if git(CLIENT, "branch", "--show-current") != "feat/p22-wincloud-client":
        return checkouts(server), BASES
    for side, root in roots.items():
        if git(root, "branch", "--show-current") != "feat/p22-wincloud-" + side:
            raise ValueError("mismatched Phase 22 feature branch: " + side)
        check = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor",
                                WINCLOUD_LINT_BASES[side], "HEAD"], check=False)
        if check.returncode:
            raise ValueError("missing Phase 21 baseline ancestry: " + side)
    return roots, WINCLOUD_LINT_BASES


def lint_reports(roots, output, bases=BASES, deep=False):
    results = {}
    for side, root in roots.items():
        target = output / (side + "-readability.json")
        command = [
            sys.executable,
            str(CLIENT / "tools" / "readability_lint.py"),
            "--root",
            str(root),
            "--base",
            bases[side],
            "--output",
            str(target),
        ]
        if deep:
            command.append("--deep")
        ret = subprocess.run(command, capture_output=True, text=True)
        if not target.is_file():
            detail = (ret.stderr or ret.stdout).strip().splitlines()
            raise ValueError(
                side
                + " linter did not produce a report: "
                + (detail[-1] if detail else "no output")
            )
        results[side] = {
            "exit_code": ret.returncode,
            "report": target.name,
            "sha256": digest(target),
        }
    return results


def run_lint(args):
    roots, bases = lint_pair(args.server_root, getattr(args, "phase22_detached_heads", None))
    if args.inventory_only:
        from .p18_ops_index import inventory

        result = inventory(roots, bases)
        with new_stage(args.output) as output:
            report = output / "P18_SCRIPT_INVENTORY.json"
            report.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return result
    with new_stage(args.output) as output:
        results = lint_reports(roots, output, bases, deep=bases == WINCLOUD_LINT_BASES)
    return {
        "scope": "both repositories, tracked source and working changes",
        "reports": results,
        "exit_code": int(any(row["exit_code"] for row in results.values())),
    }


def evidence_file(root, name):
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts or "\\" in name:
        raise ValueError("non-local evidence path")
    file = root.joinpath(*path.parts)
    if file.resolve() != file or not file.is_file():
        raise ValueError("missing or linked evidence file: " + name)
    return file


def read_json(root, name):
    file = evidence_file(root, name)
    if file.stat().st_size > 2 * 1024**2:
        raise ValueError("evidence JSON too large")
    return json.loads(file.read_text(encoding="utf-8"))


def audit_case(evidence, run, key):
    if not (evidence / "cases" / (key + ".json")).exists():
        return {"id": key, "outcome": "not_run"}
    row = read_json(evidence, "cases/" + key + ".json")
    if (
        row.get("id") != key
        or row.get("run_id") != run["run_id"]
        or row.get("heads") != run["heads"]
    ):
        raise ValueError("case belongs to a different build or run")
    outcome = row.get("outcome")
    if outcome in ("blocked", "failed", "not_run"):
        return {"id": key, "outcome": outcome, "reason": row.get("reason", "")}
    if (
        outcome not in ("passed", "partial")
        or not row.get("method")
        or not row.get("observed")
    ):
        raise ValueError("case lacks a measured observation and method")
    kind = row.get("kind")
    if kind not in PLATFORMS or (
        outcome == "passed" and key in PHYSICAL and kind != "physical"
    ):
        raise ValueError("evidence environment cannot support this claim")
    if kind == "physical" and not (row.get("device") and row.get("os")):
        raise ValueError("physical result lacks the exact device and OS")
    result = prove_artifacts(evidence, key, row)
    if outcome == "partial":
        result["outcome"] = "reported_partial_evidence_intact"
        result["reason"] = row.get("reason", "")
    return result


def prove_artifacts(evidence, key, row):
    files = row.get("artifacts", [])
    if not 1 <= len(files) <= 128:
        raise ValueError("no independent case output or too many artifacts")
    for item in files:
        proper = evidence_file(evidence, item["path"])
        if proper.stat().st_size == 0 or not re.fullmatch(
            "[0-9a-f]{64}", item["sha256"]
        ):
            raise ValueError("empty output or invalid digest")
        if digest(proper) != item["sha256"]:
            raise ValueError("raw artifact changed: " + item["path"])
    return {
        "id": key,
        "outcome": "reported_pass_evidence_intact",
        "kind": row["kind"],
        "files": len(files),
    }


def batch_results(evidence, run):
    reports = []
    for key in CASES:
        try:
            result = audit_case(evidence, run, key)
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"id": key, "outcome": "invalid_evidence", "reason": str(error)}
        reports.append(result)
    return reports


def wincloud_verification(args):
    workspace = args.win11_workspace.resolve(strict=True)
    if args.server_root or args.evidence or args.output:
        raise ValueError("choose the Windows gate or the historical evidence audit, not both")
    if (workspace / "kritika123").resolve(strict=True) != CLIENT:
        raise ValueError("workspace does not own this checkout")
    frozen_heads = getattr(args, "phase22_detached_heads", None)
    roots, bases = lint_pair(workspace / "kritika_zero", frozen_heads)
    if frozen_heads and any(git(root, "status", "--porcelain") for root in roots.values()):
        raise ValueError("native verification of an explicit detached pair requires clean checkouts")
    if bases != WINCLOUD_LINT_BASES:
        raise ValueError("the native verifier requires the paired Phase 22 branches")
    if not args.catalog or not args.catalog.is_dir():
        raise ValueError("supply --catalog for the read-only original XML directory")
    program = CLIENT / "tools" / "WIN11_ONECLICK_VERIFY.ps1"
    from win22_verify import scratch_parent

    catalog = args.catalog.resolve(strict=True)
    scratch = scratch_parent(args.scratch_root, workspace, catalog)
    command = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(program),
               "-Workspace", str(workspace), "-Catalog", str(catalog)]
    selection = {}
    if scratch is not None:
        command.extend(["-ScratchRoot", str(scratch)])
        selection["child_scratch_parent"] = str(scratch)
    if args.current_python:
        command.extend(["-PythonPath", sys.executable])
        selection["python_path"] = sys.executable
    if args.plan:
        return {"status": "plan_only_not_run", "entry": program.name, "quick": False, **selection}
    if sys.platform != "win32":
        raise ValueError("run native validation on Windows")
    completed = subprocess.run(command, cwd=workspace, check=False)
    return {"entry": program.name, "quick": False, "exit_code": completed.returncode,
            "scope": "read the printed verification receipt; partial or unrun gates exit nonzero"}


def verify(args):
    if args.win11_workspace:
        return wincloud_verification(args)
    if args.catalog or args.scratch_root or args.current_python or getattr(args, "phase22_detached_heads", None):
        raise ValueError("Windows-specific options require --win11-workspace")
    if args.plan:
        return {
            "status": "plan_only_not_run",
            "gate_ids": CASES[:60],
            "scenario_ids": CASES[60:],
            "source": "Phase 18 brief chapters 19 and 34",
        }
    if not all((args.server_root, args.evidence, args.output)):
        raise ValueError(
            "supply --server-root, --evidence and a new --output; --plan runs no gates"
        )
    roots = checkouts(args.server_root)
    evidence = args.evidence.resolve(strict=True)
    run = read_json(evidence, "P18_RUN.json")
    heads = {k: git(v, "rev-parse", "HEAD") for k, v in roots.items()}
    if not run.get("run_id") or run.get("heads") != heads:
        raise ValueError(
            "evidence for a different revision is not a final acceptance run"
        )
    with new_stage(args.output) as output:
        lint = lint_reports(roots, output)
        records = batch_results(evidence, run)
        totals = dict(Counter(r["outcome"] for r in records))
        okay = totals.get("reported_pass_evidence_intact", 0) == 135 and not any(
            v["exit_code"] for v in lint.values()
        )
        report = {
            "run_id": run["run_id"],
            "heads": heads,
            "lint": lint,
            "counts": totals,
            "cases": records,
            "exit_code": int(not okay),
            "scope": "local lint executed; submitted device/scene evidence audited, not recreated",
        }
        (output / "P18_VERIFICATION.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return {
        "counts": totals,
        "lint": lint,
        "exit_code": report["exit_code"],
        "scope": report["scope"],
    }


def detached_head_arguments(parser):
    parser.add_argument("--phase22-detached-heads", nargs=2, metavar=("SERVER_SHA", "CLIENT_SHA"),
                        help="explicit published detached Phase 22 server/client commit pair")


def qa_commands(commands):
    lint = commands.add_parser(
        "lint-all", help="串行运行两仓真实 AST 门禁；有违规就非零退出"
    )
    lint.add_argument("--server-root", type=Path, required=True)
    lint.add_argument("--output", type=Path, required=True)
    detached_head_arguments(lint)
    lint.add_argument(
        "--inventory-only",
        action="store_true",
        help="只盘点两仓 Git 脚本，不执行 AST 或终验",
    )
    lint.set_defaults(run=run_lint)
    check = commands.add_parser(
        "verify-all", help="阶段三执行双仓 AST，核对 60+75 项实际记录及原始证据"
    )
    check.add_argument("--plan", action="store_true")
    detached_head_arguments(check)
    check.add_argument("--win11-workspace", type=Path, help="在已配对的 Phase 22 双仓运行真实 Windows 总验")
    check.add_argument("--catalog", type=Path, help="明文 XML 基线；只读")
    check.add_argument("--scratch-root", type=Path, help="进程 TEMP 下现有的专属子进程暂存父目录，不移动回执")
    check.add_argument("--current-python", action="store_true", help="原生验收沿用当前 Python 环境")
    check.add_argument("--server-root", type=Path)
    check.add_argument("--evidence", type=Path)
    check.add_argument("--output", type=Path)
    check.set_defaults(run=verify)
