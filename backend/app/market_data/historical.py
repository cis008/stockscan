from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

import httpx

from app.market_data.adapters.simulated_nse import SimulatedNSEAdapter, TIMEFRAME_MINUTES
from app.market_data.instruments import Instrument
from app.market_data.models import IST, OHLCVBar, Timeframe
from app.market_data.normalizer import parse_ist_datetime

DataSource = Literal["yahoo_nse", "simulated", "csv"]

_CACHE: dict[tuple[str, Timeframe, str], tuple[float, list[OHLCVBar]]] = {}
_CACHE_TTL_SEC = 600.0


def _to_dec(val: float) -> Decimal:
    return Decimal(str(round(val, 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def fetch_yahoo_nse_bars(
    instrument: Instrument,
    timeframe: Timeframe,
    range_str: str = "1y",
) -> list[OHLCVBar]:
    """
    Fetch real historical OHLCV bars for an NSE symbol (<SYMBOL>.NS) from Yahoo Finance v8 chart API.
    Note: Yahoo restricts 1m to 7d and intraday 5m/15m to 60d.
    """
    effective_range = range_str
    if timeframe == "1m" and range_str not in ("1d", "5d", "7d"):
        effective_range = "5d"
    elif timeframe in ("5m", "15m") and range_str in ("6mo", "1y", "2y", "5y"):
        effective_range = "60d"

    cache_key = (instrument.symbol, timeframe, effective_range)
    now_mono = time.monotonic()
    cached = _CACHE.get(cache_key)
    if cached is not None and (now_mono - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]

    yahoo_symbol = f"{instrument.symbol}.NS"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
    daily_days_map = {
        "5d": 7,
        "1mo": 31,
        "3mo": 92,
        "6mo": 183,
        "1y": 366,
        "2y": 731,
        "3y": 1096,
        "5y": 1827,
        "10y": 3653,
        "max": 7305,
    }
    yf_interval = "1wk" if timeframe == "1w" else "1mo" if timeframe == "1mo" else timeframe
    if timeframe in ("1d", "1w", "1mo") and effective_range in daily_days_map:
        p2 = int(time.time())
        p1 = p2 - daily_days_map[effective_range] * 86400
        params: dict[str, str | int] = {"interval": yf_interval, "period1": p1, "period2": p2}
    else:
        params = {"interval": yf_interval, "range": effective_range}
    headers = {"User-Agent": "Mozilla/5.0"}

    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    chart = payload.get("chart", {})
    if chart.get("error"):
        raise ValueError(f"Yahoo Finance error for {yahoo_symbol}: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        raise ValueError(f"No historical data returned for {yahoo_symbol}")

    result = results[0]
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    step = (
        timedelta(days=30)
        if timeframe == "1mo"
        else timedelta(days=7)
        if timeframe == "1w"
        else timedelta(days=1)
        if timeframe == "1d"
        else timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    )
    bars: list[OHLCVBar] = []
    seen_starts: set[datetime] = set()

    for idx, ts in enumerate(timestamps):
        if idx >= len(opens) or idx >= len(highs) or idx >= len(lows) or idx >= len(closes):
            break
        o, h, l, c = opens[idx], highs[idx], lows[idx], closes[idx]
        if o is None or h is None or l is None or c is None:
            continue
        v_raw = volumes[idx] if idx < len(volumes) and volumes[idx] is not None else 0
        dt_start = datetime.fromtimestamp(int(ts), tz=IST)
        if timeframe in ("1d", "1w", "1mo"):
            dt_start = dt_start.replace(hour=9, minute=15, second=0, microsecond=0)
        if dt_start in seen_starts:
            continue
        seen_starts.add(dt_start)
        dt_end = dt_start + step
        bars.append(
            OHLCVBar(
                instrument_id=instrument.instrument_id,
                timeframe=timeframe,
                start_time=dt_start,
                end_time=dt_end,
                open=_to_dec(float(o)),
                high=_to_dec(float(h)),
                low=_to_dec(float(l)),
                close=_to_dec(float(c)),
                volume=max(0, int(v_raw)),
                finality="FINALIZED",
                last_event_time=dt_end - timedelta(seconds=1),
            )
        )

    bars.sort(key=lambda b: b.start_time)
    _CACHE[cache_key] = (now_mono, bars)
    return bars


def parse_csv_bars(
    instrument_id: str,
    timeframe: Timeframe,
    csv_text: str,
) -> list[OHLCVBar]:
    """Parse user-uploaded OHLCV CSV into finalized IST OHLCVBar objects."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV must contain a header row (date/time, open, high, low, close, volume)")

    norm_map = {col.strip().lower(): col for col in reader.fieldnames}
    time_col = norm_map.get("date") or norm_map.get("timestamp") or norm_map.get("time") or norm_map.get("datetime")
    if not time_col:
        raise ValueError("CSV missing date/time/timestamp column")

    step = (
        timedelta(days=30)
        if timeframe == "1mo"
        else timedelta(days=7)
        if timeframe == "1w"
        else timedelta(days=1)
        if timeframe == "1d"
        else timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
    )
    bars: list[OHLCVBar] = []
    for row in reader:
        t_raw = (row.get(time_col) or "").strip()
        if not t_raw:
            continue
        dt_start = parse_ist_datetime(t_raw)
        if timeframe == "1d" and dt_start.hour == 0 and dt_start.minute == 0:
            dt_start = dt_start.replace(hour=9, minute=15)
        dt_end = dt_start + step
        o = _to_dec(float(row[norm_map["open"]].replace(",", "")))
        h = _to_dec(float(row[norm_map["high"]].replace(",", "")))
        l = _to_dec(float(row[norm_map["low"]].replace(",", "")))
        c = _to_dec(float(row[norm_map["close"]].replace(",", "")))
        vol_col = norm_map.get("volume") or norm_map.get("vol")
        v = int(float(row[vol_col].replace(",", ""))) if vol_col and row.get(vol_col) else 0
        bars.append(
            OHLCVBar(
                instrument_id=instrument_id,
                timeframe=timeframe,
                start_time=dt_start,
                end_time=dt_end,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=max(0, v),
                finality="FINALIZED",
                last_event_time=dt_end - timedelta(seconds=1),
            )
        )
    bars.sort(key=lambda b: b.start_time)
    if not bars:
        raise ValueError("No valid OHLCV rows found in CSV")
    return bars


def load_simulated_backtest_bars(
    adapter: SimulatedNSEAdapter,
    instrument_id: str,
    timeframe: Timeframe,
    range_str: str = "1y",
) -> list[OHLCVBar]:
    if timeframe == "1mo":
        limit_by_range = {
            "5d": 3,
            "1mo": 6,
            "3mo": 12,
            "6mo": 18,
            "1y": 24,
            "2y": 36,
            "3y": 48,
            "5y": 60,
            "10y": 120,
            "max": 240,
        }
    elif timeframe == "1d":
        limit_by_range = {
            "5d": 10,
            "1mo": 22,
            "3mo": 65,
            "6mo": 126,
            "1y": 252,
            "2y": 504,
            "3y": 756,
            "5y": 1260,
            "10y": 2520,
            "max": 3500,
        }
    else:
        limit_by_range = {
            "5d": 250,
            "1mo": 400,
            "3mo": 500,
            "6mo": 600,
            "1y": 800,
            "2y": 1000,
            "3y": 1200,
            "5y": 1500,
            "10y": 1500,
            "max": 1500,
        }
    limit = limit_by_range.get(range_str, 500)
    return adapter.load_historical_bars(instrument_id, timeframe, limit=limit)
