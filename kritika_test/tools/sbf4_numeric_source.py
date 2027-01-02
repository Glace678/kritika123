# 【模块职责】判别二进制回读虽一致、但明文数值可能因旧解析器默认、截断或补位而失真的情况。
# 【上游入口与下游输出】回读器交入声明、原始词元和实际数值；只返回不含商业数据的原因名。
# 【线程模型与不变量】逐叶纯函数，不改原 XML 或旧热包，不能用“两个解析器同样取错”证明无损。
# 【安全修改指南】放行非标准输入前需另有原生读值证据；失败不是擅改配置或发明默认值的许可。
from collections import Counter
from decimal import Decimal
import re

from sbf4_decimal import unsigned_decimal_text
from sbf4_schema import BOOL_TYPES, INTEGER_FORMATS, VECTOR_ARITY

DEC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
BASE = re.compile(r"[+-]?0(?:[xX][0-9a-fA-F]+|[bB][01]+|[oO][0-7]+)")


NONZERO_MANTISSA = re.compile(r"^[+-]?[0.]*[1-9]")


def float_text(text):
    number = text[:-1].rstrip(" \t") if text[-1:] in ("f", "F") else text
    return DEC.fullmatch(number) is not None


def float_issue(text, stored):
    if not float_text(text):
        return "numeric_text_not_fully_consumed"
    # A wider Python float may itself be zero. Ignore exponent digits in "0e+48".
    if stored == 0.0 and NONZERO_MANTISSA.match(text):
        return "nonzero_float_rounded_to_zero"
    return None


def integer_issue(text, stored):
    # The common unsigned decimal spelling needs neither a general regex nor Decimal.
    # Keep long/Unicode tokens, prefixes, signs, exponents and fractions on the original exact path.
    if len(text) <= 20 and text.isascii() and text.isdecimal():
        return None if int(text, 10) == stored else "integer_truncated_or_wrapped"
    if BASE.fullmatch(text):
        expected = int(text, 0)
    elif float_text(text):
        expected = Decimal(text.rstrip("fF"))
    else:
        return "numeric_text_not_fully_consumed"
    if expected != stored:
        return "integer_truncated_or_wrapped"
    return None


def numeric_issue(kind, value, actual):
    text = value.strip()
    if not text:
        return "implicit_empty_number"
    if kind in VECTOR_ARITY:
        return vector_issue(kind, text, actual)
    if not actual:
        return "scalar_readback_component_count"
    if len(actual) != 1:
        return "scalar_with_multiple_components"
    if kind in BOOL_TYPES:
        token = text.casefold()
        if token not in ("true", "false", "0", "1"):
            return "implicit_boolean"
        expected = token in ("true", "1")
        return None if actual[0] == expected else "boolean_readback_value"
    if kind in INTEGER_FORMATS:
        if INTEGER_FORMATS[kind][1] is not None:
            text = unsigned_decimal_text(text)
        return integer_issue(text, actual[0])
    return float_issue(text, actual[0])


def opaque_class_palette_rgb(value):
    # On the exact original ClassInfo palette paths, native float3 is RGB. The only witnessed
    # fourth source token is literal 1 (opaque); variable values and other spellings stay refused.
    text = value.strip()
    if text.startswith("(") and text.endswith(")"):
        parts = text[1:-1].split(",")
        if len(parts) == 4 and parts[3].strip() == "1":
            return "(" + ",".join(parts[:3]) + ")"
    return None


def vector_issue(kind, text, actual):
    if not (text.startswith("(") and text.endswith(")")):
        return "implicit_vector_components"
    count = VECTOR_ARITY[kind]
    if len(actual) != count:
        return "vector_readback_component_count"
    parts = [word.strip() for word in text[1:-1].split(",")]
    # The SBF4 tuple grammar has one optional final separator after all declared components.
    if len(parts) == count + 1 and parts[-1] == "":
        parts.pop()
    if len(parts) != count or not all(parts):
        return "implicit_or_discarded_vector_components"
    for word, scalar in zip(parts, actual):
        if kind == "int2":
            issue = integer_issue(word, scalar)
        else:
            issue = float_issue(word, scalar)
        if issue:
            return issue
    return None

class SourceReview(Counter):
    """Count every issue, retaining only bounded schema locations, never the original scalar text."""

    def __init__(self):
        super().__init__()
        self.examples = []
        self.normalizations = Counter()
        self.type_normalizations = Counter()
        self.seen = set()
        self.pending_nodes = {}

    def locate(self, issue, scope, element, kind, occurrence):
        tag = element.tag
        marker = (issue, scope.parent_tag, scope.parent_type, tag, kind)
        if len(self.examples) >= 12 or marker in self.seen:
            return
        self.seen.add(marker)
        example = {
            "issue": issue, "parent": scope.parent_tag, "parent_type": scope.parent_type,
            "field": tag, "type": kind, "child_ordinal_1based": occurrence,
        }
        self.examples.append(example)
        self.pending_nodes[element] = example

    def trace_refused_leaves(self, root):
        """Resolve only retained refusals. A successful full catalog never builds an XML path."""
        if not self.pending_nodes:
            return
        trail = []
        remaining = [iter(enumerate(root, 1))]
        while remaining:
            for ordinal, child in remaining[-1]:
                sample = self.pending_nodes.pop(child, None)
                if sample is not None:
                    steps = [{"element": label, "child_index": index} for label, index in trail]
                    steps.append({"element": child.tag, "child_index": ordinal})
                    sample["source_path"] = {"root": root.tag, "steps": steps}
                    if not self.pending_nodes:
                        return
                elif len(child):
                    # Keep only ancestor containers, never a tuple per ordinary leaf.
                    trail.append((child.tag, ordinal))
                    remaining.append(iter(enumerate(child, 1)))
                    break
            else:
                # This container ran out of children: resume its parent.
                remaining.pop()
                if trail:
                    trail.pop()


class UnresolvedSourceContract(ValueError):
    def __init__(self, review):
        self.issues = dict(sorted(review.items()))
        self.examples = review.examples
        self.normalizations = dict(review.normalizations)
        self.type_normalizations = dict(review.type_normalizations)
        super().__init__(f"numeric source needs native evidence: {self.issues}")

    def first_location(self):
        """Point the CLI to the source node without exposing its scalar value."""
        for example in self.examples:
            path = example.get("source_path")
            if path:
                steps = "/".join(f"{step['element']}[{step['child_index']}]" for step in path["steps"])
                return f"First refused field: {path['root']}/{steps} ({example['type']}: {example['issue']})"
        return None
