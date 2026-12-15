from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.market_data.models import OHLCVBar, Timeframe

IndicatorStatus = Literal["WARMING_UP", "READY", "STALE", "ERROR"]


@dataclass(frozen=True)
class IndicatorSpec:
    """Canonical key for a shared indicator calculation."""

    name: str  # e.g., CLOSE, SMA, EMA, RSI, MACD, MACD_SIGNAL, MACD_HIST, HMA, ATR, REL_VOL
    period: int = 14
    fast_period: int = 12
    slow_period: int = 26
    signal_period: int = 9

    @property
    def key(self) -> str:
        n = self.name.upper()
        if n in ("CLOSE", "OPEN", "HIGH", "LOW", "VOLUME", "LTP"):
            return n
        if n in ("MACD", "MACD_SIGNAL", "MACD_HIST"):
            return f"{n}:{self.fast_period}:{self.slow_period}:{self.signal_period}"
        return f"{n}:{self.period}"


@dataclass(frozen=True)
class IndicatorSnapshot:
    spec_key: str
    status: IndicatorStatus
    value: float | None
    previous_value: float | None
    history: tuple[float, ...] = ()
    updated_at: datetime | None = None
    bar_start_time: datetime | None = None
    finality: str = "PROVISIONAL"


class _BaseSeriesState:
    def apply_finalized(self, bar: OHLCVBar) -> None:
        raise NotImplementedError

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        raise NotImplementedError


class _BarFieldState(_BaseSeriesState):
    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.committed: deque[float] = deque(maxlen=64)
        self.last_bar: OHLCVBar | None = None

    def _extract(self, bar: OHLCVBar) -> float:
        name = self.spec.name.upper()
        if name in ("CLOSE", "LTP"):
            return float(bar.close)
        if name == "OPEN":
            return float(bar.open)
        if name == "HIGH":
            return float(bar.high)
        if name == "LOW":
            return float(bar.low)
        if name == "VOLUME":
            return float(bar.volume)
        raise ValueError(f"Unsupported bar field: {name}")

    def apply_finalized(self, bar: OHLCVBar) -> None:
        self.committed.append(self._extract(bar))
        self.last_bar = bar

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if active_bar is None:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
            )
        val = self._extract(active_bar)
        hist = list(self.committed)
        if provisional_bar is not None:
            prev = hist[-1] if hist else None
            hist_out = tuple((hist + [val])[-32:])
            finality = "PROVISIONAL"
        else:
            prev = hist[-2] if len(hist) >= 2 else None
            hist_out = tuple(hist[-32:])
            finality = "FINALIZED"
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=active_bar.last_event_time,
            bar_start_time=active_bar.start_time,
            finality=finality,
        )


class _SMAState(_BaseSeriesState):
    """O(1) rolling sum Simple Moving Average."""

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.window: deque[float] = deque(maxlen=self.n)
        self.rolling_sum: float = 0.0
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def apply_finalized(self, bar: OHLCVBar) -> None:
        c = float(bar.close)
        if len(self.window) == self.n:
            self.rolling_sum -= self.window[0]
        self.window.append(c)
        self.rolling_sum += c
        self.last_bar = bar
        if len(self.window) == self.n:
            self.history.append(self.rolling_sum / self.n)

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            val = self.history[-1]
            prev = self.history[-2] if len(self.history) >= 2 else None
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=val,
                previous_value=prev,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        c = float(provisional_bar.close)
        if len(self.window) < self.n - 1:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )
        if len(self.window) == self.n - 1:
            val = (self.rolling_sum + c) / self.n
        else:
            val = (self.rolling_sum - self.window[0] + c) / self.n
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


