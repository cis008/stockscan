from __future__ import annotations

from dataclasses import dataclass

from app.market_engine.indicators.engine import IndicatorSpec
from app.scans.schema import (
    BetweenExpr,
    BinaryExpr,
    DirectionalExpr,
    ExpressionNode,
    GroupExpr,
    IndicatorOperand,
    NotExpr,
    Operand,
    PctChangeExpr,
)


def operand_to_spec(op: Operand) -> IndicatorSpec | None:
    if isinstance(op, IndicatorOperand):
        return IndicatorSpec(
            name=op.indicator.upper(),
            period=op.period,
            fast_period=op.fast_period,
            slow_period=op.slow_period,
            signal_period=op.signal_period,
        )
    return None


@dataclass(frozen=True)
class CompiledScan:
    scan_id: str
    required_specs: tuple[IndicatorSpec, ...]
    spec_keys: frozenset[str]


def extract_indicator_specs(node: ExpressionNode) -> list[IndicatorSpec]:
    """Collect unique IndicatorSpecs referenced anywhere in a scan AST."""
    seen: dict[str, IndicatorSpec] = {}

    def add_op(op: Operand) -> None:
        spec = operand_to_spec(op)
        if spec is not None:
            seen[spec.key] = spec

    def walk(n: ExpressionNode) -> None:
        if isinstance(n, GroupExpr):
            for c in n.children:
                walk(c)
        elif isinstance(n, NotExpr):
            walk(n.child)
        elif isinstance(n, BinaryExpr):
            add_op(n.left)
            add_op(n.right)
        elif isinstance(n, BetweenExpr):
            add_op(n.operand)
        elif isinstance(n, (PctChangeExpr, DirectionalExpr)):
            add_op(n.operand)

    walk(node)
    # Always include CLOSE and VOLUME so results table & charts have price/volume context
    for base in ("CLOSE", "VOLUME"):
        spec = IndicatorSpec(name=base)
        seen.setdefault(spec.key, spec)
    return list(seen.values())


def compile_scan(scan_id: str, node: ExpressionNode) -> CompiledScan:
    specs = extract_indicator_specs(node)
    return CompiledScan(
        scan_id=scan_id,
        required_specs=tuple(specs),
        spec_keys=frozenset(s.key for s in specs),
    )
