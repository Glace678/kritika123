"""【模块职责】比较真实 native Makefile 的直接依赖和实际编译器的递归头集合。
【上游入口与下游输出】两个实际共享库目标，使用 GNU Make 数据库和 GCC/Clang -MM。
【线程模型与不变量】只观察真实配方，不改 Makefile 或触碰现有产物，不预设依赖数量。
【安全修改指南】调用者需信任第一方工作树的配方；不运行用户归档中的程序。
"""

import argparse
import json
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LIBS = ("libkritika_phys_next.so", "libkritika_physics_next.so")
MARK = "ZENITH_NATIVE_DEPS"


def invoke(command, directory, allowed):
    result = subprocess.run(command, cwd=directory, text=True, capture_output=True, timeout=40)
    if result.returncode not in allowed:
        raise ValueError(f"{command[0]} returned {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def declared_prerequisites(directory, target, prefix):
    database = invoke(prefix + ["-qp", str(target)], directory, (0, 1))
    key = str(target) + ":"
    matches = [row[len(key):] for row in database.splitlines() if row.startswith(key)]
    if len(matches) != 1:
        raise ValueError("Expected one exact Make database row: " + key)
    regular = matches[0].partition("|")[0]
    return {directory / name for name in shlex.split(regular)}


def compiler_recipe(directory, target, prefix):
    recipe = invoke(prefix + ["-nB", str(target)], directory, (0,))
    found = []
    for line in recipe.splitlines():
        words = shlex.split(line)
        if "-shared" not in words or words[-2:] != ["-o", str(target)]:
            continue
        words.remove("-shared")
        found.append(words[:-2] + ["-MM", "-MT", MARK])
    if len(found) != 1:
        raise ValueError(f"Expected one real C++ shared link recipe: {target}")
    return found[0]


def actual_prerequisites(directory, target, prefix):
    command = compiler_recipe(directory, target, prefix)
    deps = invoke(command, directory, (0,)).replace("\\\n", " ")
    key = MARK + ":"
    lines = [line[len(key):] for line in deps.splitlines() if line.startswith(key)]
    if not lines:
        raise ValueError("Compiler did not emit dependency data")
    return {directory / name for line in lines for name in shlex.split(line)}


def audit(root, output):
    directory = root / "engine_physics_next"
    prefix = ["make", "--no-print-directory", f"OUT={output}"]
    report = {}
    for library in LIBS:
        target = output / library
        expected = {path.resolve(strict=True) for path in actual_prerequisites(directory, target, prefix)}
        declared = {path.resolve(strict=True) for path in declared_prerequisites(directory, target, prefix)}
        missing = sorted(path.relative_to(root).as_posix() for path in expected - declared)
        report[library] = {"compiled_dependencies": len(expected), "make_dependencies": len(declared),
                           "missing": missing}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True, help="Private absolute GNU Make output location")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_dir():
        parser.error("Create a private output directory first")
    try:
        report = audit(args.source.resolve(strict=True), out)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(2, str(error) + "\n")
    print(json.dumps(report, sort_keys=True))
    if any(item["missing"] for item in report.values()):
        parser.exit(1)


if __name__ == "__main__":
    main()
