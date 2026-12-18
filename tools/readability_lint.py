# 【模块职责】复核核心源码语法树和跨平台字节，生成不依赖自报的十三项统计。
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
import ast
import collections
import functools
import importlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tokenize

from tree_sitter import Language, Parser

BASE = "4b4a919868917f8e1240dc0219d9cd5eaffd2743"
C_LANGUAGES = {
    ".java": "java",
    ".cs": "c_sharp",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".h": "cpp",
}
LANGUAGES = set(C_LANGUAGES) | {".py", ".ps1", ".cmd"}
BRANCH = {"conditional_expression", "ternary_expression"}
FOR_TYPES = {"for_statement", "for_range_loop", "for_in_statement", "enhanced_for_statement"}
LOOPS = FOR_TYPES | {"while_statement", "do_statement", "foreach_statement"}
CONTROLS = LOOPS | {
    "if_statement",
    "try_statement",
    "try_with_resources_statement",
    "switch_statement",
    "switch_expression",
    "catch_clause",
    "finally_clause",
}
FUNCTIONS = {
    "method_declaration",
    "constructor_declaration",
    "compact_constructor_declaration",
    "function_declaration",
    "function_definition",
    "method_definition",
    "function_expression",
    "local_function_statement",
    "arrow_function",
}
BLOCKS = {"block", "compound_statement", "statement_block"}
BUSINESS = re.compile(
    r"\b(Session|Connection|Database|PreparedStatement|ResultSet|Zone|GameContext|Packet|"
    r"ConnectionManager|HttpWebRequest|TextBox|Button|HttpWebResponse|StreamReader|StreamWriter)\b"
)
LEGACY = re.compile(r"var[0-9]+x*")
HARD = (
    "nested_ternaries",
    "packed_lines",
    "decompiler_names",
    "control_bodies",
    "business_initials",
    "nested_lists",
    "syntax",
    "platform_bytes",
    "powershell_grammar",
    "token_spacing",
)
REVIEW = ("long_functions", "excess_depth", "long_code_lines")


def record(items, category, row):
    items[category].append(int(row))


def inventory(items):
    rows = {name: sorted(values) for name, values in sorted(items.items()) if values}
    counts = {name: len(rows.get(name, [])) for name in HARD + REVIEW}
    return {"counts": counts, "rows": rows}


def check_width(lines, active, items):
    for row in sorted(active):
        if row < 1 or row > len(lines):
            continue
        text = lines[row - 1]
        if len(text.expandtabs(4)) <= 115:
            continue
        if re.search(
            r"https?://|\b(SELECT|INSERT INTO|DELETE FROM|UPDATE|CREATE TABLE|ALTER TABLE)\b",
            text,
            re.I,
        ):
            continue
        if text.lstrip().startswith(("//", "/*", "*", "#")):
            continue
        record(items, "long_code_lines", row)


def check_function(items, start, end, active, depth):
    body_rows = sum(row in active for row in range(start, end + 1))
    if body_rows > 60:
        record(items, "long_functions", start)
    if depth > 4:
        record(items, "excess_depth", start)


@functools.cache
def grammar(language):
    module = importlib.import_module("tree_sitter_" + language)
    return Parser(Language(module.language()))


def inside_header(token):
    ancestor = token.parent
    while ancestor is not None:
        if ancestor.type in FOR_TYPES:
            body = ancestor.child_by_field_name("body")
            return body is not None and token.end_byte <= body.start_byte
        if ancestor.type in BLOCKS:
            return False
        ancestor = ancestor.parent
    return False


def control_bodies(node):
    if node.type == "if_statement":
        for branch in ("consequence", "alternative"):
            body = node.child_by_field_name(branch)
            if body is None:
                continue
            if body.type == "else_clause":
                body = body.named_children[-1]
            if branch == "alternative" and body.type == "if_statement":
                continue
            yield body
    elif node.type in LOOPS:
        yield node.child_by_field_name("body")
    elif node.type in CONTROLS:
        yield from (child for child in node.named_children if child.type in BLOCKS)


def check_body(body, items):
    if body is None:
        return
    children = [child for child in body.named_children if "comment" not in child.type]
    not_braced = body.type not in BLOCKS
    packed = children and (
        children[0].start_point.row == body.start_point.row
        or children[-1].end_point.row == body.end_point.row
    )
    if not_braced or packed:
        record(items, "control_bodies", body.start_point.row + 1)


