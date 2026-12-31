# 【模块职责】解释离线公式的有限声明、表达式以及条件语句。
# 【上下游】读取自有公式字符串，供既有经济公式对照验证调用。
# 【不变量】只执行有限公式语法；未知调用拒绝，条件语句作用域和返回规则不变。
# 【验证】运行 verify-overlay-parity.py --self-test 及分支、作用域、语法拒绝对照。
"""Small non-executing-host interpreter for the straight-line game formula dialect.

Only declarations, assignments, if/return, literal tables and allowlisted scalar
builtins are admitted. No imports, bytecode, eval, file/OS APIs, mutation of
initialized tables, loops or arbitrary object lookup. Unknown syntax is an error.
"""

import math
import operator
import re

_TOKEN = re.compile(
    (
        '--\\[\\[.*?\\]\\]|--[^\\r\\n]*|\\s+|[A-Za-z_][A-Za-z_0-9]*|\\d+(?:\\.\\d+)?|"(?:\\\\.|[^"\\\\])*"|'
        "'(?:\\\\.|[^'\\\\])*'|~=|==|<=|>=|\\.\\.|[-+*/%=.,;()\\[\\]{}<>:]"
    ),
    re.S,
)
_ID = re.compile(r"[A-Za-z_]\w*", re.ASCII)
_PRE = {
    "or": 1,
    "and": 2,
    "==": 3,
    "~=": 3,
    "<": 3,
    "<=": 3,
    ">": 3,
    ">=": 3,
    "..": 4,
    "+": 5,
    "-": 5,
    "*": 6,
    "/": 6,
    "%": 6,
}
_BIN = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "%": operator.mod,
    "==": operator.eq,
    "~=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


class FormulaError(ValueError):
    pass


def truth(v):
    return v is not None and v is not False


def string(v):
    if v is None:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if type(v) is float and v.is_integer():
        return str(int(v))
    return str(v)


def number(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def find(s, p):
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_]+", p):
        raise FormulaError("only literal inventory substrings are supported")
    i = s.find(p)
    return i + 1 if i >= 0 else None


def gettab(t, k):
    if not isinstance(t, dict):
        raise FormulaError("not a formula table")
    return t.get(k)


class Scope:
    def __init__(self, runtime, parent=None, vals=None):
        self.r = runtime
        self.p = parent
        self.v = {} if vals is None else vals

    def get(self, k):
        x = self
        while x:
            if k in x.v:
                return x.v[k]
            x = x.p
        return self.r.g.get(k)

    def set(self, k, v):
        x = self
        while x:
            if k in x.v:
                x.v[k] = v
                return
            x = x.p
        self.r.g[k] = v


class Returned(Exception):
    pass


def block(stmts, f):
    for op in stmts:
        f.r.budget -= 1
        if f.r.budget < 0:
            raise FormulaError("formula operation budget")
        op(f)


def branch(arms, tail):
    def run(f):
        for cond, body in arms:
            if truth(cond(f)):
                block(body, Scope(f.r, f))
                return
        block(tail, Scope(f.r, f))

    return run


def binary(op, left, right):
    if op == "or":
        return lambda f: x if truth(x := left(f)) else right(f)
    if op == "and":
        return lambda f: right(f) if truth(x := left(f)) else x
    if op == "..":
        return lambda f: string(left(f)) + string(right(f))
    fun = _BIN[op]
    return lambda f: fun(left(f), right(f))


class Program:
    def __init__(self, scripts):
        self.defs = {}
        self.init = []
        for name, source in scripts:
            if len(source) > 1 << 20:
                raise FormulaError("oversize formula")
            p = Parser(name, source, self)
            self.init.append((name, p.block({"<EOF>"}, True)))
        r = Runtime(self)
        self.files = {}
        for name, stmts in self.init:
            scope = Scope(r)
            block(stmts, scope)
            self.files[name] = scope.v
        self.globals = dict(r.g)

    def runtime(self, roll=0.5):
        r = Runtime(self, roll)
        r.g.update(self.globals)
        return r


class Runtime:
    def __init__(self, prog, roll=0.5):
        self.prog = prog
        self.g = {}
        self.roll = roll
        self.depth = 0
        self.budget = 25000

    def call(self, name, args):
        builtin = {
            "math.floor": math.floor,
            "math.max": max,
            "math.min": min,
            "tonumber": number,
            "tostring": string,
            "string.upper": str.upper,
            "string.lower": str.lower,
            "string.find": find,
        }.get(name)
        if builtin:
            return builtin(*args)
        if name == "Random" and not args:
            return self.roll
        definition = self.prog.defs.get(name)
        if not definition or self.depth >= 32:
            raise FormulaError("unsupported/recursive call: " + name)
        script, names, stmts = definition
        frame = Scope(
            self,
            Scope(self, vals=dict(self.prog.files[script])),
            dict(zip(names, (*args, *([None] * len(names))))),
        )
        self.depth += 1
        try:
            block(stmts, frame)
        except Returned as e:
            return e.args[0]
        finally:
            self.depth -= 1
        return None


