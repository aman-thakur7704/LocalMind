"""Allowlisted, deterministic built-in tools with strict input schemas.

No tool in this module permits eval, exec, subprocess execution, arbitrary
filesystem access, or outbound network access.
"""

import ast
import math
import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_OFFSET_PATTERN = re.compile(r"^([+-])(\d{2}):(\d{2})$")

_MAX_EXPR_LENGTH = 200
_MAX_AST_NODES = 50
_MAX_EXPONENT = 20
_MAX_BASE = 1_000_000.0

_BINARY_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}

_SAFE_FUNCTIONS: dict[str, Callable[..., float]] = {
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "floor": math.floor,
    "ceil": math.ceil,
    "min": min,
    "max": max,
    "log10": math.log10,
}


class GetCurrentTimeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    utc_offset: str = Field(
        default="UTC",
        description="Either 'UTC' or a signed offset in '+HH:MM' / '-HH:MM' format.",
        max_length=16,
    )


class CalculateMathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expression: str = Field(
        ...,
        min_length=1,
        max_length=_MAX_EXPR_LENGTH,
        description="Safe arithmetic expression (e.g. 'sqrt(144) + 5 * 3').",
    )


class TextStatsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        ...,
        max_length=20000,
        description="Plain text to inspect for character, word, line, and token stats.",
    )


def _parse_utc_offset(offset_str: str) -> timezone:
    cleaned = offset_str.strip().upper()
    if cleaned in {"UTC", "Z", "+00:00", "-00:00"}:
        return timezone.utc
    match = _OFFSET_PATTERN.fullmatch(cleaned)
    if not match:
        raise ValueError("utc_offset must be 'UTC' or match '+HH:MM' / '-HH:MM'.")
    sign_str, hours_str, minutes_str = match.groups()
    hours, minutes = int(hours_str), int(minutes_str)
    if minutes >= 60 or (hours > 14) or (hours == 14 and minutes > 0):
        raise ValueError("utc_offset must be between -14:00 and +14:00.")
    delta = timedelta(hours=hours, minutes=minutes)
    if sign_str == "-":
        delta = -delta
    return timezone(delta)


def get_current_time(utc_offset: str = "UTC") -> dict[str, Any]:
    """Return the current server time adjusted to the requested UTC offset."""
    tz = _parse_utc_offset(utc_offset)
    now = datetime.now(tz)
    return {
        "iso_timestamp": now.isoformat(),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "utc_offset": "UTC" if tz == timezone.utc else utc_offset.strip(),
    }


def _eval_ast_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("Only numeric constants are permitted.")
        if not math.isfinite(float(node.value)):
            raise ValueError("Non-finite numeric values are not permitted.")
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in _SAFE_CONSTANTS:
            return _SAFE_CONSTANTS[node.id]
        raise ValueError(f"Identifier '{node.id}' is not permitted.")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT or abs(left) > _MAX_BASE:
                raise ValueError("Exponentiation arguments exceed safe limits.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("Division by zero is not permitted.")
        result = _BINARY_OPS[type(node.op)](left, right)
        if not math.isfinite(float(result)):
            raise ValueError("Result exceeds finite numeric range.")
        return float(result)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCTIONS:
            raise ValueError("Only allowlisted math functions may be called.")
        if node.keywords:
            raise ValueError("Keyword arguments are not permitted in expressions.")
        args = [_eval_ast_node(arg) for arg in node.args]
        if not args or len(args) > 10:
            raise ValueError("Invalid number of arguments in math function call.")
        func = _SAFE_FUNCTIONS[node.func.id]
        result = float(func(*args))
        if not math.isfinite(result):
            raise ValueError("Result exceeds finite numeric range.")
        return result
    raise ValueError("Unsupported syntax in mathematical expression.")


def calculate_math(expression: str) -> dict[str, Any]:
    """Safely evaluate a bounded arithmetic expression using AST whitelisting."""
    cleaned = expression.strip()
    if not cleaned or len(cleaned) > _MAX_EXPR_LENGTH:
        raise ValueError(f"Expression must be between 1 and {_MAX_EXPR_LENGTH} characters.")
    try:
        parsed = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise ValueError("Malformed mathematical expression.") from exc

    node_count = sum(1 for _ in ast.walk(parsed))
    if node_count > _MAX_AST_NODES:
        raise ValueError("Expression is too complex.")

    try:
        value = _eval_ast_node(parsed)
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        raise ValueError(str(exc)) from exc

    formatted: int | float = int(value) if value.is_integer() else value
    return {"expression": cleaned, "result": formatted}


def text_stats(text: str) -> dict[str, Any]:
    """Compute basic deterministic statistics for the supplied text."""
    words = text.split()
    lines = text.splitlines() if text else []
    non_ws_chars = sum(1 for ch in text if not ch.isspace())
    return {
        "characters": len(text),
        "non_whitespace_characters": non_ws_chars,
        "words": len(words),
        "lines": len(lines),
        "estimated_tokens": math.ceil(len(words) * 1.3) if words else 0,
    }


@dataclass(frozen=True)
class ToolSpec:
    """Immutable definition linking a registered tool name to a safe handler."""

    name: str
    handler_key: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[..., dict[str, Any]]

    @property
    def input_schema(self) -> dict[str, Any]:
        return self.args_model.model_json_schema()


BUILTIN_TOOLS: dict[str, ToolSpec] = {
    "get_current_time": ToolSpec(
        name="get_current_time",
        handler_key="builtin.get_current_time",
        description="Return the current server date and time for UTC or a fixed UTC offset.",
        args_model=GetCurrentTimeArgs,
        handler=get_current_time,
    ),
    "calculate_math": ToolSpec(
        name="calculate_math",
        handler_key="builtin.calculate_math",
        description="Evaluate a safe, bounded arithmetic expression without code execution.",
        args_model=CalculateMathArgs,
        handler=calculate_math,
    ),
    "text_stats": ToolSpec(
        name="text_stats",
        handler_key="builtin.text_stats",
        description="Compute character, word, line, and estimated token counts for text.",
        args_model=TextStatsArgs,
        handler=text_stats,
    ),
}

# Strictly allowlisted handler map — arbitrary module imports are impossible.
BUILTIN_HANDLERS: dict[str, ToolSpec] = {
    spec.handler_key: spec for spec in BUILTIN_TOOLS.values()
}
