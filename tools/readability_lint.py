# 【模块职责】复核核心源码语法树和跨平台字节，生成不依赖自报的门禁统计。
# 【上游入口与下游输出】指定源码和基线或对照目录后，写独立报告并用退出码表示严格结论。
# 【线程模型与不变量】只读源码语法，PowerShell 一次解析每批脚本，禁止实际运行被检查脚本。
# 【安全修改指南】增设规则前先写反例和安全通过的用例，不能为清门禁缩窄真实覆盖。

#!/usr/bin/env python3
"""Measure the same grammar on a pinned Git tree and on the working tree.

The gate uses parsed control bodies and identifier tokens, never a grep for '?'.
Counts are nodes, except that multiple separators on the same line count once.
The companion complexity report measures code-token lines, not comment padding.
Requires Python 3.11+, the pinned Tree-sitter wheels, and PowerShell 5.1 or pwsh.
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

from readability_ast import (
    C_LANGUAGES, LANGUAGES, HARD, REVIEW, inspect_c_family, inspect_python, inventory, record,
)
from readability_powershell import inspect_powershell
from readability_phase18 import EmptyInterfaces, limits

BASE = "baf830a6d78d61e7dc578cee14247126fbe04c6c"


def verify_encoding(raw, suffix, items):
    if suffix == ".ps1" and not raw.startswith(b"\xef\xbb\xbf"):
        record(items, "platform_bytes", 1)
    if suffix == ".cmd" and not raw.isascii():
        record(items, "platform_bytes", 1)
    if re.search(rb"(?<!\r)\n|\r(?!\n)", raw):
        record(items, "platform_bytes", 1)


def scan(files):
    output = {}
    scripts = []
    interfaces = EmptyInterfaces()
    for path, raw in sorted(files.items()):
        suffix = Path(path).suffix.lower()
        if suffix not in LANGUAGES:
            continue
        issues = collections.defaultdict(list)
        output[path] = issues
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            record(issues, "syntax", 1)
            continue
        if suffix in C_LANGUAGES:
            tree = inspect_c_family(C_LANGUAGES[suffix], text, issues)
            interfaces.collect(path, C_LANGUAGES[suffix], tree)
        elif suffix == ".py":
            inspect_python(text, issues)
        else:
            verify_encoding(raw, suffix, issues)
            active = {
                i for i, line in enumerate(text.splitlines())
                if line.strip() and not line.lstrip().startswith(("#", "::", "REM ", "rem "))
            }
            limits(text, active, issues)
            if suffix == ".ps1":
                scripts.append({"path": path, "code": text})
    interfaces.report(output)
    inspect_powershell(scripts, output)
    details = {path: inventory(issues) for path, issues in output.items()}
    return summary(details)


def summary(details):
    totals = collections.Counter()
    for values in details.values():
        totals.update(values["counts"])
    return {"files": len(details), "total": dict(totals), "by_path": details}


def pinned_sources(root, ref):
    if not re.fullmatch(r"[a-f0-9]{40}", ref):
        raise ValueError("baseline must be a complete commit ID")
    archive = subprocess.check_output(["git", "archive", "--format=tar", ref], cwd=root)
    with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
        return {
            member.name: stream.extractfile(member).read()
            for member in stream
            if member.isfile() and Path(member.name).suffix.lower() in LANGUAGES
        }


def working_sources(root):
    files = {}
    if (root / ".git").exists():
        paths = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root
        )
        candidates = [root / os.fsdecode(value) for value in paths.split(b"\0") if value]
    else:
        candidates = list(root.rglob("*"))
    for path in candidates:
        if path.suffix.lower() in LANGUAGES and path.is_file() and not path.is_symlink():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    if not files:
        raise ValueError("empty source inventory")
    return files


# Reproduce the brief's physical-line census separately. This heuristic counts
# sibling conditionals too. It cannot certify correctness: the full grammar
# above always checks ALL files and even a single offence fails the main gate.
STRINGS = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')


def brief_scope(path):
    if path.startswith("server-source/src/"):
        return path.endswith(".java")
    return Path(path).suffix in {".cs", ".js", ".mjs", ".ps1", ".py"}


def brief_census(files, server):
    inspected = 0
    nested = {}
    packed = {}
    for name, data in files.items():
        if not brief_scope(name) or name.startswith("server-source/src/") != server:
            continue
        inspected += 1
        for raw in data.decode("utf-8-sig", errors="replace").splitlines():
            line = STRINGS.sub("", raw).strip()
            if line.startswith(("//", "*", "#")):
                continue
            if line.count("?") >= 2 and line.count(":") >= 2:
                nested[name] = nested.get(name, 0) + 1
            if line.count(";") >= 2 and not re.search(r"\bfor\s*\(", line):
                packed[name] = packed.get(name, 0) + 1
    concentrated = {name: count for name, count in packed.items() if count >= 3}
    return {
        "scope": "server-source/src/**/*.java" if server else "**/*.{py,cs,js,ps1}",
        "files": inspected,
        "ternary_rows": sum(nested.values()),
        "ternary_files": len(nested),
        "packed_rows_all": sum(packed.values()),
        "packed_files_all": len(packed),
        "packed_rows_files_with_at_least_three": sum(concentrated.values()),
        "packed_files_with_at_least_three": len(concentrated),
        "by_path_ternary": dict(sorted(nested.items())),
        "by_path_packed": dict(sorted(packed.items())),
    }


def audit(root, base, reference):
    original = working_sources(reference) if reference else pinned_sources(root, base)
    server = any(name.startswith("server-source/src/") for name in original)
    current = working_sources(root)
    before = scan(original)
    after = scan(current)
    missing = sorted(set(before["by_path"]) - set(after["by_path"]))
    checks = HARD + REVIEW
    count = sum(after["total"][key] for key in checks) + len(missing)
    return {
        "baseline": base,
        "metric_unit": "AST nodes, except packed_lines = distinct affected physical rows",
        "gate": checks,
        "manual_review": [
            "semantic clarity",
            "proof quality",
            "naming context beyond typed business objects",
        ],
        "brief_line_census": {
            "method": "Inferred physical-line metric; no exclusion in the AST gate above",
            "before": brief_census(original, server),
            "after": brief_census(current, server),
        },
        "before": before,
        "after": after,
        "missing_files": missing,
        "violations": count,
        "exit": int(count != 0),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--reference", type=Path, help="optional independent clean source tree")
    parser.add_argument(
        "--deep", action="store_true", help="compatibility spelling: all checks are always enforced"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = audit(args.root, args.base, args.reference)
    target = args.output or args.root / "READABILITY_AUDIT.json"
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    target.write_text(payload + "\n", encoding="utf-8", newline="\n")
    for phase in ("before", "after"):
        print(phase, report[phase]["files"], report[phase]["total"])
    print("violations", report["violations"])
    return report["exit"]


if __name__ == "__main__":
    sys.exit(main())
