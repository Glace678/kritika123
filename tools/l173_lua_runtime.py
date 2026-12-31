# 【模块职责】提供零外部依赖的受限 Lua 5.1 公式子集解释器，直接执行仓库内五份公式脚本。
# 【上游入口与下游输出】由 l173_formula_parity_harness_pr115.py 调用；加载 Lua 文件并暴露函数与模块返回值。
# 【线程模型与不变量】每次调用独立帧与操作预算，无文件/网络/OS 访问，支持多返回值与 ipairs 遍历。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅扩展公式所需 Lua 5.1 语义；修改后运行单测与可读性检查。

from __future__ import annotations

import math
import operator
import re

_TOKEN = re.compile(
    r"--\[\[.*?\]\]|--[^\r\n]*|\s+|[A-Za-z_][A-Za-z_0-9]*|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|~=|==|<=|>=|\.\.|[-+*/%^=.,;()\[\]{}<>:]',
    re.S,
)
_IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*", re.ASCII)
_PREC = {
    "or": 1, "and": 2, "==": 3, "~=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
    "..": 4, "+": 5, "-": 5, "*": 6, "/": 6, "%": 6, "^": 8,
}
_BIN = {
    "+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv,
    "%": operator.mod, "^": operator.pow, "==": operator.eq, "~=": operator.ne,
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}


class LuaRuntimeError(RuntimeError):
    pass


class LuaAssertionError(LuaRuntimeError):
    pass


class _Returned(Exception):
    def __init__(self, values):
        self.values = values


class _MultiValue:
    def __init__(self, values):
        self.values = tuple(values)


class _Closure:
    def __init__(self, params, stmts, env):
        self.params = params
        self.stmts = stmts
        self.env = env


def _truth(val):
    return val is not None and val is not False


def _single(val):
    if isinstance(val, _MultiValue):
        return val.values[0] if val.values else None
    return val


def _lua_type(val):
    if val is None:
        return "nil"
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, (int, float)):
        return "number"
    if isinstance(val, str):
        return "string"
    if isinstance(val, dict):
        return "table"
    return "function" if isinstance(val, _Closure) or callable(val) else "userdata"


def _lua_tostring(val):
    if val is None:
        return "nil"
    if isinstance(val, bool):
        return "true" if val else "false"
    if type(val) is float and val.is_integer():
        return str(int(val))
    return str(val)


