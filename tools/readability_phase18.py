# 【模块职责】补充 Phase 18 的文件长度、同一行条件式、异常吞错和空接口审查。
# 【上游入口与下游输出】由 readability_lint 传入语法树，按源路径返回违规行。
# 【线程模型与不变量】每次审计独立持有索引；注释、字符串里的符号不算运算符。
# 【安全修改指南】添加规则先用最短的真反例，不缩小现有文件范围。
"""Source-level checks which complement the language-specific grammar visitors."""

from collections import Counter, defaultdict
import ast
import re

CONDITIONAL = {"conditional_expression", "ternary_expression"}
BROAD = re.compile(r"\b(Exception|Throwable|BaseException|Error)\b|\.\.\.")
DEFAULTS = {
    "return",
    "returnnull",
    "returnfalse",
    "return0",
    'return""',
    "returndefault",
    "returnundefined",
}


def walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def statements(block):
    if block is None:
        return []
    return [child for child in block.named_children if "comment" not in child.type]


def catches_default(node, language):
    block = node.child_by_field_name("body")
    if block is None:
        block = next(
            (x for x in node.named_children if x.type in {"block", "compound_statement"}), None
        )
    if block is None:
        return False
    children = statements(block)
    if not children:
        return True
    if len(children) != 1 or children[0].type != "return_statement":
        return False
    sig = node.text[: block.start_byte - node.start_byte].decode()
    broad = language == "javascript" or BROAD.search(sig) or re.fullmatch(r"\s*catch\s*", sig)
    ret = re.sub(r"[\s;]", "", children[0].text.decode())
    return bool(broad and ret in DEFAULTS)


def add_multi(items, rows):
    items["multi_ternary_lines"].extend(sorted(row for row, count in rows.items() if count > 1))


def c_family(tree, items, language):
    rows = Counter()
    for node in walk(tree.root_node):
        if node.type in CONDITIONAL:
            token = next((child for child in node.children if child.type == "?"), None)
            if token is not None:
                rows[token.start_point.row + 1] += 1
        if node.type == "catch_clause" and catches_default(node, language):
            items["empty_or_swallowing_catch"].append(node.start_point.row + 1)
    add_multi(items, rows)


def py_tree(tree, items):
    rows = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.IfExp):
            rows[node.test.lineno] += 1
        if not isinstance(node, ast.ExceptHandler) or len(node.body) != 1:
            continue
        body = node.body[0]
        broad = node.type is None or ast.unparse(node.type) in {"Exception", "BaseException"}
        if isinstance(body, ast.Pass) or (broad and constant_fallback(body)):
            items["empty_or_swallowing_catch"].append(node.lineno)
    add_multi(items, rows)


def constant_fallback(body):
    if not isinstance(body, ast.Return):
        return False
    if body.value is None:
        return True
    return isinstance(body.value, ast.Constant) and body.value.value in (None, False, 0, "")


def name_of(node):
    return node.text.decode("utf-8") if node is not None else ""


def names_in_base(node):
    for child in node.named_children:
        if child.type == "type_list":
            yield from names_in_base(child)
        else:
            yield name_of(child).split("<", 1)[0].strip().split(".")[-1]


class EmptyInterfaces:
    """Only report uniquely named empty interfaces, never ambiguous cross-file types."""

    def __init__(self):
        self.declared = defaultdict(list)
        self.impl = defaultdict(set)

    def collect(self, path, language, tree):
        if language not in {"java", "c_sharp"}:
            return
        for node in walk(tree.root_node):
            name = name_of(node.child_by_field_name("name"))
            if node.type == "interface_declaration":
                empty = not statements(node.child_by_field_name("body"))
                self.declared[language, name].append((path, node.start_point.row + 1, empty))
            if node.type == "class_declaration":
                self.add_implementations(path, language, node)

    def add_implementations(self, path, language, node):
        for base in node.named_children:
            if base.type not in {"super_interfaces", "base_list"}:
                continue
            for parent in names_in_base(base):
                self.impl[language, parent].add((path, node.start_byte))

    def report(self, output):
        for key, declarations in self.declared.items():
            if len(declarations) != 1 or len(self.impl[key]) != 1:
                continue
            path, row, empty = declarations[0]
            if empty:
                output[path]["single_impl_wrapper_interfaces"].append(row)


def limits(source, active, items, ascii_only=False):
    leading = [s for s in source.splitlines()[:8] if s.strip() and not s.startswith("#!")]
    exempt = any("DATA-TABLE-EXEMPT" in s for s in leading[:4])
    if len(active) > 450 and not exempt:
        items["oversize_files"].append(1)
    if ascii_only:
        header_ok = len(leading) >= 4 and all(
            s.lstrip().startswith(("::", "REM ", "rem ")) for s in leading[:4]
        )
    else:
        header_ok = len(leading) >= 4 and all(
            re.search(r"[\u3400-\u9fff]", s) for s in leading[:4]
        )
    if not header_ok:
        items["missing_chinese_header"].append(1)
