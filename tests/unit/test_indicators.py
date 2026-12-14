from __future__ import annotations

import math
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.market_data.models import IST, OHLCVBar
from app.market_engine.indicators.engine import IndicatorEngine, IndicatorSpec


def _make_bars(closes: list[float], volumes: list[int] | None = None) -> list[OHLCVBar]:
    start = datetime(2026, 12, 14, 9, 15, 0, tzinfo=IST)
    bars: list[OHLCVBar] = []
    for i, c in enumerate(closes):
        t0 = start + timedelta(minutes=i)
        t1 = t0 + timedelta(minutes=1)
        vol = volumes[i] if volumes else 1000
        bars.append(
            OHLCVBar(
                instrument_id="NSE:INFY",
                timeframe="1m",
                start_time=t0,
                end_time=t1,
                open=Decimal(str(c)),
                high=Decimal(str(c + 1)),
                low=Decimal(str(c - 1)),
                close=Decimal(str(c)),
                volume=vol,
                finality="FINALIZED",
                last_event_time=t1 - timedelta(seconds=1),
            )
        )
    return bars


def test_sma_and_ema_reference_accuracy_and_provisional_non_mutation():
    closes = [10.0, 12.0, 14.0, 16.0, 18.0]
    bars = _make_bars(closes)

    engine = IndicatorEngine()
    sma3 = IndicatorSpec(name="SMA", period=3)
    ema3 = IndicatorSpec(name="EMA", period=3)
    engine.register_spec(sma3)
    engine.register_spec(ema3)

    # First 2 bars -> WARMING_UP
    s1 = engine.update(bars[0])
    assert s1[sma3.key].status == "WARMING_UP"
    assert s1[ema3.key].status == "WARMING_UP"

    engine.update(bars[1])
    s3 = engine.update(bars[2])
    # SMA(3) on [10, 12, 14] = 12.0; EMA(3) seed = 12.0
    assert s3[sma3.key].status == "READY"
    assert s3[sma3.key].value == pytest.approx(12.0)
    assert s3[ema3.key].value == pytest.approx(12.0)

    # Provisional update must not corrupt EMA committed state
    prov = OHLCVBar(
        instrument_id="NSE:INFY",
        timeframe="1m",
        start_time=bars[3].start_time,
        end_time=bars[3].end_time,
        open=Decimal("16"),
        high=Decimal("20"),
        low=Decimal("16"),
        close=Decimal("20"),
        volume=500,
        finality="PROVISIONAL",
        last_event_time=bars[3].last_event_time,
    )
    sp = engine.update(prov)
    # alpha = 2/(3+1) = 0.5 -> 0.5*20 + 0.5*12 = 16.0
    assert sp[ema3.key].value == pytest.approx(16.0)

    # Now finalize bars[3] with close=16 -> should compute from committed 12.0, NOT 16.0
    sf = engine.update(bars[3])
    # 0.5*16 + 0.5*12 = 14.0
    assert sf[ema3.key].value == pytest.approx(14.0)
    assert sf[sma3.key].value == pytest.approx((12 + 14 + 16) / 3.0)


def test_rsi_wilder_and_zero_gain_zero_loss_edge_cases():
    engine = IndicatorEngine()
    rsi3 = IndicatorSpec(name="RSI", period=3)
    engine.register_spec(rsi3)

    # Strictly rising -> zero loss -> RSI == 100.0
    up_bars = _make_bars([100.0, 102.0, 104.0, 106.0])
    snaps = engine.seed_bars("NSE:INFY", "1m", up_bars)
    assert snaps[rsi3.key].status == "READY"
    assert snaps[rsi3.key].value == pytest.approx(100.0)

    # Flat prices -> zero gain and zero loss -> RSI == 50.0
    flat_bars = _make_bars([100.0, 100.0, 100.0, 100.0])
    snaps_flat = engine.seed_bars("NSE:INFY", "1m", flat_bars)
    assert snaps_flat[rsi3.key].value == pytest.approx(50.0)

    # Strictly falling -> zero gain -> RSI == 0.0
    down_bars = _make_bars([100.0, 98.0, 96.0, 94.0])
    snaps_down = engine.seed_bars("NSE:INFY", "1m", down_bars)
    assert snaps_down[rsi3.key].value == pytest.approx(0.0)


def test_hma_macd_atr_rel_vol_reference():
    closes = [100 + i * 0.8 + math.sin(i) * 2.0 for i in range(45)]
    vols = [1000] * 44 + [2500]
    bars = _make_bars(closes, vols)

    engine = IndicatorEngine()
    hma9 = IndicatorSpec(name="HMA", period=9)
    macd = IndicatorSpec(name="MACD", fast_period=12, slow_period=26, signal_period=9)
    macd_sig = IndicatorSpec(name="MACD_SIGNAL", fast_period=12, slow_period=26, signal_period=9)
    atr14 = IndicatorSpec(name="ATR", period=14)
    relvol10 = IndicatorSpec(name="REL_VOL", period=10)

    for s in (hma9, macd, macd_sig, atr14, relvol10):
        engine.register_spec(s)

    snaps = engine.seed_bars("NSE:INFY", "1m", bars)
    assert snaps[hma9.key].status == "READY"
    assert snaps[macd.key].status == "READY"
    assert snaps[macd_sig.key].status == "READY"
    assert snaps[atr14.key].status == "READY"
    assert snaps[atr14.key].value > 0
    assert snaps[relvol10.key].status == "READY"
    # Last bar volume is 2500 vs baseline 1000 -> REL_VOL == 2.5
    assert snaps[relvol10.key].value == pytest.approx(2.5)
