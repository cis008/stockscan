from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.market_engine.indicators.engine import IndicatorSnapshot
from app.scans.compiler import operand_to_spec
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
)


@dataclass
class EvaluationResult:
    ready: bool
    matched: bool
    reason: str
    indicator_values: dict[str, float] = field(default_factory=dict)
    warming_up_specs: list[str] = field(default_factory=list)


class ScanEvaluator:
    """
    Deterministic AST evaluator shared between live event processing and historical replay.
    Tracks per-(scan_id, version, instrument_id, node_path) prior values for edge-triggered
    CROSS_ABOVE / CROSS_BELOW semantics (Study Guide Sections 5.3 & 11.3).
    """

    def __init__(self) -> None:
        self._crossover_memory: dict[tuple[str, int, str, str], tuple[float, float]] = {}

    def clear_scan(self, scan_id: str) -> None:
        to_del = [k for k in self._crossover_memory if k[0] == scan_id]
        for k in to_del:
            del self._crossover_memory[k]

    def evaluate(
        self,
        *,
        scan_id: str,
        scan_version: int,
        instrument_id: str,
        expression: ExpressionNode,
        snapshots: dict[str, IndicatorSnapshot],
    ) -> EvaluationResult:
        collected_values: dict[str, float] = {}
        warming_up: list[str] = []

        def resolve_operand(op: Operand) -> tuple[float | None, float | None, tuple[float, ...] | None, str]:
            if isinstance(op, ConstantOperand):
                return op.constant, op.constant, None, str(op.constant)
            spec = operand_to_spec(op)
            assert spec is not None
            lookup_key = f"{spec.key}@{op.timeframe}" if isinstance(op, IndicatorOperand) and op.timeframe else spec.key
            snap = snapshots.get(lookup_key)
            if snap is None or snap.status != "READY" or snap.value is None:
                warming_up.append(lookup_key)
                return None, None, None, lookup_key
            collected_values[lookup_key] = round(snap.value, 4)
            return snap.value, snap.previous_value, snap.history, lookup_key

        def eval_node(node: ExpressionNode, path: str) -> tuple[bool | None, str]:
            if isinstance(node, GroupExpr):
                reasons: list[str] = []
                if node.op == "AND":
                    all_true = True
                    has_none = False
                    for idx, child in enumerate(node.children):
                        res, r_str = eval_node(child, f"{path}.AND[{idx}]")
                        reasons.append(r_str)
                        if res is False:
                            all_true = False
                        elif res is None:
                            has_none = True
                    if not all_true:
                        return False, " AND ".join(reasons)
                    if has_none:
                        return None, " AND ".join(reasons)
                    return True, " AND ".join(reasons)
                else:  # OR
                    any_true = False
                    has_none = False
                    for idx, child in enumerate(node.children):
                        res, r_str = eval_node(child, f"{path}.OR[{idx}]")
                        reasons.append(r_str)
                        if res is True:
                            any_true = True
                        elif res is None:
                            has_none = True
                    if any_true:
                        return True, " OR ".join(reasons)
                    if has_none:
                        return None, " OR ".join(reasons)
                    return False, " OR ".join(reasons)

            if isinstance(node, NotExpr):
                res, r_str = eval_node(node.child, f"{path}.NOT")
                if res is None:
                    return None, f"NOT ({r_str})"
                return (not res), f"NOT ({r_str})"

            if isinstance(node, BinaryExpr):
                l_now, l_prev, _, l_label = resolve_operand(node.left)
                r_now, r_prev, _, r_label = resolve_operand(node.right)
                if l_now is None or r_now is None:
                    return None, f"{l_label} {node.op} {r_label} [warming up]"

                if node.op == "GT":
                    ok = l_now > r_now
                    return ok, f"{l_label}({l_now:.2f}) > {r_label}({r_now:.2f})"
                if node.op == "GTE":
                    ok = l_now >= r_now
                    return ok, f"{l_label}({l_now:.2f}) >= {r_label}({r_now:.2f})"
                if node.op == "LT":
                    ok = l_now < r_now
                    return ok, f"{l_label}({l_now:.2f}) < {r_label}({r_now:.2f})"
                if node.op == "LTE":
                    ok = l_now <= r_now
                    return ok, f"{l_label}({l_now:.2f}) <= {r_label}({r_now:.2f})"
                if node.op == "EQ":
                    ok = abs(l_now - r_now) < 1e-6
                    return ok, f"{l_label}({l_now:.2f}) == {r_label}({r_now:.2f})"
                if node.op == "NE":
                    ok = abs(l_now - r_now) >= 1e-6
                    return ok, f"{l_label}({l_now:.2f}) != {r_label}({r_now:.2f})"

                mem_key = (scan_id, scan_version, instrument_id, path)
                prior = self._crossover_memory.get(mem_key)
                if prior is None:
                    if l_prev is not None and r_prev is not None:
                        prev_l, prev_r = l_prev, r_prev
                    else:
                        # No prior observation yet: initialize memory without false firing
                        self._crossover_memory[mem_key] = (l_now, r_now)
                        return False, f"{l_label} {node.op} {r_label} [baseline initialized]"
                else:
                    prev_l, prev_r = prior

                # Update crossover memory to current evaluated pair so consecutive ticks do not refire
                self._crossover_memory[mem_key] = (l_now, r_now)

                if node.op == "CROSS_ABOVE":
                    ok = (prev_l <= prev_r) and (l_now > r_now)
                    return ok, f"{l_label}({prev_l:.2f}->{l_now:.2f}) CROSS_ABOVE {r_label}({prev_r:.2f}->{r_now:.2f})"
                if node.op == "CROSS_BELOW":
                    ok = (prev_l >= prev_r) and (l_now < r_now)
                    return ok, f"{l_label}({prev_l:.2f}->{l_now:.2f}) CROSS_BELOW {r_label}({prev_r:.2f}->{r_now:.2f})"

            if isinstance(node, BetweenExpr):
                val, _, _, label = resolve_operand(node.operand)
                if val is None:
                    return None, f"{label} BETWEEN [{node.low}, {node.high}] [warming up]"
                ok = node.low <= val <= node.high
                return ok, f"{label}({val:.2f}) BETWEEN [{node.low}, {node.high}]"

            if isinstance(node, PctChangeExpr):
                val, _, hist, label = resolve_operand(node.operand)
                if val is None or hist is None or len(hist) <= node.lookback:
                    warming_up.append(label)
                    return None, f"PCT_CHANGE({label}, {node.lookback}) [warming up]"
                base = hist[-(node.lookback + 1)]
                if base == 0:
                    return False, f"PCT_CHANGE({label}) division by zero"
                pct = ((val - base) / base) * 100.0
                if node.comparator == "GT":
                    ok = pct > node.threshold
                elif node.comparator == "GTE":
                    ok = pct >= node.threshold
                elif node.comparator == "LT":
                    ok = pct < node.threshold
                else:
                    ok = pct <= node.threshold
                return ok, f"PCT_CHANGE({label}, {node.lookback})={pct:.2f}% {node.comparator} {node.threshold}%"

            if isinstance(node, DirectionalExpr):
                val, _, hist, label = resolve_operand(node.operand)
                if val is None or hist is None or len(hist) < node.bars:
                    warming_up.append(label)
                    return None, f"{node.op}({label}, {node.bars}) [warming up]"
                window = hist[-node.bars :]
                if node.op == "RISING":
                    ok = all(window[i] < window[i + 1] for i in range(len(window) - 1))
                else:
                    ok = all(window[i] > window[i + 1] for i in range(len(window) - 1))
                return ok, f"{node.op}({label}, {node.bars})={[round(x, 2) for x in window]}"

            return False, "Unsupported AST node"  # pragma: no cover

        matched_opt, reason = eval_node(expression, "root")
        # Include CLOSE and VOLUME in indicator_values when available for UI table context
        for ctx_key in ("CLOSE", "VOLUME"):
            snap = snapshots.get(ctx_key)
            if snap and snap.value is not None:
                collected_values.setdefault(ctx_key, round(snap.value, 4))

        if matched_opt is None:
            return EvaluationResult(
                ready=False,
                matched=False,
                reason=reason,
                indicator_values=collected_values,
                warming_up_specs=sorted(set(warming_up)),
            )

        return EvaluationResult(
            ready=True,
            matched=matched_opt,
            reason=reason,
            indicator_values=collected_values,
            warming_up_specs=[],
        )
