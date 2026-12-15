from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.market_data.adapters.simulated_nse import align_ist_boundary
from app.market_data.models import MarketEvent, OHLCVBar, Timeframe


@dataclass
class _ProvisionalBar:
    instrument_id: str
    timeframe: Timeframe
    start_time: datetime
    end_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    last_event_time: datetime
    last_sequence: int | None

    def to_bar(self, finality: str) -> OHLCVBar:
        return OHLCVBar(
            instrument_id=self.instrument_id,
            timeframe=self.timeframe,
            start_time=self.start_time,
            end_time=self.end_time,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            finality=finality,  # type: ignore[arg-type]
            last_event_time=self.last_event_time,
            last_sequence=self.last_sequence,
        )


@dataclass
class _VolumeTracker:
    last_cumulative: int | None = None
    resets: int = 0

    def compute_delta(self, event: MarketEvent) -> int:
        if event.cumulative_volume is not None:
            cum = event.cumulative_volume
            if self.last_cumulative is None:
                self.last_cumulative = cum
                return max(0, event.last_quantity or 0)
            if cum < self.last_cumulative:
                # Session boundary or feed reset (Study Guide Section 3.2)
                self.resets += 1
                self.last_cumulative = cum
                return max(0, cum)
            delta = cum - self.last_cumulative
            self.last_cumulative = cum
            return delta
        return max(0, event.last_quantity or 0)


@dataclass
class CandleApplyResult:
    changed_bars: list[OHLCVBar] = field(default_factory=list)
    late_events_ignored: int = 0
    volume_resets: int = 0


class CandleBuilder:
    """
    Aggregates normalized MarketEvents into multi-timeframe OHLCV bars with
    separate provisional and finalized states and cumulative-volume delta logic.
    """

    def __init__(self, timeframes: tuple[Timeframe, ...] = ("1m", "5m", "15m", "1d", "1w", "1mo")) -> None:
        self._timeframes = timeframes
        self._provisional: dict[tuple[str, Timeframe], _ProvisionalBar] = {}
        self._finalized: dict[tuple[str, Timeframe], list[OHLCVBar]] = {}
        self._volume_trackers: dict[str, _VolumeTracker] = {}
        self._late_ignored: int = 0

    @property
    def late_events_ignored(self) -> int:
        return self._late_ignored

    def seed_historical_bars(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        bars: list[OHLCVBar],
    ) -> None:
        key = (instrument_id, timeframe)
        sorted_bars = sorted(bars, key=lambda b: b.start_time)
        self._finalized[key] = [b for b in sorted_bars if b.finality == "FINALIZED"]
        self._provisional.pop(key, None)

    def get_bars(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        *,
        include_provisional: bool = True,
        limit: int = 200,
    ) -> list[OHLCVBar]:
        key = (instrument_id, timeframe)
        bars = list(self._finalized.get(key, []))
        prov = self._provisional.get(key)
        if include_provisional and prov is not None:
            bars.append(prov.to_bar("PROVISIONAL"))
        return bars[-limit:]

    def get_latest_bar(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        *,
        include_provisional: bool = True,
    ) -> OHLCVBar | None:
        key = (instrument_id, timeframe)
        prov = self._provisional.get(key)
        if include_provisional and prov is not None:
            return prov.to_bar("PROVISIONAL")
        fin = self._finalized.get(key)
        return fin[-1] if fin else None

    def apply(self, event: MarketEvent) -> CandleApplyResult:
        result = CandleApplyResult()
        if event.event_type == "heartbeat" or event.last_price is None:
            return result

        tracker = self._volume_trackers.setdefault(event.instrument_id, _VolumeTracker())
        prev_resets = tracker.resets
        vol_delta = tracker.compute_delta(event)
        if tracker.resets > prev_resets:
            result.volume_resets += 1

        price = event.last_price

        for tf in self._timeframes:
            start_t, end_t = align_ist_boundary(event.exchange_time, tf)
            key = (event.instrument_id, tf)
            finalized_list = self._finalized.setdefault(key, [])
            prov = self._provisional.get(key)

            # Watermark / late-event rule: events older than latest finalized bar are ignored for live signals
            if finalized_list and start_t <= finalized_list[-1].start_time:
                self._late_ignored += 1
                result.late_events_ignored += 1
                continue

            if prov is not None and start_t < prov.start_time:
                # Late event falling prior to current provisional bar
                self._late_ignored += 1
                result.late_events_ignored += 1
                continue

            if prov is None:
                new_prov = _ProvisionalBar(
                    instrument_id=event.instrument_id,
                    timeframe=tf,
                    start_time=start_t,
                    end_time=end_t,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=vol_delta,
                    last_event_time=event.exchange_time,
                    last_sequence=event.sequence,
                )
                self._provisional[key] = new_prov
                result.changed_bars.append(new_prov.to_bar("PROVISIONAL"))
            elif start_t == prov.start_time:
                prov.high = max(prov.high, price)
                prov.low = min(prov.low, price)
                prov.close = price
                prov.volume += vol_delta
                prov.last_event_time = max(prov.last_event_time, event.exchange_time)
                prov.last_sequence = event.sequence
                result.changed_bars.append(prov.to_bar("PROVISIONAL"))
            else:
                # Event crossed into a new candle interval -> finalize old provisional bar first
                fin_bar = prov.to_bar("FINALIZED")
                finalized_list.append(fin_bar)
                if len(finalized_list) > 500:
                    del finalized_list[: len(finalized_list) - 500]
                result.changed_bars.append(fin_bar)

                new_prov = _ProvisionalBar(
                    instrument_id=event.instrument_id,
                    timeframe=tf,
                    start_time=start_t,
                    end_time=end_t,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=vol_delta,
                    last_event_time=event.exchange_time,
                    last_sequence=event.sequence,
                )
                self._provisional[key] = new_prov
                result.changed_bars.append(new_prov.to_bar("PROVISIONAL"))

        return result
