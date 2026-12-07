"""AST-sandboxed pure-math geometry calculator (`geometry_compute`).

Gives the LLM exact floating-point & trigonometric precision for non-standard
custom layouts (spirals, gratings, photonic couplers, hexagonal lattices, etc.)
with ZERO OS, I/O, network, or arbitrary Python execution risk.
"""

from __future__ import annotations

import ast
import math
from typing import Any

from .registry import RISK_META, ToolContext, ToolDef, ToolRegistry, ToolResult, snap_um

MAX_STEPS = 25_000
MAX_RESULT_ITEMS = 600

_SAFE_MATH = {
    name: getattr(math, name)
    for name in (
        "pi",
        "tau",
        "e",
        "sin",
        "cos",
        "tan",
        "asin",
        "acos",
        "atan",
        "atan2",
        "hypot",
        "sqrt",
        "pow",
        "exp",
        "log",
        "log10",
        "fabs",
        "floor",
        "ceil",
        "radians",
        "degrees",
    )
}

_SAFE_BUILTINS = {
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "round": round,
    "len": len,
    "range": range,
    "enumerate": enumerate,
    "zip": zip,
    "int": int,
    "float": float,
    "bool": bool,
    "list": list,
    "tuple": tuple,
    "dict": dict,
    "sorted": sorted,
    "reversed": reversed,
}

_ALLOWED_NODES = (
    ast.Module,
    ast.Assign,
    ast.AugAssign,
    ast.AnnAssign,
    ast.For,
    ast.If,
    ast.Expr,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Set,
    ast.ListComp,
    ast.comprehension,
    ast.Name,
    ast.Constant,
    ast.Load,
    ast.Store,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
)

_ALLOWED_ATTRS = frozenset({"append", "extend", "keys", "values", "items", "get"} | set(_SAFE_MATH.keys()))
_ALLOWED_CALLS = frozenset(set(_SAFE_BUILTINS.keys()) | set(_SAFE_MATH.keys()) | {"snap", "box", "_tick"})


class _StepLimiter:
    def __init__(self, limit: int = MAX_STEPS) -> None:
        self.limit = limit
        self.count = 0

    def tick(self) -> None:
        self.count += 1
        if self.count > self.limit:
            raise ValueError("计算步数超过安全上限 (%d)" % self.limit)


def _validate_ast(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError("禁止的语法节点：%s（仅允许纯数学几何计算）" % type(node).__name__)
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("禁止访问双下划线标识符：%s" % node.id)
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr not in _ALLOWED_ATTRS:
                raise ValueError("禁止访问属性：.%s" % node.attr)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id not in _ALLOWED_CALLS:
                raise ValueError("禁止调用未授权函数：%s" % node.func.id)


def _instrument_loops(tree: ast.Module) -> ast.Module:
    class _Inserter(ast.NodeTransformer):
        def visit_For(self, node: ast.For) -> ast.AST:
            self.generic_visit(node)
            tick = ast.Expr(
                value=ast.Call(func=ast.Name(id="_tick", ctx=ast.Load()), args=[], keywords=[])
            )
            node.body.insert(0, tick)
            return node

    out = _Inserter().visit(tree)
    ast.fix_missing_locations(out)
    return out


def _sanitize_output(obj: Any, dbu: float, depth: int = 0) -> Any:
    if depth > 6:
        raise ValueError("输出嵌套过深")
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError("计算结果包含 NaN 或 Inf")
        return snap_um(obj, dbu)
    if isinstance(obj, str):
        return obj[:200]
    if isinstance(obj, (list, tuple)):
        if len(obj) > MAX_RESULT_ITEMS:
            raise ValueError("输出列表项数 (%d) 超过上限 (%d)" % (len(obj), MAX_RESULT_ITEMS))
        return [_sanitize_output(v, dbu, depth + 1) for v in obj]
    if isinstance(obj, dict):
        if len(obj) > 64:
            raise ValueError("输出字典键数超过上限")
        return {str(k)[:64]: _sanitize_output(v, dbu, depth + 1) for k, v in obj.items()}
    raise ValueError("不支持的返回值类型：%s" % type(obj).__name__)


def run_safe_geometry_math(code: str, dbu: float = 0.001) -> dict[str, Any]:
    src = (code or "").strip()
    if not src:
        raise ValueError("code 不能为空")
    if len(src) > 8000:
        raise ValueError("代码超过 8000 字符上限")
    tree = ast.parse(src, mode="exec")
    _validate_ast(tree)
    tree = _instrument_loops(tree)

    limiter = _StepLimiter()

    class _MathNS:
        pass

    math_ns = _MathNS()
    for k, v in _SAFE_MATH.items():
        setattr(math_ns, k, v)

    env: dict[str, Any] = {
        "__builtins__": {},
        **_SAFE_BUILTINS,
        **_SAFE_MATH,
        "math": math_ns,
        "dbu": float(dbu or 0.001),
        "snap": lambda v: snap_um(float(v), dbu),
        "box": lambda l, b, r, t: [
            snap_um(min(l, r), dbu),
            snap_um(min(b, t), dbu),
            snap_um(max(l, r), dbu),
            snap_um(max(b, t), dbu),
        ],
        "_tick": limiter.tick,
        "result": {},
    }
    compiled = compile(tree, "<geometry_compute>", "exec")
    exec(compiled, env, env)  # noqa: S102 — strictly AST-validated pure math sandbox

    raw_res = env.get("result")
    if raw_res is None or raw_res == {}:
        # Collect common output variable names if user assigned boxes_um / polygons_um directly
        collected = {}
        for key in ("boxes_um", "polygons_um", "paths_um", "points_um", "items", "values"):
            if key in env:
                collected[key] = env[key]
        raw_res = collected
    return _sanitize_output(raw_res, dbu)


def _handle_geometry_compute(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    code = str(args.get("code") or "")
    try:
        out = run_safe_geometry_math(code, dbu=ctx.dbu)
    except Exception as exc:
        return ToolResult.failure("纯数学几何计算失败：%s" % exc)
    summary_bits = []
    if isinstance(out, dict):
        for k, v in out.items():
            if isinstance(v, list):
                summary_bits.append("%s=%d项" % (k, len(v)))
            else:
                summary_bits.append("%s=%s" % (k, v))
    summary = "完成纯数学坐标计算" + ("（%s）" % "，".join(summary_bits[:5]) if summary_bits else "")
    return ToolResult.success({"ok": True, "dbu": ctx.dbu, "result": out}, summary)


def register_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDef(
            name="geometry_compute",
            title="精确数学坐标计算",
            description=(
                "在零 I/O、纯数学 AST 沙箱中精确计算复杂几何坐标（螺旋线、光栅、六角晶格、曲线采样、角度旋转等），"
                "自动按当前 dbu 吸附制造网格。可用 math 函数、range、列表推导、snap(v)、box(l,b,r,t)，"
                "将结果赋值给 `result` 字典（或 boxes_um/polygons_um/paths_um/items）。不会直接改版图。"
            ),
            parameters={
                "type": "object",
                "required": ["code"],
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "纯数学 Python 计算片段，结果写入 `result` 变量。",
                    }
                },
            },
            risk=RISK_META,
            handler=_handle_geometry_compute,
            mcp_exposed=False,
        )
    )
