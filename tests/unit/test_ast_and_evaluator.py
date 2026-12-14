from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST, OHLCVBar
from app.market_engine.indicators.engine import IndicatorSnapshot
from app.scans.ast_validator import ASTValidationError, validate_expression, validate_scan_request
from app.scans.evaluator import ScanEvaluator
from app.scans.lifecycle import MatchManager
from app.scans.schema import (
    BinaryExpr,
    ConstantOperand,
    GroupExpr,
    IndicatorOperand,
    ScanCreateRequest,
    ScanDefinition,
)


def test_ast_validation_rejects_invalid_operators_periods_and_nesting():
    reg = InstrumentRegistry()

    # Unknown indicator
    with pytest.raises(ASTValidationError):
        validate_expression(
            BinaryExpr(
                op="GT",
                left=IndicatorOperand(indicator="MAGIC_ALPHA", period=14),
                right=ConstantOperand(constant=50),
            )
        )

    # Period out of range
    with pytest.raises(ASTValidationError):
        validate_expression(
            BinaryExpr(
                op="GT",
                left=IndicatorOperand(indicator="RSI", period=500),
                right=ConstantOperand(constant=50),
            )
        )

    # MACD fast >= slow
    with pytest.raises(ASTValidationError):
        validate_expression(
            BinaryExpr(
                op="GT",
                left=IndicatorOperand(indicator="MACD", fast_period=26, slow_period=12, signal_period=9),
                right=ConstantOperand(constant=0),
            )
        )

    # Excessive nesting > 8
    deep: GroupExpr | BinaryExpr = BinaryExpr(
        op="GT",
        left=IndicatorOperand(indicator="RSI", period=14),
        right=ConstantOperand(constant=50),
    )
    for _ in range(9):
        deep = GroupExpr(op="AND", children=[deep])
    with pytest.raises(ASTValidationError):
        validate_expression(deep)

    # Unknown universe
    req = ScanCreateRequest(
        name="Bad Universe",
        universe="CRYPTO_PERPS",
        timeframe="1m",
        evaluation="intrabar",
        expression=BinaryExpr(
            op="GT",
            left=IndicatorOperand(indicator="RSI", period=14),
            right=ConstantOperand(constant=50),
        ),
    )
    with pytest.raises(ASTValidationError):
        validate_scan_request(req, reg)


def test_crossover_fires_once_and_idempotency_blocks_duplicates():
    evaluator = ScanEvaluator()
    match_mgr = MatchManager()
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=IST)

    expr = BinaryExpr(
        op="CROSS_ABOVE",
        left=IndicatorOperand(indicator="EMA", period=9),
        right=IndicatorOperand(indicator="EMA", period=21),
    )
    scan = ScanDefinition(
        scan_id="scan_cross",
        user_id="usr_1",
        name="EMA Cross",
        version=1,
        status="ACTIVE",
        universe="NSE_CASH_LIQUID",
        timeframe="1m",
        evaluation="intrabar",
        expression=expr,
        created_at=now,
        updated_at=now,
    )
    bar = OHLCVBar(
        instrument_id="NSE:RELIANCE",
        timeframe="1m",
        start_time=now,
        end_time=now,
        open=Decimal("2950"),
        high=Decimal("2960"),
        low=Decimal("2945"),
        close=Decimal("2955"),
        volume=1000,
        finality="PROVISIONAL",
        last_event_time=now,
        last_sequence=101,
    )

    # Tick 1: EMA9 <= EMA21 (below) -> initializes memory, false
    res1 = evaluator.evaluate(
        scan_id=scan.scan_id,
        scan_version=1,
        instrument_id="NSE:RELIANCE",
        expression=expr,
        snapshots={
            "EMA:9": IndicatorSnapshot("EMA:9", "READY", 2940.0, 2938.0),
            "EMA:21": IndicatorSnapshot("EMA:21", "READY", 2945.0, 2944.0),
        },
    )
    assert res1.ready and not res1.matched

    # Tick 2: EMA9 crosses above EMA21 -> True -> match_entered
    res2 = evaluator.evaluate(
        scan_id=scan.scan_id,
        scan_version=1,
        instrument_id="NSE:RELIANCE",
        expression=expr,
        snapshots={
            "EMA:9": IndicatorSnapshot("EMA:9", "READY", 2950.0, 2940.0),
            "EMA:21": IndicatorSnapshot("EMA:21", "READY", 2946.0, 2945.0),
        },
    )
    assert res2.matched is True
    tr2 = match_mgr.apply_idempotently(scan=scan, symbol="RELIANCE", bar=bar, eval_result=res2, observed_at=now)
    assert tr2.emitted and tr2.event_type == "match_entered"

    # Tick 3: EMA9 remains above EMA21 -> crossover must NOT refire
    res3 = evaluator.evaluate(
        scan_id=scan.scan_id,
        scan_version=1,
        instrument_id="NSE:RELIANCE",
        expression=expr,
        snapshots={
            "EMA:9": IndicatorSnapshot("EMA:9", "READY", 2954.0, 2940.0),
            "EMA:21": IndicatorSnapshot("EMA:21", "READY", 2947.0, 2945.0),
        },
    )
    assert res3.matched is False
    tr3 = match_mgr.apply_idempotently(scan=scan, symbol="RELIANCE", bar=bar, eval_result=res3, observed_at=now)
    assert tr3.event_type == "match_exited"

    # Re-sending exact same ENTERED idempotency key in same candle must be suppressed
    tr_dup = match_mgr.apply_idempotently(scan=scan, symbol="RELIANCE", bar=bar, eval_result=res2, observed_at=now)
    assert tr_dup.emitted is False
    assert tr_dup.duplicate_suppressed is True