class _EMAState(_BaseSeriesState):
    """SMA-seeded recursive EMA with non-mutating provisional preview."""

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.alpha = 2.0 / (self.n + 1.0)
        self.seed_closes: list[float] = []
        self.ema: float | None = None
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def apply_finalized(self, bar: OHLCVBar) -> None:
        c = float(bar.close)
        self.last_bar = bar
        if self.ema is None:
            self.seed_closes.append(c)
            if len(self.seed_closes) == self.n:
                self.ema = sum(self.seed_closes) / self.n
                self.history.append(self.ema)
        else:
            self.ema = self.alpha * c + (1.0 - self.alpha) * self.ema
            self.history.append(self.ema)

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if self.ema is None:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            prev = self.history[-2] if len(self.history) >= 2 else None
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=self.ema,
                previous_value=prev,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        c = float(provisional_bar.close)
        if self.ema is None:
            if len(self.seed_closes) + 1 < self.n:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=provisional_bar.last_event_time,
                    bar_start_time=provisional_bar.start_time,
                    finality="PROVISIONAL",
                )
            val = (sum(self.seed_closes) + c) / self.n
        else:
            val = self.alpha * c + (1.0 - self.alpha) * self.ema
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


def _compute_rsi(avg_gain: float, avg_loss: float) -> float:
    if avg_gain == 0.0 and avg_loss == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    if avg_gain == 0.0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


class _RSIState(_BaseSeriesState):
    """Wilder-smoothed RSI with documented zero-gain/zero-loss edge cases."""

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.prev_close: float | None = None
        self.seed_gains: list[float] = []
        self.seed_losses: list[float] = []
        self.avg_gain: float | None = None
        self.avg_loss: float | None = None
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def apply_finalized(self, bar: OHLCVBar) -> None:
        c = float(bar.close)
        self.last_bar = bar
        if self.prev_close is None:
            self.prev_close = c
            return
        delta = c - self.prev_close
        self.prev_close = c
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)

        if self.avg_gain is None or self.avg_loss is None:
            self.seed_gains.append(gain)
            self.seed_losses.append(loss)
            if len(self.seed_gains) == self.n:
                self.avg_gain = sum(self.seed_gains) / self.n
                self.avg_loss = sum(self.seed_losses) / self.n
                self.history.append(_compute_rsi(self.avg_gain, self.avg_loss))
        else:
            self.avg_gain = (self.avg_gain * (self.n - 1) + gain) / self.n
            self.avg_loss = (self.avg_loss * (self.n - 1) + loss) / self.n
            self.history.append(_compute_rsi(self.avg_gain, self.avg_loss))

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            val = self.history[-1]
            prev = self.history[-2] if len(self.history) >= 2 else None
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=val,
                previous_value=prev,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        if self.prev_close is None:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )

        delta = float(provisional_bar.close) - self.prev_close
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)

        if self.avg_gain is None or self.avg_loss is None:
            if len(self.seed_gains) + 1 < self.n:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=provisional_bar.last_event_time,
                    bar_start_time=provisional_bar.start_time,
                    finality="PROVISIONAL",
                )
            ag = (sum(self.seed_gains) + gain) / self.n
            al = (sum(self.seed_losses) + loss) / self.n
        else:
            ag = (self.avg_gain * (self.n - 1) + gain) / self.n
            al = (self.avg_loss * (self.n - 1) + loss) / self.n

        val = _compute_rsi(ag, al)
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


class _MACDState(_BaseSeriesState):
    """MACD / Signal / Histogram backed by fast, slow, and signal EMAs."""

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.fast = _EMAState(IndicatorSpec(name="EMA", period=spec.fast_period))
        self.slow = _EMAState(IndicatorSpec(name="EMA", period=spec.slow_period))
        self.sig_n = max(1, spec.signal_period)
        self.sig_alpha = 2.0 / (self.sig_n + 1.0)
        self.sig_seeds: list[float] = []
        self.signal_ema: float | None = None
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def _select(self, macd_val: float, sig_val: float | None) -> float | None:
        name = self.spec.name.upper()
        if name == "MACD":
            return macd_val
        if sig_val is None:
            return None
        if name == "MACD_SIGNAL":
            return sig_val
        return macd_val - sig_val

    def apply_finalized(self, bar: OHLCVBar) -> None:
        self.last_bar = bar
        self.fast.apply_finalized(bar)
        self.slow.apply_finalized(bar)
        if self.fast.ema is None or self.slow.ema is None:
            return
        macd_val = self.fast.ema - self.slow.ema
        if self.signal_ema is None:
            self.sig_seeds.append(macd_val)
            if len(self.sig_seeds) == self.sig_n:
                self.signal_ema = sum(self.sig_seeds) / self.sig_n
        else:
            self.signal_ema = self.sig_alpha * macd_val + (1.0 - self.sig_alpha) * self.signal_ema

        out = self._select(macd_val, self.signal_ema)
        if out is not None:
            self.history.append(out)

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=self.history[-1],
                previous_value=self.history[-2] if len(self.history) >= 2 else None,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        f_snap = self.fast.snapshot(provisional_bar)
        s_snap = self.slow.snapshot(provisional_bar)
        if f_snap.value is None or s_snap.value is None:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )

        macd_val = f_snap.value - s_snap.value
        sig_val: float | None = None
        if self.signal_ema is not None:
            sig_val = self.sig_alpha * macd_val + (1.0 - self.sig_alpha) * self.signal_ema
        elif len(self.sig_seeds) + 1 >= self.sig_n:
            sig_val = (sum(self.sig_seeds) + macd_val) / self.sig_n

        val = self._select(macd_val, sig_val)
        if val is None:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


