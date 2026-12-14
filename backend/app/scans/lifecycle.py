from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.market_data.models import OHLCVBar
from app.scans.evaluator import EvaluationResult
from app.scans.schema import MatchRecord, MatchState, ScanDefinition


@dataclass
class MatchTransition:
    emitted: bool
    event_type: str | None  # "match_entered" | "match_updated" | "match_exited" | None
    record: MatchRecord | None
    duplicate_suppressed: bool = False


class MatchManager:
    """
    Manages match lifecycle (ENTERED -> STILL_MATCHING -> EXITED -> RE-ENTERED)
    and deterministic idempotency keys so retries or duplicate ticks never emit
    duplicate entry/exit signals (Study Guide Section 5.5).
    """

    def __init__(self) -> None:
        self._current_state: dict[tuple[str, str], MatchState] = {}
        self._ever_matched: set[tuple[str, str]] = set()
        self._active_matches: dict[tuple[str, str], MatchRecord] = {}
        self._seen_idempotency_keys: set[str] = set()
        self._duplicate_suppressed_count: int = 0

    @property
    def duplicate_suppressed_count(self) -> int:
        return self._duplicate_suppressed_count

    def clear_scan(self, scan_id: str) -> None:
        for key in [k for k in self._current_state if k[0] == scan_id]:
            del self._current_state[key]
        for key in [k for k in self._active_matches if k[0] == scan_id]:
            del self._active_matches[key]
        for key in [k for k in self._ever_matched if k[0] == scan_id]:
            self._ever_matched.discard(key)

    def get_active_matches(self, scan_id: str) -> list[MatchRecord]:
        return [rec for (sid, _), rec in self._active_matches.items() if sid == scan_id]

    def seed_active_match(self, record: MatchRecord) -> None:
        key = (record.scan_id, record.instrument_id)
        if record.state in ("ENTERED", "STILL_MATCHING", "RE-ENTERED"):
            self._current_state[key] = record.state
            self._active_matches[key] = record
            self._ever_matched.add(key)
        self._seen_idempotency_keys.add(record.idempotency_key)

    def apply_idempotently(
        self,
        *,
        scan: ScanDefinition,
        symbol: str,
        bar: OHLCVBar,
        eval_result: EvaluationResult,
        observed_at: datetime,
    ) -> MatchTransition:
        if not eval_result.ready:
            return MatchTransition(emitted=False, event_type=None, record=None)

        key = (scan.scan_id, bar.instrument_id)
        prev_state = self._current_state.get(key)
        was_active = prev_state in ("ENTERED", "STILL_MATCHING", "RE-ENTERED")
        candle_key = bar.start_time.isoformat()

        if eval_result.matched:
            if not was_active:
                new_state: MatchState = "RE-ENTERED" if key in self._ever_matched else "ENTERED"
                event_type = "match_entered"
                rule_event = "ENTRY"
            else:
                new_state = "STILL_MATCHING"
                event_type = "match_updated"
                rule_event = f"UPDATE:{bar.last_sequence or observed_at.timestamp()}"
        else:
            if was_active:
                new_state = "EXITED"
                event_type = "match_exited"
                rule_event = "EXITED"
            else:
                return MatchTransition(emitted=False, event_type=None, record=None)

        event_key = f"{scan.scan_id}:v{scan.version}:{bar.instrument_id}:{scan.timeframe}:{rule_event}:{candle_key}"
        idempotency_key = event_key

        # Deduplicate discrete entry/exit transitions for the same scan/version/instrument/candle
        if event_type in ("match_entered", "match_exited") and idempotency_key in self._seen_idempotency_keys:
            self._duplicate_suppressed_count += 1
            return MatchTransition(
                emitted=False,
                event_type=None,
                record=None,
                duplicate_suppressed=True,
            )

        self._seen_idempotency_keys.add(idempotency_key)
        if len(self._seen_idempotency_keys) > 20_000:
            # Keep memory bounded while retaining recent keys
            self._seen_idempotency_keys = set(list(self._seen_idempotency_keys)[-10_000:])

        record = MatchRecord(
            scan_id=scan.scan_id,
            scan_version=scan.version,
            user_id=scan.user_id,
            instrument_id=bar.instrument_id,
            symbol=symbol,
            timeframe=scan.timeframe,
            state=new_state,
            event_key=event_key,
            idempotency_key=idempotency_key,
            ltp=float(bar.close),
            volume=bar.volume,
            indicator_values=eval_result.indicator_values,
            reason=eval_result.reason,
            evaluation_mode=scan.evaluation,
            finality=bar.finality,
            vendor_timestamp=bar.last_event_time,
            observed_at=observed_at,
            sequence=bar.last_sequence,
        )

        self._current_state[key] = new_state
        if new_state in ("ENTERED", "STILL_MATCHING", "RE-ENTERED"):
            self._ever_matched.add(key)
            self._active_matches[key] = record
        else:
            self._active_matches.pop(key, None)

        return MatchTransition(emitted=True, event_type=event_type, record=record)
