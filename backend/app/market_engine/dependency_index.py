from __future__ import annotations

from app.market_data.models import Timeframe
from app.scans.compiler import CompiledScan


class DependencyIndex:
    """
    Maps (instrument_id, timeframe, indicator_spec_key) -> set[scan_id].
    Ensures incoming ticks only trigger scans that depend on that instrument,
    timeframe, and changed indicator values (Study Guide Sections 5.6 & 8.1).
    """

    def __init__(self) -> None:
        self._index: dict[tuple[str, Timeframe, str], set[str]] = {}
        self._scan_keys: dict[str, list[tuple[str, Timeframe, str]]] = {}

    def register_scan(
        self,
        scan_id: str,
        instrument_ids: set[str],
        timeframe: Timeframe,
        compiled: CompiledScan,
    ) -> None:
        self.unregister_scan(scan_id)
        keys: list[tuple[str, Timeframe, str]] = []
        for inst_id in instrument_ids:
            for tf_override, spec_keys in compiled.specs_by_timeframe.items():
                effective_tf = tf_override or timeframe
                for spec_key in spec_keys:
                    k = (inst_id, effective_tf, spec_key)
                    self._index.setdefault(k, set()).add(scan_id)
                    keys.append(k)
        self._scan_keys[scan_id] = keys

    def unregister_scan(self, scan_id: str) -> None:
        old_keys = self._scan_keys.pop(scan_id, ())
        for k in old_keys:
            bucket = self._index.get(k)
            if bucket is not None:
                bucket.discard(scan_id)
                if not bucket:
                    del self._index[k]

    def lookup(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        changed_spec_keys: set[str] | frozenset[str],
    ) -> set[str]:
        affected: set[str] = set()
        for spec_key in changed_spec_keys:
            bucket = self._index.get((instrument_id, timeframe, spec_key))
            if bucket:
                affected.update(bucket)
        return affected
