from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from app.market_data.models import OHLCVBar, Timeframe


class MarketDataAdapter(ABC):
    """Provider adapter boundary keeping vendor-specific protocols out of core engine."""

    provider_name: str

    @abstractmethod
    async def connect(self) -> None:
        """Open connection or initialize feed state."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Gracefully close feed."""

    @abstractmethod
    async def stream_raw_events(self) -> AsyncIterator[dict[str, Any]]:
        """Yield raw provider payloads for normalization."""

    @abstractmethod
    def load_historical_bars(
        self,
        instrument_id: str,
        timeframe: Timeframe,
        limit: int = 120,
    ) -> list[OHLCVBar]:
        """Return historical finalized OHLCV bars for indicator warm-up and charts."""