def check_business(node, items):
    if node.type not in {
        "formal_parameter",
        "parameter",
        "local_variable_declaration",
        "variable_declaration",
        "resource",
        "enhanced_for_statement",
    }:
        return
    datatype = node.child_by_field_name("type")
    if not datatype or not BUSINESS.fullmatch(datatype.text.decode().split(".")[-1]):
        return
    for candidate in (node, *node.named_children):
        key = candidate.child_by_field_name("name")
        if key is not None and len(key.text) == 1:
            record(items, "business_initials", key.start_point.row + 1)


def check_padding(node, row, items):
    if node.type in {"assignment_expression", "assignment_operator", "binary_expression"}:
        operator = node.child_by_field_name("operator")
        if operator is None:
            return
        position = operator.start_byte - node.start_byte
        end = operator.end_byte - node.start_byte
        snippet = node.text
        if not snippet[position - 1 : position].isspace() or not snippet[end : end + 1].isspace():
            record(items, "token_spacing", operator.start_point.row + 1)
        return
    if node.type not in {",", "if", "for", "while", "switch", "catch"}:
        return
    following = node.next_sibling
    if following is None or following.type in {"]", ")", "}"}:
        return
    if node.end_byte == following.start_byte:
        record(items, "token_spacing", row)


def count_leaf(node, active, separators, row):
    if node.type == ";" and not inside_header(node):
        separators[row] += 1
    if node.type not in {"{", "}", "(", ")", "[", "]", ";", ","} and "comment" not in node.type:
        active.add(row)


def visit_node(node, items, active, separators, ternary_depth=0):
    row = node.start_point.row + 1
    check_padding(node, row, items)
    if node.is_missing or node.is_error:
        record(items, "syntax", row)
    if not node.child_count:
        count_leaf(node, active, separators, row)
        if node.type == "identifier" and LEGACY.fullmatch(node.text.decode()):
            record(items, "decompiler_names", row)
        return 0
    if node.type in BRANCH:
        if ternary_depth:
            record(items, "nested_ternaries", row)
        ternary_depth += 1
    for body in control_bodies(node):
        check_body(body, items)
    check_business(node, items)
    child_depth = max(
        visit_node(child, items, active, separators, ternary_depth) for child in node.children
    )
    if node.type in FUNCTIONS:
        check_function(items, row, node.end_point.row + 1, active, child_depth)
        return 0
    chained = node.type == "if_statement" and node.parent.type in {"if_statement", "else_clause"}
    return child_depth + int(node.type in CONTROLS and not chained)


def inspect_c_family(language, source, items):
    tree = grammar(language).parse(source.encode())
    active = set()
    separators = collections.Counter()
    visit_node(tree.root_node, items, active, separators)
    for row, count in separators.items():
        if count > 1:
            record(items, "packed_lines", row)
    check_width(source.splitlines(), active, items)


def python_tokens(source, items):
    skip = {
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.ENDMARKER,
        tokenize.COMMENT,
    }
    active = set()
    packed = set()
    previous = None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in skip:
            continue
        row = token.start[0]
        if (
            previous
            and previous.type == tokenize.OP
            and previous.string == ";"
            and previous.start[0] == row
        ):
            packed.add(row)
        if token.type == tokenize.OP and token.string == ",":
            after = token.line[token.end[1] : token.end[1] + 1]
            if after and not after.isspace() and after not in ")]}":
                record(items, "token_spacing", row)
        if token.type == tokenize.NAME and LEGACY.fullmatch(token.string):
            record(items, "decompiler_names", row)
        if token.string not in {"[", "]", "{", "}", "(", ")", ",", ";"}:
            active.add(row)
        previous = token
    return active, packed


