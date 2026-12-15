from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.market_data.adapters.base import MarketDataAdapter
from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST, MarketEvent, OHLCVBar, Timeframe
from app.market_data.normalizer import MarketEventNormalizer
from app.market_engine.candles import CandleBuilder
from app.market_engine.dependency_index import DependencyIndex
from app.market_engine.indicators.engine import IndicatorEngine, IndicatorSpec
from app.observability.metrics import MetricsRegistry
from app.scans.compiler import CompiledScan, compile_scan
from app.scans.evaluator import ScanEvaluator
from app.scans.lifecycle import MatchManager, MatchTransition
from app.scans.schema import MatchRecord, ScanDefinition
from app.storage.database import StorageRepository


@dataclass
class QuoteState:
    instrument_id: str
    symbol: str
    last_price: float
    cumulative_volume: int
    bid: float | None
    ask: float | None
    exchange_time: datetime
    received_time: datetime
    sequence: int | None
    stale: bool = False


class EventProcessor:
    """
    Core low-latency pipeline (Study Guide Section 8.1):
    normalize -> quote state -> CandleBuilder -> IndicatorEngine -> DependencyIndex
    -> ScanEvaluator -> MatchManager -> durable storage + WebSocket stream.
    """

    def __init__(
        self,
        *,
        registry: InstrumentRegistry,
        storage: StorageRepository,
        metrics: MetricsRegistry,
        adapter: MarketDataAdapter,
        stale_threshold_sec: float = 10.0,
    ) -> None:
        self.registry = registry
        self.storage = storage
        self.metrics = metrics
        self.adapter = adapter
        self.stale_threshold_sec = stale_threshold_sec

        self.normalizer = MarketEventNormalizer(registry)
        self.candle_builder = CandleBuilder()
        self.indicator_engine = IndicatorEngine()
        self.dependency_index = DependencyIndex()
        self.evaluator = ScanEvaluator()
        self.match_manager = MatchManager()

        self._scans: dict[str, ScanDefinition] = {}
        self._compiled: dict[str, CompiledScan] = {}
        self._quotes: dict[str, QuoteState] = {}
        self._warmed_pairs: set[tuple[str, Timeframe]] = set()
        self._last_heartbeat_at: datetime | None = None

        # Register core bar fields so snapshots always expose price/volume
        for base in ("CLOSE", "OPEN", "HIGH", "LOW", "VOLUME", "LTP"):
            spec = IndicatorSpec(name=base)
            for tf in ("1m", "5m", "15m", "1d", "1w", "1mo"):
                self.indicator_engine.register_spec(spec, tf)  # type: ignore[arg-type]

    def ensure_warmed_up(self, instrument_id: str, timeframe: Timeframe) -> None:
        """Lazily seed historical finalized bars for (instrument_id, timeframe) on demand."""
        key = (instrument_id, timeframe)
        if key in self._warmed_pairs:
            return
        inst = self.registry.get(instrument_id)
        if inst is None:
            return
        bars = self.adapter.load_historical_bars(instrument_id, timeframe, limit=120)
        if bars:
            self.candle_builder.seed_historical_bars(instrument_id, timeframe, bars)
            self.indicator_engine.seed_bars(instrument_id, timeframe, bars)
            if instrument_id not in self._quotes:
                last_bar = bars[-1]
                self._quotes[instrument_id] = QuoteState(
                    instrument_id=instrument_id,
                    symbol=inst.symbol,
                    last_price=float(last_bar.close),
                    cumulative_volume=last_bar.volume,
                    bid=None,
                    ask=None,
                    exchange_time=last_bar.last_event_time,
                    received_time=last_bar.last_event_time,
                    sequence=None,
                    stale=False,
                )
        self._warmed_pairs.add(key)

    def warmup_from_adapter(self, timeframes: tuple[Timeframe, ...] = ("1m", "5m", "15m", "1d", "1w", "1mo")) -> None:
        """Seed core liquid universe at startup; additional equities warm up lazily on demand."""
        core = self.registry.get_universe("NSE_CASH_LIQUID") or self.registry.list_all()[:50]
        for inst in core:
            for tf in timeframes:
                self.ensure_warmed_up(inst.instrument_id, tf)

    def _merged_snapshots(self, scan: ScanDefinition, instrument_id: str) -> dict[str, Any]:
        snaps = self.indicator_engine.get_snapshots(instrument_id, scan.timeframe)
        compiled = self._compiled.get(scan.scan_id)
        if compiled and compiled.extra_timeframes:
            for tf in compiled.extra_timeframes:
                self.ensure_warmed_up(instrument_id, tf)
                extra = self.indicator_engine.get_snapshots(instrument_id, tf)
                for k, v in extra.items():
                    snaps[f"{k}@{tf}"] = v
        return snaps

    def _sync_adapter_active_pool(self) -> None:
        if not hasattr(self.adapter, "set_active_instruments"):
            return
        active_ids: set[str] = self.registry.universe_ids("NSE_CASH_LIQUID")
        for scan in self._scans.values():
            if scan.status == "ACTIVE":
                active_ids.update(self.registry.universe_ids(scan.universe))
        pool = [inst for iid in active_ids if (inst := self.registry.get(iid)) is not None]
        self.adapter.set_active_instruments(pool)  # type: ignore[attr-defined]

    def sync_scans_from_storage(self) -> None:
        for scan in self.storage.list_scans():
            self.upsert_scan(scan)
            for m in self.storage.list_matches(scan.scan_id, limit=50):
                if m.state in ("ENTERED", "STILL_MATCHING", "RE-ENTERED"):
                    self.match_manager.seed_active_match(m)

    def upsert_scan(self, scan: ScanDefinition) -> None:
        self._scans[scan.scan_id] = scan
        compiled = compile_scan(scan.scan_id, scan.expression)
        self._compiled[scan.scan_id] = compiled
        spec_by_key = {s.key: s for s in compiled.required_specs}
        for tf_override, spec_keys in compiled.specs_by_timeframe.items():
            target_tf = tf_override or scan.timeframe
            for sk in spec_keys:
                if sk in spec_by_key:
                    self.indicator_engine.register_spec(spec_by_key[sk], target_tf)

        if scan.status == "ACTIVE":
            inst_ids = self.registry.universe_ids(scan.universe)
            self.dependency_index.register_scan(
                scan.scan_id,
                inst_ids,
                scan.timeframe,
                compiled,
            )
            self._sync_adapter_active_pool()
            # Run initial evaluation over warmed-up bars so newly created scans populate immediately
            self._evaluate_scan_warmup(scan)
        else:
            self.dependency_index.unregister_scan(scan.scan_id)
            self._sync_adapter_active_pool()

    def remove_scan(self, scan_id: str) -> None:
        self._scans.pop(scan_id, None)
        self._compiled.pop(scan_id, None)
        self.dependency_index.unregister_scan(scan_id)
        self.evaluator.clear_scan(scan_id)
        self.match_manager.clear_scan(scan_id)
        self._sync_adapter_active_pool()

    def _evaluate_scan_warmup(self, scan: ScanDefinition) -> list[MatchTransition]:
        transitions: list[MatchTransition] = []
        new_records: list[MatchRecord] = []
        now = datetime.now(IST)
        for inst in self.registry.get_universe(scan.universe):
            self.ensure_warmed_up(inst.instrument_id, scan.timeframe)
            bar = self.candle_builder.get_latest_bar(inst.instrument_id, scan.timeframe, include_provisional=True)
            if bar is None:
                continue
            snaps = self._merged_snapshots(scan, inst.instrument_id)
            res = self.evaluator.evaluate(
                scan_id=scan.scan_id,
                scan_version=scan.version,
                instrument_id=inst.instrument_id,
                expression=scan.expression,
                snapshots=snaps,
            )
            transition = self.match_manager.apply_idempotently(
                scan=scan,
                symbol=inst.symbol,
                bar=bar,
                eval_result=res,
                observed_at=now,
            )
            if transition.emitted and transition.record is not None:
                new_records.append(transition.record)
                transitions.append(transition)
        if new_records:
            self.storage.record_matches_batch(new_records)
        return transitions

    def get_scan_snapshot(self, scan_id: str) -> dict[str, Any] | None:
        scan = self._scans.get(scan_id) or self.storage.get_scan(scan_id)
        if scan is None:
            return None
        matches = [m.model_dump(mode="json") for m in self.match_manager.get_active_matches(scan_id)]
        return {
            "type": "snapshot",
            "scan_id": scan.scan_id,
            "status": scan.status,
            "version": scan.version,
            "matches": matches,
        }

    def get_quotes(self) -> list[dict[str, Any]]:
        self.refresh_staleness()
        return [
            {
                "instrument_id": q.instrument_id,
                "symbol": q.symbol,
                "last_price": q.last_price,
                "cumulative_volume": q.cumulative_volume,
                "bid": q.bid,
                "ask": q.ask,
                "exchange_time": q.exchange_time.isoformat(),
                "received_time": q.received_time.isoformat(),
                "sequence": q.sequence,
                "stale": q.stale,
            }
            for q in self._quotes.values()
        ]

    def refresh_staleness(self, now: datetime | None = None) -> int:
        ref = (now or datetime.now(IST)).astimezone(IST)
        cutoff = ref - timedelta(seconds=self.stale_threshold_sec)
        stale_count = 0
        for q in self._quotes.values():
            q.stale = (not self.metrics.feed_connected) or (q.received_time < cutoff)
            if q.stale:
                stale_count += 1
        self.metrics.stale_instrument_count = stale_count
        return stale_count

    def process_raw_event(
        self,
        raw: dict[str, Any],
        *,
        provider: str = "sim_nse",
        received_time: datetime | None = None,
    ) -> list[tuple[str, MatchRecord]]:
        norm = self.normalizer.normalize(raw, provider=provider, received_time=received_time)
        if norm.is_duplicate:
            self.metrics.duplicate_events_dropped += 1
            return []
        if norm.sequence_gap > 0:
            self.metrics.sequence_gap_count += norm.sequence_gap
        if norm.event is None:
            return []
        return self.on_market_event(norm.event)

    def on_market_event(self, event: MarketEvent) -> list[tuple[str, MatchRecord]]:
        """Execute one market event through the dependency-driven incremental pipeline."""
        t_start = time.perf_counter()
        self.metrics.record_event_received()
        self.metrics.last_event_at = event.received_time

        lag_ms = max(0.0, (event.received_time - event.exchange_time).total_seconds() * 1000.0)
        self.metrics.consumer_lag_ms = lag_ms

        if event.event_type == "heartbeat":
            self._last_heartbeat_at = event.received_time
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            self.metrics.record_event_processing_ms(elapsed_ms)
            return []

        inst = self.registry.get(event.instrument_id)
        if inst is None:
            return []

        if event.last_price is not None:
            prev_q = self._quotes.get(event.instrument_id)
            self._quotes[event.instrument_id] = QuoteState(
                instrument_id=event.instrument_id,
                symbol=inst.symbol,
                last_price=float(event.last_price),
                cumulative_volume=event.cumulative_volume
                if event.cumulative_volume is not None
                else (prev_q.cumulative_volume if prev_q else 0),
                bid=float(event.bid) if event.bid is not None else (prev_q.bid if prev_q else None),
                ask=float(event.ask) if event.ask is not None else (prev_q.ask if prev_q else None),
                exchange_time=event.exchange_time,
                received_time=event.received_time,
                sequence=event.sequence,
                stale=False,
            )

        candle_res = self.candle_builder.apply(event)
        if candle_res.late_events_ignored:
            self.metrics.late_events_ignored += candle_res.late_events_ignored

        emitted: list[tuple[str, MatchRecord]] = []
        observed_now = datetime.now(IST)

        for changed_bar in candle_res.changed_bars:
            changed_snaps = self.indicator_engine.update(changed_bar)
            affected_scan_ids = self.dependency_index.lookup(
                event.instrument_id,
                changed_bar.timeframe,
                set(changed_snaps.keys()),
            )
            for scan_id in affected_scan_ids:
                scan = self._scans.get(scan_id)
                if scan is None or scan.status != "ACTIVE":
                    continue
                target_bar = (
                    changed_bar
                    if changed_bar.timeframe == scan.timeframe
                    else self.candle_builder.get_latest_bar(event.instrument_id, scan.timeframe, include_provisional=True)
                )
                if target_bar is None:
                    continue
                if scan.evaluation == "candle_close" and target_bar.finality != "FINALIZED":
                    continue

                eval_start = time.perf_counter()
                eval_snaps = (
                    self._merged_snapshots(scan, event.instrument_id)
                    if (self._compiled.get(scan_id) and self._compiled[scan_id].extra_timeframes)
                    else changed_snaps
                )
                eval_res = self.evaluator.evaluate(
                    scan_id=scan.scan_id,
                    scan_version=scan.version,
                    instrument_id=event.instrument_id,
                    expression=scan.expression,
                    snapshots=eval_snaps,
                )
                self.metrics.record_scan_eval_ms((time.perf_counter() - eval_start) * 1000.0)

                transition = self.match_manager.apply_idempotently(
                    scan=scan,
                    symbol=inst.symbol,
                    bar=target_bar,
                    eval_result=eval_res,
                    observed_at=observed_now,
                )
                if transition.duplicate_suppressed:
                    self.metrics.match_duplicate_count = self.match_manager.duplicate_suppressed_count
                if transition.emitted and transition.record is not None and transition.event_type is not None:
                    if transition.event_type in ("match_entered", "match_exited"):
                        self.storage.record_match(transition.record)
                    emitted.append((transition.event_type, transition.record))
                    f2r_ms = max(0.0, (observed_now - event.exchange_time).total_seconds() * 1000.0)
                    self.metrics.record_feed_to_result_ms(f2r_ms)

        self.metrics.record_event_processing_ms((time.perf_counter() - t_start) * 1000.0)
        return emitted
