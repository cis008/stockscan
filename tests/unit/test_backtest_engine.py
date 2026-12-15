from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.backtest.engine import BacktestRequest, run_backtest
from app.main import create_app
from app.market_data.historical import parse_csv_bars
from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST, OHLCVBar
from app.scans.schema import BinaryExpr, ConstantOperand, IndicatorOperand


def _bar(day_idx: int, o: float, h: float, l: float, c: float) -> OHLCVBar:
    t0 = datetime(2026, 1, 1, 9, 15, tzinfo=IST) + timedelta(days=day_idx)
    t1 = t0 + timedelta(days=1)
    return OHLCVBar(
        instrument_id="NSE:RELIANCE",
        timeframe="1d",
        start_time=t0,
        end_time=t1,
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(l)),
        close=Decimal(str(c)),
        volume=100_000,
        finality="FINALIZED",
        last_event_time=t1 - timedelta(seconds=1),
    )


def test_backtest_no_lookahead_next_bar_open_vs_bar_close():
    reg = InstrumentRegistry()
    inst = reg.get("NSE:RELIANCE")
    assert inst is not None

    # Signal CLOSE > 100 fires on bar 1 (close=105). Bar 2 opens at 110.
    bars = [
        _bar(0, 90, 95, 88, 92),
        _bar(1, 95, 106, 94, 105),
        _bar(2, 110, 115, 108, 112),
        _bar(3, 112, 118, 111, 116),
    ]
    expr = BinaryExpr(op="GT", left=IndicatorOperand(indicator="CLOSE"), right=ConstantOperand(constant=100))

    res_next = run_backtest(
        scan_id="s1",
        scan_name="Test",
        scan_version=1,
        expression=expr,
        timeframe="1d",
        bars_by_instrument={inst.instrument_id: (inst, bars)},
        config=BacktestRequest(
            instrument_id=inst.instrument_id,
            timeframe="1d",
            data_source="simulated",
            fill_timing="next_bar_open",
            commission_pct=0.0,
            slippage_ticks=0,
            stop_loss_pct=None,
            take_profit_pct=None,
            max_hold_bars=None,
        ),
    )
    assert len(res_next.trades) == 1
    assert res_next.trades[0].entry_price == pytest.approx(110.0)

    res_close = run_backtest(
        scan_id="s1",
        scan_name="Test",
        scan_version=1,
        expression=expr,
        timeframe="1d",
        bars_by_instrument={inst.instrument_id: (inst, bars)},
        config=BacktestRequest(
            instrument_id=inst.instrument_id,
            timeframe="1d",
            data_source="simulated",
            fill_timing="bar_close",
            commission_pct=0.0,
            slippage_ticks=0,
            stop_loss_pct=None,
            take_profit_pct=None,
            max_hold_bars=None,
        ),
    )
    assert len(res_close.trades) == 1
    assert res_close.trades[0].entry_price == pytest.approx(105.0)


def test_backtest_stop_loss_checked_conservatively_before_take_profit_and_slippage():
    reg = InstrumentRegistry()
    inst = reg.get("NSE:RELIANCE")
    assert inst is not None

    # Signal at bar 0 close=100 -> enters at bar 1 open=100.
    # Bar 2 has BOTH low=90 (below 5% SL=95) AND high=120 (above 10% TP=110) -> SL wins conservatively.
    bars = [
        _bar(0, 95, 101, 94, 100),
        _bar(1, 100, 102, 99, 101),
        _bar(2, 101, 120, 90, 115),
    ]
    expr = BinaryExpr(op="GT", left=IndicatorOperand(indicator="CLOSE"), right=ConstantOperand(constant=99))
    res = run_backtest(
        scan_id="s2",
        scan_name="SL Test",
        scan_version=1,
        expression=expr,
        timeframe="1d",
        bars_by_instrument={inst.instrument_id: (inst, bars)},
        config=BacktestRequest(
            instrument_id=inst.instrument_id,
            timeframe="1d",
            data_source="simulated",
            fill_timing="next_bar_open",
            commission_pct=0.1,
            slippage_ticks=2,  # 2 * 0.05 = 0.10
            stop_loss_pct=5.0,
            take_profit_pct=10.0,
            max_hold_bars=10,
        ),
    )
    assert len(res.trades) == 1
    tr = res.trades[0]
    assert tr.entry_price == pytest.approx(100.10)  # +0.10 adverse slippage
    assert tr.exit_reason == "STOP_LOSS"
    assert tr.pnl < 0
    assert res.summary.total_commission_paid > 0