class Parser:
    def __init__(self, name, source, prog):
        self.name = name
        self.prog = prog
        self.t = []
        self.i = 0
        i = 0
        while i < len(source):
            m = _TOKEN.match(source, i)
            if not m:
                raise FormulaError(f"{name}: unknown byte at {i}")
            i = m.end()
            v = m.group()
            if not v.isspace() and not v.startswith("--"):
                self.t.append(v)
        self.t.append("<EOF>")

    def cur(self):
        return self.t[self.i]

    def take(self):
        t = self.cur()
        if t == "<EOF>":
            raise FormulaError(self.name + ": truncated formula")
        self.i += 1
        return t

    def accept(self, t):
        if self.cur() != t:
            return False
        self.i += 1
        return True

    def expect(self, t):
        if not self.accept(t):
            raise FormulaError(f"{self.name} token {self.i}: expected {t}, got {self.cur()}")

    def ident(self):
        k = self.take()
        if not _ID.fullmatch(k):
            raise FormulaError(self.name + ": invalid identifier " + repr(k))
        return k

    def args(self):
        seq = []
        self.expect("(")
        if self.accept(")"):
            return seq
        while True:
            seq.append(self.expr())
            if self.accept(")"):
                return seq
            self.expect(",")

    def define_function(self):
        k = self.ident()
        names = []
        self.expect("(")
        if not self.accept(")"):
            while True:
                names.append(self.ident())
                if self.accept(")"):
                    break
                self.expect(",")
        stmts = self.block({"end"})
        self.expect("end")
        if k in self.prog.defs:
            raise FormulaError("duplicate function " + k)
        self.prog.defs[k] = (self.name, names, stmts)

    def block(self, end, top=False):
        out = []
        while self.cur() not in end:
            if self.accept(";"):
                continue
            local = self.accept("local")
            if self.accept("function"):
                if not top:
                    raise FormulaError("nested definitions not supported")
                self.define_function()
                continue
            if self.accept("if"):
                out.append(self.conditional_statement())
                continue
            if self.accept("return"):
                val = self.expr()

                def ret(f, e=val):
                    raise Returned(e(f))

                out.append(ret)
                continue
            key = self.ident()
            ix = None
            if self.accept("["):
                if not top:
                    raise FormulaError("mutable runtime table not supported")
                ix = self.expr()
                self.expect("]")
            self.expect("=")
            value = self.expr()
            if ix:
                out.append(lambda f, k=key, i=ix, v=value: f.get(k).__setitem__(i(f), v(f)))
            elif local:
                out.append(lambda f, k=key, v=value: f.v.__setitem__(k, v(f)))
            else:
                out.append(lambda f, k=key, v=value: f.set(k, v(f)))
        return out

    def conditional_statement(self):
        arms = []
        while True:
            condition = self.expr()
            self.expect("then")
            arms.append((condition, self.block({"else", "elseif", "end"})))
            if not self.accept("elseif"):
                break
        tail = self.block({"end"}) if self.accept("else") else []
        self.expect("end")
        return branch(arms, tail)

    def table_expression(self):
        fields = []
        n = 1
        while not self.accept("}"):
            if self.accept("["):
                key = self.expr()
                self.expect("]")
                self.expect("=")
            elif _ID.fullmatch(self.cur()) and self.t[self.i + 1] == "=":
                k = self.take()
                self.expect("=")
                key = lambda f, k=k: k
            else:
                key = lambda f, i=n: i
                n += 1
            fields.append((key, self.expr()))
            if self.cur() != "}":
                self.expect(",")
        e = lambda f, fs=fields: {k(f): v(f) for k, v in fs}
        return e

    def identifier_expression(self, t):
        if self.accept("."):
            t += "." + self.ident()
        if self.cur() == "(":
            args = self.args()
            e = lambda f, k=t, a=args: f.r.call(k, [x(f) for x in a])
        elif self.accept(":"):
            access = self.ident()
            self.expect("(")
            self.expect(")")
            if access not in ("GetLevel", "GetEnhanceLevel"):
                raise FormulaError("unsupported item access")
            e = lambda f, k=t, a=access: gettab(f.get(k), a)
        else:
            e = lambda f, k=t: f.get(k)
        return e

    def prefix_expression(self, t):
        if t == "-":
            v = self.expr(7)
            return lambda f, v=v: -v(f)
        if t == "not":
            v = self.expr(7)
            return lambda f, v=v: not truth(v(f))
        if t == "(":
            e = self.expr()
            self.expect(")")
            return e
        if t == "{":
            return self.table_expression()
        if t[0] in "\"'":
            if "\\" in t:
                raise FormulaError("escaped data literal not supported")
            return lambda f, v=t[1:-1]: v
        if t[0].isdigit():
            return lambda f, v=float(t): v
        if t in ("true", "false", "nil"):
            return lambda f, v={"true": True, "false": False, "nil": None}[t]: v
        if _ID.fullmatch(t):
            return self.identifier_expression(t)
        raise FormulaError(f"{self.name}: unexpected {t!r}")

    def expr(self, lowest=0):
        t = self.take()
        e = self.prefix_expression(t)
        while self.accept("["):
            key = self.expr()
            self.expect("]")
            e = lambda f, old=e, k=key: gettab(old(f), k(f))
        while _PRE.get(self.cur(), -1) >= lowest:
            op = self.take()
            e = binary(op, e, self.expr(_PRE[op] + (op != "..")))
        return e