def python_node(node, items, active, packed, depth=0, lists=0):
    if isinstance(node, ast.IfExp):
        if depth:
            record(items, "nested_ternaries", node.lineno)
        depth += 1
    if isinstance(node, ast.ListComp):
        if len(node.generators) > 1 or lists:
            record(items, "nested_lists", node.lineno)
        lists += 1
    statements = getattr(node, "body", None)
    if isinstance(statements, list) and statements and hasattr(node, "lineno"):
        if statements[0].lineno == node.lineno:
            packed.add(node.lineno)
    child_depth = max(
        (
            python_node(child, items, active, packed, depth, lists)
            for child in ast.iter_child_nodes(node)
        ),
        default=0,
    )
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        check_function(items, node.lineno, node.end_lineno, active, child_depth)
        return 0
    controls = (
        ast.If,
        ast.For,
        ast.While,
        ast.With,
        ast.Try,
        ast.Match,
        ast.AsyncWith,
        ast.AsyncFor,
    )
    return child_depth + int(isinstance(node, controls))


def check_python_operators(nodes, lines, items):
    for node in nodes:
        if not isinstance(node, ast.BinOp) or isinstance(node.op, ast.Pow):
            continue
        if node.left.end_lineno != node.right.lineno:
            continue
        # Python AST columns index bytes, not characters. Preserve Unicode offsets.
        row = node.right.lineno
        line = lines[row - 1].encode("utf-8")
        gap = line[node.left.end_col_offset : node.right.col_offset]
        gap = gap.lstrip(b")").rstrip(b"(")
        if not gap[:1].isspace() or not gap[-1:].isspace():
            record(items, "token_spacing", row)


def inspect_python(source, items):
    try:
        tree = ast.parse(source)
        active, packed = python_tokens(source, items)
        python_node(tree, items, active, packed)
        lines = source.splitlines()
        statements = {node.lineno for node in ast.walk(tree) if isinstance(node, ast.stmt)}
        for line in statements:
            text = lines[line - 1]
            if re.match(r"^\s*(?:else|finally)\s*:\s*[^\s#]", text):
                packed.add(line)
        check_python_operators(ast.walk(tree), source.splitlines(), items)
        items["packed_lines"].extend(sorted(packed))
        check_width(source.splitlines(), active, items)
    except (SyntaxError, tokenize.TokenError) as error:
        record(items, "syntax", getattr(error, "lineno", 1) or 1)


def verify_encoding(raw, suffix, items):
    if suffix == ".ps1" and not raw.startswith(b"\xef\xbb\xbf"):
        record(items, "platform_bytes", 1)
    if suffix == ".cmd" and not raw.isascii():
        record(items, "platform_bytes", 1)
    if re.search(rb"(?<!\r)\n|\r(?!\n)", raw):
        record(items, "platform_bytes", 1)


# ParseInput inspects syntax only. It never dot-sources or executes any project file.
POWERSHELL = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Console]::InputEncoding
$files = [Console]::In.ReadToEnd() | ConvertFrom-Json
$modernKinds = 'QuestionQuestion','QuestionQuestionEquals','QuestionDot','QuestionLBracket','AndAnd','OrOr'
$ignored = @('Comment', 'NewLine', 'EndOfInput', 'LineContinuation', 'Semi',
    'LCurly', 'RCurly', 'AtCurly', 'LParen', 'RParen', 'AtParen', 'LBracket', 'RBracket', 'Comma')
$controlTypes = @('IfStatementAst', 'ForStatementAst', 'ForEachStatementAst',
    'WhileStatementAst', 'DoWhileStatementAst', 'DoUntilStatementAst',
    'TryStatementAst', 'CatchClauseAst', 'SwitchStatementAst', 'TrapStatementAst')