def _wma(values: list[float], period: int) -> float:
    """Weighted Moving Average over the trailing `period` items of `values`."""
    slice_vals = values[-period:]
    denom = period * (period + 1) / 2.0
    weighted = sum((idx + 1) * v for idx, v in enumerate(slice_vals))
    return weighted / denom


class _HMAState(_BaseSeriesState):
    """
    Hull Moving Average:
    HMA(n) = WMA(2 * WMA(P, round(n/2)) - WMA(P, n), round(sqrt(n)))
    Rounding rule (Section 4.5): Python round(), clamped to >= 1.
    """

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.half_n = max(1, int(round(self.n / 2.0)))
        self.sqrt_n = max(1, int(round(math.sqrt(self.n))))
        self.required_bars = self.n + self.sqrt_n - 1
        self.closes: deque[float] = deque(maxlen=self.required_bars + 4)
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def _compute_from_closes(self, closes: list[float]) -> float | None:
        if len(closes) < self.required_bars:
            return None
        raw_hma_series: list[float] = []
        # We need the last sqrt_n values of (2*WMA(n/2) - WMA(n))
        start_idx = len(closes) - self.sqrt_n + 1
        for end_idx in range(start_idx, len(closes) + 1):
            sub = closes[:end_idx]
            w_half = _wma(sub, self.half_n)
            w_full = _wma(sub, self.n)
            raw_hma_series.append(2.0 * w_half - w_full)
        return _wma(raw_hma_series, self.sqrt_n)

    def apply_finalized(self, bar: OHLCVBar) -> None:
        self.last_bar = bar
        self.closes.append(float(bar.close))
        val = self._compute_from_closes(list(self.closes))
        if val is not None:
            self.history.append(val)

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=self.history[-1],
                previous_value=self.history[-2] if len(self.history) >= 2 else None,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        combined = list(self.closes) + [float(provisional_bar.close)]
        val = self._compute_from_closes(combined)
        if val is None:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


class _ATRState(_BaseSeriesState):
    """Wilder-smoothed Average True Range."""

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.prev_close: float | None = None
        self.seed_trs: list[float] = []
        self.atr: float | None = None
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def _tr(self, bar: OHLCVBar) -> float:
        h = float(bar.high)
        l = float(bar.low)
        if self.prev_close is None:
            return h - l
        return max(h - l, abs(h - self.prev_close), abs(l - self.prev_close))

    def apply_finalized(self, bar: OHLCVBar) -> None:
        tr = self._tr(bar)
        self.prev_close = float(bar.close)
        self.last_bar = bar
        if self.atr is None:
            self.seed_trs.append(tr)
            if len(self.seed_trs) == self.n:
                self.atr = sum(self.seed_trs) / self.n
                self.history.append(self.atr)
        else:
            self.atr = (self.atr * (self.n - 1) + tr) / self.n
            self.history.append(self.atr)

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=self.history[-1],
                previous_value=self.history[-2] if len(self.history) >= 2 else None,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        tr = self._tr(provisional_bar)
        if self.atr is None:
            if len(self.seed_trs) + 1 < self.n:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=provisional_bar.last_event_time,
                    bar_start_time=provisional_bar.start_time,
                    finality="PROVISIONAL",
                )
            val = (sum(self.seed_trs) + tr) / self.n
        else:
            val = (self.atr * (self.n - 1) + tr) / self.n
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


