from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST, EventType, MarketEvent


def parse_ist_datetime(value: datetime | str | int | float) -> datetime:
    """Parse an ISO timestamp or epoch seconds into a timezone-aware IST datetime."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).astimezone(IST)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        dt = value
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass
class NormalizationResult:
    event: MarketEvent | None
    is_duplicate: bool = False
    sequence_gap: int = 0
    error: str | None = None


class MarketEventNormalizer:
    """
    Converts provider-specific payloads into normalized MarketEvent objects,
    enforcing Decimal prices, IST timestamps, and sequence gap/duplicate detection.
    """

    def __init__(self, registry: InstrumentRegistry) -> None:
        self._registry = registry
        self._last_sequence: dict[tuple[str, str], int] = {}

    def reset(self) -> None:
        self._last_sequence.clear()

    def normalize(
        self,
        raw: dict[str, Any],
        *,
        provider: str = "sim_nse",
        received_time: datetime | None = None,
    ) -> NormalizationResult:
        try:
            rx_time = parse_ist_datetime(received_time or datetime.now(IST))
            event_type: EventType = raw.get("event_type", "trade")

            if event_type == "heartbeat":
                inst_id = raw.get("instrument_id", "NSE:__HEARTBEAT__")
                ex_time = parse_ist_datetime(raw.get("exchange_time", rx_time))
                return NormalizationResult(
                    event=MarketEvent(
                        provider=provider,
                        instrument_id=inst_id,
                        exchange=raw.get("exchange", "NSE"),
                        event_type="heartbeat",
                        exchange_time=ex_time,
                        received_time=rx_time,
                        sequence=raw.get("sequence"),
                        raw_payload_ref=raw.get("raw_payload_ref"),
                    )
                )

            instrument_id = self._resolve_instrument_id(raw)
            if instrument_id is None:
                return NormalizationResult(event=None, error="Unknown instrument in payload")

            exchange_time = parse_ist_datetime(
                raw.get("exchange_time") or raw.get("timestamp") or rx_time
            )
            seq_raw = raw.get("sequence")
            sequence = int(seq_raw) if seq_raw is not None else None

            is_duplicate = False
            gap = 0
            if sequence is not None:
                key = (provider, instrument_id)
                prev_seq = self._last_sequence.get(key)
                if prev_seq is not None:
                    if sequence <= prev_seq:
                        is_duplicate = True
                    elif sequence > prev_seq + 1:
                        gap = sequence - prev_seq - 1
                        self._last_sequence[key] = sequence
                    else:
                        self._last_sequence[key] = sequence
                else:
                    self._last_sequence[key] = sequence

            if is_duplicate:
                return NormalizationResult(event=None, is_duplicate=True)

            last_price = to_decimal(raw.get("last_price") if "last_price" in raw else raw.get("ltp"))
            last_qty = raw.get("last_quantity") if "last_quantity" in raw else raw.get("qty")
            cum_vol = raw.get("cumulative_volume") if "cumulative_volume" in raw else raw.get("volume")
            bid = to_decimal(raw.get("bid"))
            ask = to_decimal(raw.get("ask"))

            event = MarketEvent(
                provider=provider,
                instrument_id=instrument_id,
                exchange=raw.get("exchange", "NSE"),
                event_type=event_type,
                exchange_time=exchange_time,
                received_time=rx_time,
                sequence=sequence,
                last_price=last_price,
                last_quantity=int(last_qty) if last_qty is not None else None,
                cumulative_volume=int(cum_vol) if cum_vol is not None else None,
                bid=bid,
                ask=ask,
                raw_payload_ref=raw.get("raw_payload_ref"),
            )
            return NormalizationResult(event=event, sequence_gap=gap)
        except Exception as exc:  # pragma: no cover - defensive boundary
            return NormalizationResult(event=None, error=str(exc))

    def _resolve_instrument_id(self, raw: dict[str, Any]) -> str | None:
        if "instrument_id" in raw:
            inst = self._registry.get(str(raw["instrument_id"]))
            return inst.instrument_id if inst else None
        if "token" in raw:
            inst = self._registry.get_by_token(int(raw["token"]))
            return inst.instrument_id if inst else None
        if "symbol" in raw:
            inst = self._registry.get_by_symbol(str(raw["symbol"]))
            return inst.instrument_id if inst else None
        return None