function Get-NodeDepth($node, $functionScope) {
    $depth = 0
    $cursor = $node
    while ($cursor -and $cursor -ne $functionScope) {
        $kind = $cursor.GetType().Name
        if ($kind -eq 'FunctionDefinitionAst') {
            break
        }
        if ($controlTypes -contains $kind) {
            $depth += 1
        }
        $cursor = $cursor.Parent
    }
    return $depth
}
function Nearest-Function($node) {
    $cursor = $node.Parent
    while ($cursor) {
        if ($cursor -is [Management.Automation.Language.FunctionDefinitionAst]) {
            return $cursor
        }
        $cursor = $cursor.Parent
    }
    return $null
}
foreach ($file in $files) {
    $tokens = $null
    $err = $null
    $tree = [Management.Automation.Language.Parser]::ParseInput($file.code,[ref]$tokens,[ref]$err)
    $loops = $tree.FindAll({param($node) $node -is [Management.Automation.Language.ForStatementAst]},$true)
    $ternary = $tree.FindAll({param($node) $node.GetType().Name -eq 'TernaryExpressionAst'},$true)
    $modern = @($tokens | Where-Object { $modernKinds -contains $_.Kind.ToString() })
    $syntax = @($err | ForEach-Object {$_.Extent.StartLineNumber})
    $modernErr = @($err | Where-Object {
        $_.Extent.StartScriptPosition.Line -match '\?\?=|\?\?|\?\.|\?\[|&&|\|\|'
    } | ForEach-Object {$_.Extent.StartLineNumber})
    $forbidden = @($modern + @($ternary) | ForEach-Object {$_.Extent.StartLineNumber})
    $forbidden = @($forbidden + $modernErr | Sort-Object -Unique)
    $packed = @()
    for ($i = 0; $i -lt $tokens.Length - 1; $i++) {
        $token = $tokens[$i]
        if ($token.Kind.ToString() -ne 'Semi') { continue }
        if ($tokens[$i+1].Kind.ToString() -in 'Comment','NewLine','RCurly','EndOfInput') { continue }
        $inHeader = $false
        foreach ($loop in $loops) {
            if ($token.Extent.StartOffset -ge $loop.Extent.StartOffset -and
                $token.Extent.EndOffset -le $loop.Body.Extent.StartOffset) {
                $inHeader = $true
            }
        }
        if (-not $inHeader) { $packed += $token.Extent.StartLineNumber }
    }
    $active = [Collections.Generic.HashSet[int]]::new()
    foreach ($token in $tokens) {
        if ($ignored -notcontains $token.Kind.ToString()) {
            [void]$active.Add($token.Extent.StartLineNumber)
        }
    }
    $lines = $file.code -split '\r?\n'
    $wide = @()
    foreach ($row in $active) {
        $text = $lines[$row - 1].Replace("`t", '    ')
        if ($text.Length -gt 115 -and $text -notmatch 'https?://|\b(SELECT|INSERT INTO|DELETE FROM|UPDATE|CREATE TABLE|ALTER TABLE)\b') {
            $wide += $row
        }
    }
    $long = @()
    $deep = @()
    $functions = $tree.FindAll({ param($item) $item -is [Management.Automation.Language.FunctionDefinitionAst] }, $true)
    foreach ($function in $functions) {
        $count = 0
        for ($row = $function.Extent.StartLineNumber; $row -le $function.Extent.EndLineNumber; $row++) {
            if ($active.Contains($row)) {
                $count += 1
            }
        }
        if ($count -gt 60) {
            $long += $function.Extent.StartLineNumber
        }
    }
    foreach ($node in $tree.FindAll({ param($item) $controlTypes -contains $item.GetType().Name }, $true)) {
        $scope = Nearest-Function $node
        if ((Get-NodeDepth $node $scope) -gt 4) {
            if ($scope) {
                $deep += $scope.Extent.StartLineNumber
            } else {
                $deep += $node.Extent.StartLineNumber
            }
        }
    }
    $answer = @{
        path = $file.path
        syntax = $syntax
        packed_lines = @($packed | Sort-Object -Unique)
        powershell_grammar = $forbidden
        long_code_lines = @($wide | Sort-Object -Unique)
        long_functions = @($long | Sort-Object -Unique)
        excess_depth = @($deep | Sort-Object -Unique)
    }
    $answer | ConvertTo-Json -Compress
}
"""


def inspect_powershell(files, results):
    if not files:
        return
    runtime = shutil.which("pwsh") or shutil.which("powershell")
    if not runtime:
        raise RuntimeError("PowerShell is required; refusing a partial pass")
    cmd = [runtime, "-NonInteractive", "-NoProfile", "-Command", POWERSHELL]
    result = subprocess.run(
        cmd, input=json.dumps(files), capture_output=True, encoding="utf-8", check=True
    )
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    if len(rows) != len(files):
        raise RuntimeError("incomplete PowerShell parser output")
    for row in rows:
        name = row.pop("path")
        for kind, values in row.items():
            results[name][kind].extend(values)


def scan(files):
    output = {}
    scripts = []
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
            inspect_c_family(C_LANGUAGES[suffix], text, issues)
        elif suffix == ".py":
            inspect_python(text, issues)
        else:
            verify_encoding(raw, suffix, issues)
            if suffix == ".ps1":
                scripts.append({"path": path, "code": text})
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
