from __future__ import annotations

import asyncio
import math
import random
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.market_data.adapters.base import MarketDataAdapter
from app.market_data.instruments import Instrument, InstrumentRegistry
from app.market_data.models import IST, OHLCVBar, Timeframe

TIMEFRAME_MINUTES: dict[Timeframe, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "1d": 1440,
    "1w": 10080,
    "1mo": 43200,
}


def align_ist_boundary(dt: datetime, timeframe: Timeframe) -> tuple[datetime, datetime]:
    """
    Compute [start_time, end_time) in Asia/Kolkata.
    Intraday bars align to minute multiples; daily bars align to 09:15 IST;
    weekly bars align to Monday 09:15 IST; monthly bars align to 1st of month 09:15 IST.
    """
    ist_dt = dt.astimezone(IST)
    if timeframe == "1mo":
        day_start = ist_dt.replace(hour=9, minute=15, second=0, microsecond=0)
        if ist_dt < day_start:
            day_start = day_start - timedelta(days=1)
        month_start = day_start.replace(day=1)
        if month_start.month == 12:
            month_end = month_start.replace(year=month_start.year + 1, month=1)
        else:
            month_end = month_start.replace(month=month_start.month + 1)
        return month_start, month_end

    if timeframe == "1w":
        day_start = ist_dt.replace(hour=9, minute=15, second=0, microsecond=0)
        if ist_dt < day_start:
            day_start = day_start - timedelta(days=1)
        monday = day_start - timedelta(days=day_start.weekday())
        return monday, monday + timedelta(days=7)

    if timeframe == "1d":
        start = ist_dt.replace(hour=9, minute=15, second=0, microsecond=0)
        if ist_dt < start:
            start = start - timedelta(days=1)
        end = start + timedelta(days=1)
        return start, end

    step = TIMEFRAME_MINUTES[timeframe]
    total_minutes = ist_dt.hour * 60 + ist_dt.minute
    aligned_minutes = (total_minutes // step) * step
    start = ist_dt.replace(
        hour=aligned_minutes // 60,
        minute=aligned_minutes % 60,
        second=0,
        microsecond=0,
    )
    end = start + timedelta(minutes=step)
    return start, end


def round_to_tick(price: float, tick_size: Decimal = Decimal("0.05")) -> Decimal:
    if tick_size == Decimal("0.05"):
        return Decimal(f"{round(price * 20.0) * 0.05:.2f}")
    step = float(tick_size)
    rounded = round(price / step) * step
    return Decimal(str(rounded)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class SimulatedNSEAdapter(MarketDataAdapter):
    """
    Simulated NSE cash-equity feed and historical warm-up generator.
    Produces normalized-ready payloads with cumulative volume, sequence numbers,
    and realistic cyclical momentum so technical crossovers fire naturally.
    """

    provider_name = "sim_nse"

    def __init__(
        self,
        registry: InstrumentRegistry,
        *,
        tick_interval_sec: float = 0.25,
        seed: int = 42,
        anchor_time: datetime | None = None,
    ) -> None:
        self._registry = registry
        self._tick_interval_sec = tick_interval_sec
        self._rng = random.Random(seed)
        self._anchor_time = anchor_time or datetime.now(IST)
        self._connected = False
        self._paused = False
        self._sequences: dict[str, int] = {}
        self._prices: dict[str, float] = {}
        self._cum_volumes: dict[str, int] = {}
        self._tick_counter = 0
        self._event_log: list[dict[str, Any]] = []
        self._active_pool: list[Instrument] = self._registry.get_universe("NSE_CASH_LIQUID") or self._registry.list_all()

        for inst in self._registry.list_all():
            self._prices[inst.instrument_id] = float(inst.reference_price)
            self._cum_volumes[inst.instrument_id] = self._rng.randint(250_000, 1_500_000)
            self._sequences[inst.instrument_id] = 1000

    def set_active_instruments(self, instruments: list[Instrument]) -> None:
        if instruments:
            self._active_pool = list(instruments)
        else:
            self._active_pool = self._registry.get_universe("NSE_CASH_LIQUID") or self._registry.list_all()

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def event_log(self) -> list[dict[str, Any]]:
        return list(self._event_log)

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    def load_historical_bars(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        limit: int = 120,
    ) -> list[OHLCVBar]:
        inst = self._registry.get(instrument_id)
        if inst is None:
            return []

        # Deterministic per-instrument/timeframe seed so historical bars are stable across calls
        local_rng = random.Random(f"{inst.token}:{timeframe}:hist")
        now_start, _ = align_ist_boundary(self._anchor_time, timeframe)
        if timeframe == "1mo":
            step_delta = timedelta(days=30)
        elif timeframe == "1w":
            step_delta = timedelta(days=7)
        elif timeframe == "1d":
            step_delta = timedelta(days=1)
        else:
            step_delta = timedelta(minutes=TIMEFRAME_MINUTES[timeframe])

        # Build deterministic timestamps: skip weekends for 1d bars, exact 1st-of-month for 1mo
        bar_starts: list[datetime] = []
        if timeframe == "1mo":
            cursor = now_start.replace(day=1)
            for _ in range(limit):
                if cursor.month == 1:
                    cursor = cursor.replace(year=cursor.year - 1, month=12)
                else:
                    cursor = cursor.replace(month=cursor.month - 1)
                bar_starts.append(cursor)
            bar_starts.reverse()
        elif timeframe == "1d":
            cursor = now_start - timedelta(days=1)
            while len(bar_starts) < limit:
                if cursor.weekday() < 5:
                    bar_starts.append(cursor)
                cursor -= timedelta(days=1)
            bar_starts.reverse()
        else:
            first_start = now_start - step_delta * limit
            bar_starts = [first_start + step_delta * idx for idx in range(limit)]

        base_price = float(inst.reference_price) * 0.96
        price = base_price
        bars: list[OHLCVBar] = []
        phase = (inst.token % 17) * 0.4

        for idx, bar_start in enumerate(bar_starts):
            bar_end = bar_start + step_delta
            wave = math.sin((idx / 7.5) + phase) * 0.0035
            drift = local_rng.gauss(0.0003, 0.0028)
            open_p = price
            close_p = max(10.0, open_p * (1.0 + wave + drift))
            high_p = max(open_p, close_p) * (1.0 + abs(local_rng.gauss(0, 0.0018)))
            low_p = min(open_p, close_p) * (1.0 - abs(local_rng.gauss(0, 0.0018)))
            vol = local_rng.randint(15_000, 120_000)

            bars.append(
                OHLCVBar.model_construct(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    start_time=bar_start,
                    end_time=bar_end,
                    open=round_to_tick(open_p, inst.tick_size),
                    high=round_to_tick(high_p, inst.tick_size),
                    low=round_to_tick(low_p, inst.tick_size),
                    close=round_to_tick(close_p, inst.tick_size),
                    volume=vol,
                    finality="FINALIZED",
                    last_event_time=bar_end - timedelta(seconds=1),
                    last_sequence=None,
                )
            )
            price = close_p

        if timeframe == "1m" and bars:
            self._prices[instrument_id] = float(bars[-1].close)
        return bars

    def generate_next_raw_event(
        self,
        inst: Instrument | None = None,
        *,
        exchange_time: datetime | None = None,
    ) -> dict[str, Any]:
        instruments = self._active_pool or self._registry.list_all()
        if inst is None:
            inst = instruments[self._tick_counter % len(instruments)]

        self._tick_counter += 1
        inst_id = inst.instrument_id
        current = self._prices[inst_id]

        # Cyclical wave + noise encourages realistic RSI & MA crossovers
        wave = math.sin((self._tick_counter / 18.0) + (inst.token % 11)) * 0.0022
        shock = self._rng.gauss(0.0, 0.0019)
        next_price = max(10.0, current * (1.0 + wave + shock))
        ltp = round_to_tick(next_price, inst.tick_size)
        self._prices[inst_id] = float(ltp)

        qty = self._rng.randint(5, 850)
        self._cum_volumes[inst_id] += qty
        self._sequences[inst_id] += 1

        spread = inst.tick_size
        bid = (ltp - spread).quantize(Decimal("0.01"))
        ask = (ltp + spread).quantize(Decimal("0.01"))
        ev_time = (exchange_time or datetime.now(IST)).astimezone(IST)

        payload = {
            "event_type": "trade",
            "exchange": inst.exchange,
            "instrument_id": inst_id,
            "symbol": inst.symbol,
            "token": inst.token,
            "exchange_time": ev_time.isoformat(),
            "sequence": self._sequences[inst_id],
            "last_price": str(ltp),
            "last_quantity": qty,
            "cumulative_volume": self._cum_volumes[inst_id],
            "bid": str(bid),
            "ask": str(ask),
        }
        self._event_log.append(payload)
        if len(self._event_log) > 10_000:
            self._event_log = self._event_log[-5_000:]
        return payload

    async def stream_raw_events(self) -> AsyncIterator[dict[str, Any]]:
        heartbeat_every = 15
        count = 0
        while self._connected:
            if self._paused:
                await asyncio.sleep(0.2)
                continue
            count += 1
            if count % heartbeat_every == 0:
                yield {
                    "event_type": "heartbeat",
                    "exchange": "NSE",
                    "exchange_time": datetime.now(IST).isoformat(),
                    "sequence": count,
                }
            pool_len = len(self._active_pool)
            batch_size = min(15, max(1, pool_len // 50))
            for _ in range(batch_size):
                yield self.generate_next_raw_event()
            await asyncio.sleep(self._tick_interval_sec)
