from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from app.market_data.adapters.simulated_nse import SimulatedNSEAdapter
from app.market_data.models import IST
from app.market_engine.event_processor import EventProcessor
from app.observability.metrics import MetricsRegistry
from app.realtime.websocket import WebSocketGateway


class FeedWorker:
    """
    Separates market feed ingestion from evaluation via a bounded asyncio queue
    (backpressure, Study Guide Section 7.4) and drives WebSocket delta delivery.
    """

    def __init__(
        self,
        *,
        adapter: SimulatedNSEAdapter,
        processor: EventProcessor,
        gateway: WebSocketGateway,
        metrics: MetricsRegistry,
        queue_maxsize: int = 2048,
    ) -> None:
        self.adapter = adapter
        self.processor = processor
        self.gateway = gateway
        self.metrics = metrics
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_maxsize)
        self._running = False
        self._tasks: list[asyncio.Task[Any]] = []

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        await self.adapter.connect()
        self.metrics.feed_connected = True
        self.metrics.feed_paused = self.adapter.is_paused
        self._tasks = [
            asyncio.create_task(self._ingest_loop(), name="feed-ingest"),
            asyncio.create_task(self._consume_loop(), name="event-consumer"),
            asyncio.create_task(self._heartbeat_loop(), name="ws-heartbeat"),
        ]

    async def stop(self) -> None:
        self._running = False
        await self.adapter.disconnect()
        self.metrics.feed_connected = False
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    async def simulate_disconnect(self) -> None:
        await self.adapter.disconnect()
        self.metrics.feed_connected = False
        self.metrics.feed_disconnects += 1
        self.processor.refresh_staleness()
        await self.gateway.broadcast_heartbeat()

    async def reconnect(self) -> None:
        await self.adapter.connect()
        self.metrics.feed_connected = True
        self.metrics.feed_paused = self.adapter.is_paused
        # Restart ingest task if previous ingest loop exited on disconnect
        self._tasks = [t for t in self._tasks if not t.done()]
        if not any(t.get_name() == "feed-ingest" for t in self._tasks):
            self._tasks.append(asyncio.create_task(self._ingest_loop(), name="feed-ingest"))
        await self.gateway.broadcast_heartbeat()

    def pause(self) -> None:
        self.adapter.pause()
        self.metrics.feed_paused = True

    def resume(self) -> None:
        self.adapter.resume()
        self.metrics.feed_paused = False

    async def inject_replay_burst(self, count: int = 50) -> int:
        """Generate or replay a burst of events into the bounded queue for live testing."""
        enqueued = 0
        for _ in range(count):
            raw = self.adapter.generate_next_raw_event()
            if self._queue.full():
                break
            await self._queue.put(raw)
            enqueued += 1
        self.metrics.queue_depth = self._queue.qsize()
        return enqueued

    async def _ingest_loop(self) -> None:
        try:
            async for raw in self.adapter.stream_raw_events():
                if not self._running:
                    break
                if self._queue.full():
                    # Bounded queue backpressure: coalesce heartbeat/drop oldest only if full
                    try:
                        _ = self._queue.get_nowait()
                        self._queue.task_done()
                    except asyncio.QueueEmpty:
                        pass
                await self._queue.put(raw)
                self.metrics.queue_depth = self._queue.qsize()
        except asyncio.CancelledError:
            return

    async def _consume_loop(self) -> None:
        try:
            while self._running:
                raw = await self._queue.get()
                try:
                    self.metrics.queue_depth = self._queue.qsize()
                    rx_time = datetime.now(IST)
                    emitted = self.processor.process_raw_event(
                        raw,
                        provider=self.adapter.provider_name,
                        received_time=rx_time,
                    )
                    for event_type, record in emitted:
                        await self.gateway.publish_scan_event(
                            record.scan_id,
                            event_type,
                            {"match": record.model_dump(mode="json")},
                        )
                finally:
                    self._queue.task_done()
        except asyncio.CancelledError:
            return

    async def _heartbeat_loop(self) -> None:
        try:
            while self._running:
                await asyncio.sleep(2.0)
                self.processor.refresh_staleness()
                await self.gateway.broadcast_heartbeat()
        except asyncio.CancelledError:
            return
