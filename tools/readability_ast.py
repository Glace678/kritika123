# 【模块职责】解析 C 系与 Python 源码，输出可定位到源文件的编码规则问题。
# 【上游入口与下游输出】由 readability_lint 调用；向同一张问题表写入行号。
# 【线程模型与不变量】每份文件独立解析并统计真实符号，不运行被审计程序。
# 【安全修改指南】保持语言解析器固定版本，保留旧门禁的 AST 语义。
import ast
import collections
import functools
import importlib
import io
import re
import tokenize
from pathlib import Path
from tree_sitter import Language, Parser
from readability_phase18 import c_family, py_tree, limits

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
    "multi_ternary_lines",
    "empty_or_swallowing_catch",
    "single_impl_wrapper_interfaces",
    "oversize_files",
    "missing_chinese_header",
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
    if body_rows > 50:
        record(items, "long_functions", start)
    if depth > 3:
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
    c_family(tree, items, language)
    limits(source, active, items)
    for row, count in separators.items():
        if count > 1:
            record(items, "packed_lines", row)
    check_width(source.splitlines(), active, items)
    return tree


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
        py_tree(tree, items)
        limits(source, active, items)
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
