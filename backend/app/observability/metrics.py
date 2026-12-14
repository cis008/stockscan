from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 3)


@dataclass
class LatencySummary:
    p50: float
    p95: float
    p99: float
    samples: int


class MetricsRegistry:
    """
    In-memory observability collector tracking Study Guide Section 12.2 metrics:
    feed_receive_rate, feed_disconnects, sequence_gap_count, consumer_lag,
    event_processing_ms, scan_eval_ms, feed_to_result_ms, websocket_clients/drops,
    stale_instrument_count, match_duplicate_count.
    """

    def __init__(self) -> None:
        self._event_timestamps: deque[float] = deque(maxlen=5000)
        self._event_proc_ms: deque[float] = deque(maxlen=1000)
        self._scan_eval_ms: deque[float] = deque(maxlen=1000)
        self._feed_to_result_ms: deque[float] = deque(maxlen=1000)

        self.total_events_processed: int = 0
        self.feed_disconnects: int = 0
        self.sequence_gap_count: int = 0
        self.duplicate_events_dropped: int = 0
        self.late_events_ignored: int = 0
        self.match_duplicate_count: int = 0
        self.websocket_clients: int = 0
        self.websocket_drops: int = 0
        self.consumer_lag_ms: float = 0.0
        self.queue_depth: int = 0
        self.stale_instrument_count: int = 0
        self.feed_connected: bool = False
        self.feed_paused: bool = False
        self.last_event_at: datetime | None = None

    def record_event_received(self) -> None:
        self._event_timestamps.append(time.monotonic())
        self.total_events_processed += 1

    def record_event_processing_ms(self, ms: float) -> None:
        self._event_proc_ms.append(ms)

    def record_scan_eval_ms(self, ms: float) -> None:
        self._scan_eval_ms.append(ms)

    def record_feed_to_result_ms(self, ms: float) -> None:
        self._feed_to_result_ms.append(ms)

    def feed_receive_rate(self) -> float:
        now = time.monotonic()
        cutoff = now - 5.0
        recent = [t for t in self._event_timestamps if t >= cutoff]
        return round(len(recent) / 5.0, 2)

    def _summary(self, buf: deque[float]) -> dict[str, Any]:
        vals = list(buf)
        return {
            "p50": _percentile(vals, 50),
            "p95": _percentile(vals, 95),
            "p99": _percentile(vals, 99),
            "samples": len(vals),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "feed_receive_rate": self.feed_receive_rate(),
            "feed_connected": self.feed_connected,
            "feed_paused": self.feed_paused,
            "feed_disconnects": self.feed_disconnects,
            "sequence_gap_count": self.sequence_gap_count,
            "duplicate_events_dropped": self.duplicate_events_dropped,
            "late_events_ignored": self.late_events_ignored,
            "total_events_processed": self.total_events_processed,
            "queue_depth": self.queue_depth,
            "consumer_lag_ms": round(self.consumer_lag_ms, 2),
            "event_processing_ms": self._summary(self._event_proc_ms),
            "scan_eval_ms": self._summary(self._scan_eval_ms),
            "feed_to_result_ms": self._summary(self._feed_to_result_ms),
            "websocket_clients": self.websocket_clients,
            "websocket_drops": self.websocket_drops,
            "stale_instrument_count": self.stale_instrument_count,
            "match_duplicate_count": self.match_duplicate_count,
            "last_event_at": self.last_event_at.isoformat() if self.last_event_at else None,
        }
