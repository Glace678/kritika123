# 【职责】解析自有 SBF4 的十进制数，区别已声明的整数与浮点字段。
# 【上下游】字段编码与校验共用原词元；输出数值，实际字节仍由各自的游标负责。
# 【不变量】整数科学记数必须精确整除且可放入受支持的 64 位域；不猜测缺位、无限大或类型。
# 【修改指南】改变词法时用规范十进制、逐字节回读及不应发布的反例同时检查。
from decimal import Decimal, InvalidOperation
import math
import re

FLOAT_LEAD_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
STRIP_NUMERIC = re.compile(r"[\u202a-\u202e\ufeff\s]+")
DECIMAL_INTEGER = re.compile(r"[+-]?[0-9]+")
UNSIGNED_LITERAL = re.compile(r"(0|[1-9][0-9]{0,19})[uU]")
SIGNED_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.[0-9]+[fF]?|[0-9]+[fF])")
# These decimal-point forms are integers without inventing or dropping any fractional digit.
INTEGRAL_POINT = re.compile(r"[+-]?(?:[0-9]+[.]|[.]0+)[fF]?")
EXACT_EXPONENT = re.compile(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)[eE][+-]?[0-9]+[fF]?")


def vector_problem(text, body, parts, expected):
    if not text:
        return "empty_value"
    if not text.startswith("("):
        return "missing_open_parenthesis"
    if not text.endswith(")"):
        return "missing_close_parenthesis"
    if "(" in body or ")" in body:
        return "extra_parenthesis"
    if any(not word.strip() for word in parts):
        return "empty_component"
    if len(parts) != expected:
        return "wrong_component_count"
    return "invalid_component_spelling"


class InvalidVectorSpelling(ValueError):
    """A refused vector's component shape, without retaining its source text."""

    def __init__(self, kind, value, expected):
        super().__init__(f"Unrecognized {kind} vector spelling")
        text = value.strip()
        body = text.removeprefix("(").removesuffix(")")
        parts = body.split(",") if body else []
        self.shape = {"expected_components": expected, "observed_components": len(parts),
                      "problem": vector_problem(text, body, parts, expected)}


def unsigned_decimal_text(text):
    """Only an explicitly unsigned field can use this canonical decimal C-family spelling."""
    if not text.rstrip().endswith(("U", "u")):
        return text
    literal = UNSIGNED_LITERAL.fullmatch(text.strip())
    return literal[1] if literal else text  # No octal ambiguity, sign, fraction or discarded tail.


def exponent_integer(text):
    """Reject a fractional or huge value before allocating any unbounded integer."""
    try:
        number = Decimal(text.rstrip("fF"))
    except InvalidOperation as error:
        raise ValueError("Unrepresentable exponent in integer field") from error
    if number < -(1 << 63) or number > (1 << 64) - 1 or number != number.to_integral_value():
        raise ValueError("Scientific notation is not an exactly representable SBF4 integer")
    return int(number)


def as_float(text: str) -> float:
    value = STRIP_NUMERIC.sub("", text)
    if not value:
        return 0.0
    if value.endswith(("f", "F")) and len(value) > 1 and (value[-2].isdigit() or value[-2] == "."):
        value = value[:-1]
    try:
        return float(value)
    except ValueError:
        match = FLOAT_LEAD_RE.match(value)
        if match:
            return float(match[0])
        raise ValueError("Unrecognized float spelling") from None


def as_float32(text: str) -> float:
    """Resolve the original decimal, not an intervening double, at an exact float32 midpoint."""
    value = as_float(text)
    magnitude = abs(value)
    if magnitude <= 16777216.0 and value.is_integer():
        return value  # All these integers, including signed zero, already fit exactly.
    if not 0.0 < magnitude < 2.0**128:
        return value
    fraction, exponent = math.frexp(magnitude)
    # In twice the float32 spacing, odd integers are exact halfway points.
    steps = math.ldexp(fraction, 25) if exponent >= -125 else math.ldexp(magnitude, 150)
    if not steps.is_integer() or int(steps) % 2 == 0:
        return value
    number = text.strip()
    if number.endswith(("f", "F")):
        number = number[:-1].rstrip()
    if not FLOAT_LEAD_RE.fullmatch(number):
        return value  # The ordinary source audit still refuses ambiguous spellings.
    authored = Decimal(number)
    halfway = Decimal.from_float(value)
    if authored == halfway:
        return value  # The ordinary pack operation supplies ties-to-even.
    return math.nextafter(value, math.inf if authored > halfway else -math.inf)


def as_int(text: str) -> int:
    value = STRIP_NUMERIC.sub("", text)
    if not value:
        return 0
    if DECIMAL_INTEGER.fullmatch(value):
        return int(value, 10)
    if SIGNED_DECIMAL.fullmatch(value):
        return int(Decimal(value.rstrip("fF")))
    if INTEGRAL_POINT.fullmatch(value):
        number = Decimal(value.rstrip("fF"))
        if not -(1 << 63) <= number <= (1 << 64) - 1:
            raise ValueError("Integral decimal point is outside supported SBF4 widths")
        return int(number)
    if EXACT_EXPONENT.fullmatch(value):
        return exponent_integer(value)
    try:
        return int(value, 0)
    except ValueError:
        raise ValueError("Unrecognized integer spelling") from None


def finite_values(values: tuple) -> bool:
    return all(not isinstance(value, float) or math.isfinite(value) for value in values)
