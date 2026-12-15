from __future__ import annotations

from dataclasses import dataclass

from app.market_data.models import Timeframe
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
    specs_by_timeframe: dict[Timeframe | None, frozenset[str]]
    extra_timeframes: tuple[Timeframe, ...]


def extract_indicator_requirements(
    node: ExpressionNode,
) -> tuple[list[IndicatorSpec], dict[Timeframe | None, frozenset[str]]]:
    """Collect unique IndicatorSpecs and per-timeframe override spec keys from an AST."""
    seen: dict[str, IndicatorSpec] = {}
    by_tf: dict[Timeframe | None, set[str]] = {}

    def add_op(op: Operand) -> None:
        spec = operand_to_spec(op)
        if spec is not None:
            seen[spec.key] = spec
            tf = op.timeframe if isinstance(op, IndicatorOperand) else None
            by_tf.setdefault(tf, set()).add(spec.key)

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
    # Always include CLOSE and VOLUME on the scan's base timeframe for result context
    for base in ("CLOSE", "VOLUME"):
        spec = IndicatorSpec(name=base)
        seen.setdefault(spec.key, spec)
        by_tf.setdefault(None, set()).add(spec.key)

    frozen_by_tf = {tf: frozenset(keys) for tf, keys in by_tf.items()}
    return list(seen.values()), frozen_by_tf


def extract_indicator_specs(node: ExpressionNode) -> list[IndicatorSpec]:
    specs, _ = extract_indicator_requirements(node)
    return specs


def compile_scan(scan_id: str, node: ExpressionNode) -> CompiledScan:
    specs, by_tf = extract_indicator_requirements(node)
    extra_tfs = tuple(sorted(tf for tf in by_tf if tf is not None))
    return CompiledScan(
        scan_id=scan_id,
        required_specs=tuple(specs),
        spec_keys=frozenset(s.key for s in specs),
        specs_by_timeframe=by_tf,
        extra_timeframes=extra_tfs,
    )