def test_csv_parser_and_backtest_api_endpoint():
    csv_data = "\n".join(
        [
            "date,open,high,low,close,volume",
            "2026-01-01,100,102,99,101,10000",
            "2026-01-02,101,105,100,104,12000",
            "2026-01-03,104,108,103,107,15000",
            "2026-01-04,107,112,106,110,18000",
            "2026-01-05,110,115,109,114,20000",
        ]
    )
    parsed = parse_csv_bars("NSE:RELIANCE", "1d", csv_data)
    assert len(parsed) == 5

    app = create_app(db_path=":memory:", start_worker=False)
    with TestClient(app) as client:
        tok = client.post("/api/auth/demo").json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}
        scans = client.get("/api/scans", headers=headers).json()
        scan_id = scans[0]["scan_id"]

        # Simulated universe/single backtest
        r_sim = client.post(
            f"/api/scans/{scan_id}/backtest",
            headers=headers,
            json={
                "instrument_id": "NSE:RELIANCE",
                "timeframe": "1d",
                "data_source": "simulated",
                "range_str": "6mo",
            },
        )
        assert r_sim.status_code == 200
        body = r_sim.json()
        assert body["symbols_tested"] == ["RELIANCE"]
        assert body["bars_evaluated"] >= 100
        assert len(body["equity_curve"]) > 0
        assert len(body["bars"]) == body["bars_evaluated"]

        # CSV backtest
        r_csv = client.post(
            f"/api/scans/{scan_id}/backtest",
            headers=headers,
            json={
                "instrument_id": "NSE:RELIANCE",
                "timeframe": "1d",
                "data_source": "csv",
                "csv_content": csv_data,
            },
        )
        assert r_csv.status_code == 200
        assert r_csv.json()["bars_evaluated"] == 5


def test_multitimeframe_weekly_rsi_and_seeded_chartink_scan():
    from app.scans.schema import GroupExpr

    reg = InstrumentRegistry()
    inst = reg.get("NSE:RELIANCE")
    assert inst is not None

    # 120 rising weekday bars (~24 weeks) -> warms up both 1d EMA/SMA(20) and 1w RSI(14)
    bars: list[OHLCVBar] = []
    d = 0
    idx = 0
    while len(bars) < 120:
        t0 = datetime(2026, 1, 5, 9, 15, tzinfo=IST) + timedelta(days=d)
        d += 1
        if t0.weekday() >= 5:
            continue
        px = 100.0 + idx * 1.5
        bars.append(
            OHLCVBar(
                instrument_id="NSE:RELIANCE",
                timeframe="1d",
                start_time=t0,
                end_time=t0 + timedelta(days=1),
                open=Decimal(str(px)),
                high=Decimal(str(px + 1)),
                low=Decimal(str(px - 0.5)),
                close=Decimal(str(px + 0.5)),
                volume=100_000,
                finality="FINALIZED",
                last_event_time=t0 + timedelta(hours=6),
            )
        )
        idx += 1

    expr = GroupExpr(
        op="AND",
        children=[
            BinaryExpr(op="GT", left=IndicatorOperand(indicator="RSI", period=14, timeframe="1w"), right=ConstantOperand(constant=60)),
            BinaryExpr(op="GT", left=IndicatorOperand(indicator="RSI", period=14), right=ConstantOperand(constant=60)),
        ],
    )
    res = run_backtest(
        scan_id="s_mtf",
        scan_name="Multi-TF",
        scan_version=1,
        expression=expr,
        timeframe="1d",
        bars_by_instrument={inst.instrument_id: (inst, bars)},
        config=BacktestRequest(
            instrument_id=inst.instrument_id,
            timeframe="1d",
            data_source="simulated",
            max_hold_bars=10,
        ),
    )
    assert res.summary.total_trades >= 1

    # Verify seeded Chartink scan exists on demo user
    app = create_app(db_path=":memory:", start_worker=False)
    with TestClient(app) as client:
        tok = client.post("/api/auth/demo").json()["access_token"]
        scans = client.get("/api/scans", headers={"Authorization": f"Bearer {tok}"}).json()
        assert any(s["scan_id"] == "scan_chartink_ema20" for s in scans)


def test_monthly_1mo_boundary_and_backtest():
    from app.market_data.adapters.simulated_nse import SimulatedNSEAdapter, align_ist_boundary

    # Dec 15, 2026 -> [2026-12-01 09:15, 2027-01-01 09:15)
    start_dec, end_dec = align_ist_boundary(datetime(2026, 12, 15, 14, 0, tzinfo=IST), "1mo")
    assert start_dec == datetime(2026, 12, 1, 9, 15, tzinfo=IST)
    assert end_dec == datetime(2027, 1, 1, 9, 15, tzinfo=IST)

    reg = InstrumentRegistry()
    inst = reg.get("NSE:RELIANCE")
    assert inst is not None
    adapter = SimulatedNSEAdapter(reg)
    monthly_bars = adapter.load_historical_bars(inst.instrument_id, "1mo", limit=60)
    assert len(monthly_bars) == 60
    assert all(b.start_time.day == 1 for b in monthly_bars)

    expr = BinaryExpr(op="GT", left=IndicatorOperand(indicator="RSI", period=14), right=ConstantOperand(constant=50))
    res = run_backtest(
        scan_id="s_mo",
        scan_name="Monthly RSI",
        scan_version=1,
        expression=expr,
        timeframe="1mo",
        bars_by_instrument={inst.instrument_id: (inst, monthly_bars)},
        config=BacktestRequest(
            instrument_id=inst.instrument_id,
            timeframe="1mo",
            data_source="simulated",
            max_hold_bars=6,
        ),
    )
    assert res.timeframe == "1mo"
    assert res.bars_evaluated == 60
