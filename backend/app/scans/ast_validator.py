from __future__ import annotations

from app.market_data.instruments import InstrumentRegistry
from app.scans.schema import (
    BetweenExpr,
    BinaryExpr,
    ConstantOperand,
    DirectionalExpr,
    ExpressionNode,
    GroupExpr,
    IndicatorOperand,
    NotExpr,
    Operand,
    PctChangeExpr,
    ScanCreateRequest,
)

ALLOWED_INDICATORS = {
    "CLOSE",
    "OPEN",
    "HIGH",
    "LOW",
    "VOLUME",
    "LTP",
    "SMA",
    "EMA",
    "RSI",
    "MACD",
    "MACD_SIGNAL",
    "MACD_HIST",
    "HMA",
    "ATR",
    "REL_VOL",
}

MAX_AST_DEPTH = 8
MAX_AST_NODES = 50
MAX_PERIOD = 200


class ASTValidationError(ValueError):
    """Raised when a user-submitted scan AST fails structural or semantic validation."""


def _validate_operand(op: Operand) -> None:
    if isinstance(op, ConstantOperand):
        if op.constant != op.constant:  # NaN check
            raise ASTValidationError("Constant cannot be NaN")
        return

    name = op.indicator.upper()
    if name not in ALLOWED_INDICATORS:
        raise ASTValidationError(f"Unsupported indicator '{op.indicator}'")
    for field_name, val in (
        ("period", op.period),
        ("fast_period", op.fast_period),
        ("slow_period", op.slow_period),
        ("signal_period", op.signal_period),
    ):
        if val < 1 or val > MAX_PERIOD:
            raise ASTValidationError(
                f"Indicator {name} {field_name}={val} must be between 1 and {MAX_PERIOD}"
            )
    if name.startswith("MACD") and op.fast_period >= op.slow_period:
        raise ASTValidationError(
            f"MACD fast_period ({op.fast_period}) must be less than slow_period ({op.slow_period})"
        )


def validate_expression(node: ExpressionNode) -> int:
    """Validate AST depth, node count, operators, and indicator parameters. Returns node count."""
    count = 0

    def walk(n: ExpressionNode, depth: int) -> None:
        nonlocal count
        if depth > MAX_AST_DEPTH:
            raise ASTValidationError(f"AST depth exceeds maximum of {MAX_AST_DEPTH}")
        count += 1
        if count > MAX_AST_NODES:
            raise ASTValidationError(f"AST node count exceeds maximum of {MAX_AST_NODES}")

        if isinstance(n, GroupExpr):
            if not n.children:
                raise ASTValidationError(f"{n.op} group must contain at least one child expression")
            for child in n.children:
                walk(child, depth + 1)
        elif isinstance(n, NotExpr):
            walk(n.child, depth + 1)
        elif isinstance(n, BinaryExpr):
            _validate_operand(n.left)
            _validate_operand(n.right)
        elif isinstance(n, BetweenExpr):
            _validate_operand(n.operand)
            if n.low > n.high:
                raise ASTValidationError(f"BETWEEN low ({n.low}) must be <= high ({n.high})")
        elif isinstance(n, PctChangeExpr):
            _validate_operand(n.operand)
        elif isinstance(n, DirectionalExpr):
            _validate_operand(n.operand)
        else:  # pragma: no cover - exhaustive via discriminated union
            raise ASTValidationError(f"Unsupported expression node: {n}")

    walk(node, 1)
    return count


def validate_scan_request(req: ScanCreateRequest, registry: InstrumentRegistry) -> None:
    if req.universe not in registry.list_universes():
        raise ASTValidationError(
            f"Unknown universe '{req.universe}'. Available: {', '.join(registry.list_universes())}"
        )
    validate_expression(req.expression)