class _RelVolState(_BaseSeriesState):
    """
    Relative volume = current bar volume / average of last `period` COMPLETED bars.
    (Study Guide Section 4.6)
    """

    def __init__(self, spec: IndicatorSpec) -> None:
        self.spec = spec
        self.n = max(1, spec.period)
        self.completed_vols: deque[int] = deque(maxlen=self.n)
        self.vol_sum: int = 0
        self.history: deque[float] = deque(maxlen=32)
        self.last_bar: OHLCVBar | None = None

    def apply_finalized(self, bar: OHLCVBar) -> None:
        self.last_bar = bar
        if len(self.completed_vols) == self.n:
            avg_baseline = self.vol_sum / self.n
            rel = (bar.volume / avg_baseline) if avg_baseline > 0 else 1.0
            self.history.append(rel)
            self.vol_sum -= self.completed_vols[0]
        self.completed_vols.append(bar.volume)
        self.vol_sum += bar.volume

    def snapshot(self, provisional_bar: OHLCVBar | None) -> IndicatorSnapshot:
        active_bar = provisional_bar or self.last_bar
        if provisional_bar is None:
            if not self.history:
                return IndicatorSnapshot(
                    spec_key=self.spec.key,
                    status="WARMING_UP",
                    value=None,
                    previous_value=None,
                    updated_at=active_bar.last_event_time if active_bar else None,
                    bar_start_time=active_bar.start_time if active_bar else None,
                    finality="FINALIZED",
                )
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="READY",
                value=self.history[-1],
                previous_value=self.history[-2] if len(self.history) >= 2 else None,
                history=tuple(self.history),
                updated_at=active_bar.last_event_time if active_bar else None,
                bar_start_time=active_bar.start_time if active_bar else None,
                finality="FINALIZED",
            )

        if len(self.completed_vols) < self.n:
            return IndicatorSnapshot(
                spec_key=self.spec.key,
                status="WARMING_UP",
                value=None,
                previous_value=None,
                updated_at=provisional_bar.last_event_time,
                bar_start_time=provisional_bar.start_time,
                finality="PROVISIONAL",
            )
        avg_baseline = self.vol_sum / self.n
        val = (provisional_bar.volume / avg_baseline) if avg_baseline > 0 else 1.0
        prev = self.history[-1] if self.history else None
        hist_out = tuple((list(self.history) + [val])[-32:])
        return IndicatorSnapshot(
            spec_key=self.spec.key,
            status="READY",
            value=val,
            previous_value=prev,
            history=hist_out,
            updated_at=provisional_bar.last_event_time,
            bar_start_time=provisional_bar.start_time,
            finality="PROVISIONAL",
        )


def _create_state(spec: IndicatorSpec) -> _BaseSeriesState:
    name = spec.name.upper()
    if name in ("CLOSE", "OPEN", "HIGH", "LOW", "VOLUME", "LTP"):
        return _BarFieldState(spec)
    if name == "SMA":
        return _SMAState(spec)
    if name == "EMA":
        return _EMAState(spec)
    if name == "RSI":
        return _RSIState(spec)
    if name in ("MACD", "MACD_SIGNAL", "MACD_HIST"):
        return _MACDState(spec)
    if name == "HMA":
        return _HMAState(spec)
    if name == "ATR":
        return _ATRState(spec)
    if name == "REL_VOL":
        return _RelVolState(spec)
    raise ValueError(f"Unsupported indicator: {spec.name}")


