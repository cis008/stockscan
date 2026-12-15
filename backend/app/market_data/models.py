from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

IST = ZoneInfo("Asia/Kolkata")

EventType = Literal["trade", "quote", "snapshot", "heartbeat"]
Timeframe = Literal["1m", "5m", "15m", "1d", "1w", "1mo"]
BarFinality = Literal["PROVISIONAL", "FINALIZED"]


class MarketEvent(BaseModel):
    """Normalized internal market event contract (Study Guide Section 2.4)."""

    model_config = ConfigDict(frozen=True)

    provider: str
    instrument_id: str
    exchange: str = "NSE"
    event_type: EventType
    exchange_time: datetime
    received_time: datetime
    sequence: int | None = None
    last_price: Decimal | None = None
    last_quantity: int | None = None
    cumulative_volume: int | None = None
    bid: Decimal | None = None
    ask: Decimal | None = None
    raw_payload_ref: str | None = None


class OHLCVBar(BaseModel):
    """Normalized OHLCV bar with explicit event-time boundaries and finality."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    timeframe: Timeframe
    start_time: datetime
    end_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int = Field(ge=0)
    finality: BarFinality
    last_event_time: datetime
    last_sequence: int | None = None