def _lua_tonumber(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _lua_assert(cond, msg="assertion failed!"):
    if not _truth(cond):
        raise LuaAssertionError(str(msg))
    return cond


def _lua_error(msg="error"):
    raise LuaRuntimeError(str(msg))


def _lua_find(text, pattern):
    if not isinstance(text, str) or not isinstance(pattern, str):
        raise LuaRuntimeError("string.find requires string arguments")
    pos = text.find(pattern)
    return pos + 1 if pos >= 0 else None


def _default_globals():
    return {
        "assert": _lua_assert,
        "error": _lua_error,
        "type": _lua_type,
        "tonumber": _lua_tonumber,
        "tostring": _lua_tostring,
        "math": {
            "abs": abs, "floor": math.floor, "max": max, "min": min,
            "tanh": math.tanh, "huge": math.inf,
        },
        "string": {"find": _lua_find, "upper": str.upper, "lower": str.lower},
    }


def _table_get(tbl, key):
    if not isinstance(tbl, dict):
        raise LuaRuntimeError(f"attempt to index non-table: {tbl!r}")
    return tbl.get(key)


class _Scope:
    def __init__(self, runtime, parent=None, values=None):
        self.runtime = runtime
        self.parent = parent
        self.values = {} if values is None else values

    def get(self, key):
        cur = self
        while cur is not None:
            if key in cur.values:
                return cur.values[key]
            cur = cur.parent
        return self.runtime.globals.get(key)

    def set(self, key, value):
        cur = self
        while cur is not None:
            if key in cur.values:
                cur.values[key] = value
                return
            cur = cur.parent
        self.runtime.globals[key] = value


class LuaRuntime:
    def __init__(self, extra_globals=None, budget=300000):
        self.globals = _default_globals()
        if extra_globals:
            self.globals.update(extra_globals)
        self.budget = budget
        self.max_budget = budget
        self.depth = 0

    def load_file(self, path):
        source = path.read_text(encoding="utf-8", errors="replace")
        return self.execute(path.name, source)

    def execute(self, name, source):
        stmts = _Parser(name, source).parse_block({"<EOF>"})
        scope = _Scope(self)
        self.budget = self.max_budget
        try:
            self._run_block(stmts, scope)
        except _Returned as ret:
            if len(ret.values) <= 1:
                return ret.values[0] if ret.values else None
            return ret.values
        return None

    def call(self, fn, *args):
        self.budget = self.max_budget
        return self.invoke(fn, list(args))

    def invoke(self, fn, args):
        if isinstance(fn, _Closure):
            return self._invoke_closure(fn, args)
        if callable(fn):
            return fn(*args)
        raise LuaRuntimeError(f"attempt to call non-function: {fn!r}")

    def _invoke_closure(self, fn, args):
        if self.depth >= 64:
            raise LuaRuntimeError("recursion depth exceeded")
        bound = {
            name: (args[idx] if idx < len(args) else None)
            for idx, name in enumerate(fn.params)
        }
        frame = _Scope(self, fn.env, bound)
        self.depth += 1
        try:
            self._run_block(fn.stmts, frame)
        except _Returned as ret:
            if len(ret.values) <= 1:
                return ret.values[0] if ret.values else None
            return _MultiValue(ret.values)
        finally:
            self.depth -= 1
        return None

    def _run_block(self, stmts, scope):
        for stmt in stmts:
            self.budget -= 1
            if self.budget < 0:
                raise LuaRuntimeError("formula operation budget exceeded")
            stmt(scope)


def _eval_binary(op, left_fn, right_fn):
    if op == "or":
        return lambda sc: v if _truth(v := _single(left_fn(sc))) else _single(right_fn(sc))
    if op == "and":
        return lambda sc: _single(right_fn(sc)) if _truth(v := _single(left_fn(sc))) else v
    if op == "..":
        return lambda sc: _lua_tostring(_single(left_fn(sc))) + _lua_tostring(_single(right_fn(sc)))
    fn = _BIN[op]
    return lambda sc: fn(_single(left_fn(sc)), _single(right_fn(sc)))


def _eval_expr_list(exprs, scope):
    vals = []
    last = len(exprs) - 1
    for idx, expr in enumerate(exprs):
        res = expr(scope)
        if idx == last and isinstance(res, _MultiValue):
            vals.extend(res.values)
        else:
            vals.append(_single(res))
    return vals


def _make_if(arms, tail):
    def run(scope):
        for cond, body in arms:
            if _truth(_single(cond(scope))):
                scope.runtime._run_block(body, _Scope(scope.runtime, scope))
                return
        if tail:
            scope.runtime._run_block(tail, _Scope(scope.runtime, scope))

    return run


def _make_ipairs(idx_name, val_name, tbl_expr, body):
    def run(scope):
        tbl = _single(tbl_expr(scope))
        if not isinstance(tbl, dict):
            raise LuaRuntimeError("ipairs expects a table")
        pos = 1
        while pos in tbl and tbl[pos] is not None:
            loop_scope = _Scope(scope.runtime, scope, {idx_name: pos, val_name: tbl[pos]})
            scope.runtime._run_block(body, loop_scope)
            pos += 1

    return run


def _make_assign(targets, exprs, is_local):
    def run(scope):
        vals = _eval_expr_list(exprs, scope)
        for idx, target in enumerate(targets):
            val = vals[idx] if idx < len(vals) else None
            if is_local:
                scope.values[target] = val
            else:
                scope.set(target, val)

    return run


def _make_func_call(callee_expr, arg_exprs):
    def run(scope):
        fn = _single(callee_expr(scope))
        return scope.runtime.invoke(fn, [_single(arg(scope)) for arg in arg_exprs])

    return run


def _make_method_call(obj_expr, method, arg_exprs):
    def run(scope):
        obj = _single(obj_expr(scope))
        member = _table_get(obj, method)
        if callable(member) or isinstance(member, _Closure):
            return scope.runtime.invoke(member, [obj, *(_single(arg(scope)) for arg in arg_exprs)])
        return member

    return run


class _Parser:
    def __init__(self, name, source):
        self.name = name
        self.tokens = []
        self.pos = 0
        idx = 0
        while idx < len(source):
            match = _TOKEN.match(source, idx)
            if not match:
                raise LuaRuntimeError(f"{name}: unexpected char at offset {idx}")
            idx = match.end()
            tok = match.group()
            if not tok.isspace() and not tok.startswith("--"):
                self.tokens.append(tok)
        self.tokens.append("<EOF>")

    def cur(self):
        return self.tokens[self.pos]

    def take(self):
        tok = self.cur()
        if tok == "<EOF>":
            raise LuaRuntimeError(f"{self.name}: unexpected EOF")
        self.pos += 1
        return tok

    def accept(self, tok):
        if self.cur() != tok:
            return False
        self.pos += 1
        return True

    def expect(self, tok):
        if not self.accept(tok):
            raise LuaRuntimeError(f"{self.name}: expected {tok!r}, got {self.cur()!r}")

    def ident(self):
        tok = self.take()
        if not _IDENT.fullmatch(tok):
            raise LuaRuntimeError(f"{self.name}: invalid identifier {tok!r}")
        return tok

    def parse_expr_list(self):
        items = [self.parse_expr()]
        while self.accept(","):
            items.append(self.parse_expr())
        return items

    def parse_func_def(self, is_local):
        name = self.ident()
        params = []
        self.expect("(")
        if not self.accept(")"):
            params.append(self.ident())
            while self.accept(","):
                params.append(self.ident())
            self.expect(")")
        body = self.parse_block({"end"})
        self.expect("end")

        def define(scope):
            closure = _Closure(params, body, scope)
            if is_local:
                scope.values[name] = closure
            else:
                scope.runtime.globals[name] = closure

        return define

    def parse_if(self):
        arms = []
        while True:
            cond = self.parse_expr()
            self.expect("then")
            arms.append((cond, self.parse_block({"elseif", "else", "end"})))
            if not self.accept("elseif"):
                break
        tail = self.parse_block({"end"}) if self.accept("else") else []
        self.expect("end")
        return _make_if(arms, tail)

    def parse_for(self):
        idx_name = self.ident()
        self.expect(",")
        val_name = self.ident()
        self.expect("in")
        self.expect("ipairs")
        self.expect("(")
        tbl_expr = self.parse_expr()
        self.expect(")")
        self.expect("do")
        body = self.parse_block({"end"})
        self.expect("end")
        return _make_ipairs(idx_name, val_name, tbl_expr, body)

    def parse_local(self):
        if self.accept("function"):
            return self.parse_func_def(True)
        names = [self.ident()]
        while self.accept(","):
            names.append(self.ident())
        exprs = self.parse_expr_list() if self.accept("=") else []
        return _make_assign(names, exprs, True)

    def parse_stmt(self):
        if self.accept("local"):
            return self.parse_local()
        if self.accept("function"):
            return self.parse_func_def(False)
        if self.accept("if"):
            return self.parse_if()
        if self.accept("for"):
            return self.parse_for()
        if self.accept("return"):
            empty = self.cur() in {"end", "else", "elseif", ";", "<EOF>"}
            exprs = [] if empty else self.parse_expr_list()
            return lambda sc, es=exprs: _raise_return(_eval_expr_list(es, sc))
        expr = self.parse_expr()
        if self.accept("="):
            key = getattr(expr, "_var_name", None)
            if key is None:
                raise LuaRuntimeError(f"{self.name}: unsupported assignment target")
            val = self.parse_expr()
            return lambda sc, k=key, v=val: sc.set(k, _single(v(sc)))
        return lambda sc, fn=expr: fn(sc)

    def parse_block(self, end_tokens):
        stmts = []
        while self.cur() not in end_tokens:
            if self.accept(";"):
                continue
            stmts.append(self.parse_stmt())
        return stmts

    def parse_table(self):
        fields = []
        arr_idx = 1
        while not self.accept("}"):
            if self.accept("["):
                key_fn = self.parse_expr()
                self.expect("]")
                self.expect("=")
            elif _IDENT.fullmatch(self.cur()) and self.tokens[self.pos + 1] == "=":
                k = self.take()
                self.expect("=")
                key_fn = lambda sc, name=k: name
            else:
                key_fn = lambda sc, idx=arr_idx: idx
                arr_idx += 1
            fields.append((key_fn, self.parse_expr()))
            if self.cur() != "}":
                self.expect(",")
        return lambda sc, fs=fields: {_single(kf(sc)): _single(vf(sc)) for kf, vf in fs}

    def parse_primary(self):
        tok = self.take()
        if tok == "-":
            sub = self.parse_expr(7)
            return lambda sc, fn=sub: -_single(fn(sc))
        if tok == "not":
            sub = self.parse_expr(7)
            return lambda sc, fn=sub: not _truth(_single(fn(sc)))
        if tok == "(":
            inner = self.parse_expr()
            self.expect(")")
            return inner
        if tok == "{":
            return self.parse_table()
        if tok[0] in "\"'":
            return lambda sc, val=tok[1:-1]: val
        if tok[0].isdigit():
            return lambda sc, val=float(tok): val
        if tok in {"true", "false", "nil"}:
            lit = {"true": True, "false": False, "nil": None}[tok]
            return lambda sc, val=lit: val
        if _IDENT.fullmatch(tok):
            fn = lambda sc, k=tok: sc.get(k)
            fn._var_name = tok
            return fn
        raise LuaRuntimeError(f"{self.name}: unexpected token {tok!r}")

    def parse_call_args(self):
        self.expect("(")
        if self.accept(")"):
            return []
        args = self.parse_expr_list()
        self.expect(")")
        return args

    def parse_postfix(self):
        expr = self.parse_primary()
        while True:
            if self.accept("."):
                field = self.ident()
                expr = lambda sc, base=expr, k=field: _table_get(_single(base(sc)), k)
                continue
            if self.accept("["):
                key_expr = self.parse_expr()
                self.expect("]")
                expr = lambda sc, base=expr, kf=key_expr: _table_get(_single(base(sc)), _single(kf(sc)))
                continue
            if self.accept(":"):
                method = self.ident()
                expr = _make_method_call(expr, method, self.parse_call_args())
                continue
            if self.cur() == "(":
                expr = _make_func_call(expr, self.parse_call_args())
                continue
            return expr

    def parse_expr(self, min_prec=0):
        expr = self.parse_postfix()
        while _PREC.get(self.cur(), -1) >= min_prec:
            op = self.take()
            next_prec = _PREC[op] if op in {"^", ".."} else _PREC[op] + 1
            expr = _eval_binary(op, expr, self.parse_expr(next_prec))
        return expr


def _raise_return(vals):
    raise _Returned(tuple(vals))
