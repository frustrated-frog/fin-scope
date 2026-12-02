"""Interpret numeric signal expressions without executing model code."""

import ast
from functools import lru_cache
import math
import operator

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
from ..alpha_inputs import EXTRA

NAMES = EXTRA | set("r1 r5 r20 industry breadth market vol risk location".split())


def node(n):
    if isinstance(n, ast.Constant) and type(n.value) in (int, float) and abs(n.value) <= 10000:
        value = float(n.value)
        return lambda x: value
    if isinstance(n, ast.Name) and n.id in NAMES:
        return operator.itemgetter(n.id)
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
        a = node(n.operand)
        return a if isinstance(n.op, ast.UAdd) else lambda x: -a(x)
    if isinstance(n, ast.BinOp) and type(n.op) in OPS:
        a, b, op = node(n.left), node(n.right), OPS[type(n.op)]
        return lambda x: op(a(x), b(x))
    if isinstance(n, ast.Compare) and all(type(o) in OPS for o in n.ops):
        args = list(map(node, [n.left, *n.comparators]))

        def compare(x):
            left = args[0](x)
            for o, b in zip(n.ops, args[1:]):
                right = b(x)
                if not OPS[type(o)](left, right):
                    return False
                left = right
            return True

        return compare
    if isinstance(n, ast.BoolOp):
        fn = all if isinstance(n.op, ast.And) else any
        args = list(map(node, n.values))
        return lambda x: fn(a(x) for a in args)
    if isinstance(n, ast.IfExp):
        cond, a, b = node(n.test), node(n.body), node(n.orelse)
        return lambda x: a(x) if cond(x) else b(x)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
        args = list(map(node, n.args))
        if n.func.id == "abs" and len(args) == 1:
            return lambda x: abs(args[0](x))
        if n.func.id in ("max", "min") and len(args) >= 2:
            fn = max if n.func.id == "max" else min
            return lambda x: fn(a(x) for a in args)
    raise ValueError("公式含不支持的变量或运算")


@lru_cache(maxsize=64)
def compile_score(expr):
    tree = ast.parse(expr.strip(), mode="eval").body
    if len(expr) > 500 or not any(isinstance(v, ast.Name) and v.id in NAMES for v in ast.walk(tree)):
        raise ValueError("公式缺少行情变量或过长")
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in NAMES}
    formula = node(tree)

    def evaluate(features):
        if any(features.get(k) is None for k in used):
            return 0
        try:
            score = formula(features)
            return score if math.isfinite(score) else 0
        except ArithmeticError:
            return 0

    evaluate.fields = used
    return evaluate