class IndicatorEngine:
    """
    Shared incremental indicator state store keyed by (instrument_id, timeframe, spec_key).
    Multiple scans requiring the same indicator reuse one shared calculation.
    """

    def __init__(self) -> None:
        self._specs: dict[str, IndicatorSpec] = {}
        self._specs_by_tf: dict[Timeframe, dict[str, IndicatorSpec]] = {}
        self._states: dict[tuple[str, Timeframe, str], _BaseSeriesState] = {}
        self._latest_snapshots: dict[tuple[str, Timeframe], dict[str, IndicatorSnapshot]] = {}
        self._finalized_bars_cache: dict[tuple[str, Timeframe], list[OHLCVBar]] = {}
        self._latest_provisional: dict[tuple[str, Timeframe], OHLCVBar] = {}

    def register_spec(self, spec: IndicatorSpec, timeframe: Timeframe | None = None) -> None:
        """Ensure an indicator spec is tracked and warmed up for relevant cached bars."""
        is_new_global = spec.key not in self._specs
        self._specs[spec.key] = spec
        if timeframe is not None:
            tf_map = self._specs_by_tf.setdefault(timeframe, {})
            is_new_for_tf = spec.key not in tf_map
            tf_map[spec.key] = spec
            if not is_new_for_tf:
                return
        elif not is_new_global:
            return

        # Warm up only for relevant (instrument, timeframe) bar histories missing this spec
        for (inst_id, tf), bars in self._finalized_bars_cache.items():
            if timeframe is not None and tf != timeframe:
                continue
            s_key = (inst_id, tf, spec.key)
            if s_key in self._states:
                continue
            state = _create_state(spec)
            for b in bars:
                state.apply_finalized(b)
            self._states[s_key] = state
            prov = self._latest_provisional.get((inst_id, tf))
            snaps = self._latest_snapshots.setdefault((inst_id, tf), {})
            snaps[spec.key] = state.snapshot(prov)

    def seed_bars(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        bars: list[OHLCVBar],
    ) -> dict[str, IndicatorSnapshot]:
        key = (instrument_id, timeframe)
        sorted_bars = sorted((b for b in bars if b.finality == "FINALIZED"), key=lambda b: b.start_time)
        self._finalized_bars_cache[key] = sorted_bars[-500:]
        target_specs = self._specs_by_tf.get(timeframe) or self._specs
        out: dict[str, IndicatorSnapshot] = {}
        for spec_key, spec in target_specs.items():
            state = _create_state(spec)
            for b in sorted_bars:
                state.apply_finalized(b)
            self._states[(instrument_id, timeframe, spec_key)] = state
            out[spec_key] = state.snapshot(None)
        self._latest_snapshots[key] = out
        return out

    def update(self, bar: OHLCVBar) -> dict[str, IndicatorSnapshot]:
        """Update registered indicators for (bar.instrument_id, bar.timeframe)."""
        pair = (bar.instrument_id, bar.timeframe)
        out: dict[str, IndicatorSnapshot] = {}
        target_specs = self._specs_by_tf.get(bar.timeframe) or self._specs

        if bar.finality == "FINALIZED":
            hist = self._finalized_bars_cache.setdefault(pair, [])
            hist.append(bar)
            if len(hist) > 500:
                del hist[: len(hist) - 500]
            self._latest_provisional.pop(pair, None)
            for spec_key, spec in target_specs.items():
                s_key = (bar.instrument_id, bar.timeframe, spec_key)
                state = self._states.get(s_key)
                if state is None:
                    state = _create_state(spec)
                    self._states[s_key] = state
                state.apply_finalized(bar)
                out[spec_key] = state.snapshot(None)
        else:
            self._latest_provisional[pair] = bar
            for spec_key, spec in target_specs.items():
                s_key = (bar.instrument_id, bar.timeframe, spec_key)
                state = self._states.get(s_key)
                if state is None:
                    state = _create_state(spec)
                    for prev_bar in self._finalized_bars_cache.get(pair, []):
                        state.apply_finalized(prev_bar)
                    self._states[s_key] = state
                out[spec_key] = state.snapshot(bar)

        self._latest_snapshots[pair] = out
        return out

    def get_snapshots(
        self,
        instrument_id: str,
        timeframe: Timeframe,
    ) -> dict[str, IndicatorSnapshot]:
        return dict(self._latest_snapshots.get((instrument_id, timeframe), {}))
