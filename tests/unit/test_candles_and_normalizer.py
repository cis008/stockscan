from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST
from app.market_data.normalizer import MarketEventNormalizer
from app.market_engine.candles import CandleBuilder


def test_candle_boundaries_ist_exact():
    reg = InstrumentRegistry()
    norm = MarketEventNormalizer(reg)
    cb = CandleBuilder(timeframes=("1m", "5m"))

    t1 = datetime(2026, 12, 14, 9, 15, 0, tzinfo=IST)
    t2 = datetime(2026, 12, 14, 9, 19, 59, tzinfo=IST)
    t3 = datetime(2026, 12, 14, 9, 20, 0, tzinfo=IST)  # exact boundary -> belongs to [09:20, 09:25)

    e1 = norm.normalize(
        {"symbol": "RELIANCE", "exchange_time": t1.isoformat(), "sequence": 1, "last_price": "2900.00", "cumulative_volume": 1000}
    ).event
    e2 = norm.normalize(
        {"symbol": "RELIANCE", "exchange_time": t2.isoformat(), "sequence": 2, "last_price": "2910.00", "cumulative_volume": 1500}
    ).event
    e3 = norm.normalize(
        {"symbol": "RELIANCE", "exchange_time": t3.isoformat(), "sequence": 3, "last_price": "2905.00", "cumulative_volume": 1700}
    ).event

    assert e1 and e2 and e3
    cb.apply(e1)
    cb.apply(e2)
    res3 = cb.apply(e3)

    bars_5m = cb.get_bars("NSE:RELIANCE", "5m", include_provisional=True)
    assert len(bars_5m) == 2
    assert bars_5m[0].finality == "FINALIZED"
    assert bars_5m[0].start_time == datetime(2026, 12, 14, 9, 15, 0, tzinfo=IST)
    assert bars_5m[0].end_time == datetime(2026, 12, 14, 9, 20, 0, tzinfo=IST)
    assert bars_5m[0].open == Decimal("2900.00")
    assert bars_5m[0].high == Decimal("2910.00")
    assert bars_5m[0].close == Decimal("2910.00")
    assert bars_5m[0].volume == 500

    assert bars_5m[1].finality == "PROVISIONAL"
    assert bars_5m[1].start_time == datetime(2026, 12, 14, 9, 20, 0, tzinfo=IST)
    assert bars_5m[1].open == Decimal("2905.00")
    assert bars_5m[1].volume == 200
    assert any(b.timeframe == "5m" and b.finality == "FINALIZED" for b in res3.changed_bars)


def test_cumulative_volume_reset_and_duplicates_and_late_events():
    reg = InstrumentRegistry()
    norm = MarketEventNormalizer(reg)
    cb = CandleBuilder(timeframes=("1m",))

    t1 = datetime(2026, 12, 14, 9, 15, 10, tzinfo=IST)
    t2 = datetime(2026, 12, 14, 9, 15, 30, tzinfo=IST)
    t3 = datetime(2026, 12, 14, 9, 16, 5, tzinfo=IST)
    t_late = datetime(2026, 12, 14, 9, 15, 45, tzinfo=IST)

    r1 = norm.normalize({"symbol": "TCS", "exchange_time": t1.isoformat(), "sequence": 10, "last_price": "4100", "cumulative_volume": 5000})
    # Duplicate sequence must be dropped
    r_dup = norm.normalize({"symbol": "TCS", "exchange_time": t1.isoformat(), "sequence": 10, "last_price": "4100", "cumulative_volume": 5000})
    assert r_dup.is_duplicate is True
    assert r_dup.event is None

    # Gap + cumulative volume reset (cum_vol dropped from 5000 -> 300)
    r2 = norm.normalize({"symbol": "TCS", "exchange_time": t2.isoformat(), "sequence": 13, "last_price": "4110", "cumulative_volume": 300})
    assert r2.sequence_gap == 2

    cb.apply(r1.event)
    res2 = cb.apply(r2.event)
    assert res2.volume_resets == 1
    bar_curr = cb.get_latest_bar("NSE:TCS", "1m")
    assert bar_curr is not None and bar_curr.volume == 300

    # Advance to next minute, finalizing 09:15 bar
    r3 = norm.normalize({"symbol": "TCS", "exchange_time": t3.isoformat(), "sequence": 14, "last_price": "4115", "cumulative_volume": 450})
    cb.apply(r3.event)

    # Late event for finalized 09:15 bar is ignored per watermark policy
    r_late = norm.normalize({"symbol": "TCS", "exchange_time": t_late.isoformat(), "sequence": 15, "last_price": "4090", "cumulative_volume": 460})
    res_late = cb.apply(r_late.event)
    assert res_late.late_events_ignored == 1
    bars = cb.get_bars("NSE:TCS", "1m", include_provisional=True)
    assert bars[0].low == Decimal("4100")  # untouched by late event


def test_full_nse_equity_master_loaded_and_searchable():
    reg = InstrumentRegistry()
    all_eq = reg.get_universe("NSE_ALL_EQ")
    all_listed = reg.get_universe("NSE_ALL_LISTED")
    assert len(all_listed) > 2000
    assert len(all_eq) > 2000
    assert len(reg.get_universe("NSE_CASH_LIQUID")) == 12
    hits = reg.search("MRF")
    assert any(h.symbol == "MRF" for h in hits)
