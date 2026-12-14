from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import WebSocket

from app.market_data.models import IST
from app.observability.metrics import MetricsRegistry
from app.realtime.subscriptions import SubscriptionManager


class WebSocketGateway:
    """
    Manages authenticated WebSocket connections, snapshots, live match deltas,
    and periodic heartbeats with stream lag diagnostics (Study Guide Section 9.2-9.3).
    """

    def __init__(self, metrics: MetricsRegistry) -> None:
        self._metrics = metrics
        self._subs = SubscriptionManager()
        self._sockets: dict[str, WebSocket] = {}
        self._lock = asyncio.Lock()
        self._global_seq: int = 0
        self._history_buffer: list[tuple[int, str, dict[str, Any]]] = []

    def next_seq(self) -> int:
        self._global_seq += 1
        return self._global_seq

    async def connect(self, websocket: WebSocket, user_id: str) -> str:
        await websocket.accept()
        client_id = uuid.uuid4().hex[:12]
        async with self._lock:
            self._sockets[client_id] = websocket
            self._subs.add_client(client_id, user_id)
            self._metrics.websocket_clients = len(self._sockets)
        return client_id

    async def disconnect(self, client_id: str) -> None:
        async with self._lock:
            self._sockets.pop(client_id, None)
            self._subs.remove_client(client_id)
            self._metrics.websocket_clients = len(self._sockets)

    async def send_to_client(self, client_id: str, payload: dict[str, Any]) -> bool:
        ws = self._sockets.get(client_id)
        if ws is None:
            return False
        try:
            await ws.send_text(json.dumps(payload, default=str))
            return True
        except Exception:
            self._metrics.websocket_drops += 1
            await self.disconnect(client_id)
            return False

    async def update_subscriptions(
        self,
        client_id: str,
        authorized_scan_ids: list[str],
        snapshots_by_scan: dict[str, dict[str, Any]],
        since_seq: int | None = None,
    ) -> None:
        self._subs.set_subscriptions(client_id, authorized_scan_ids)
        if since_seq is not None and since_seq > 0:
            # Replay missed sequence messages if still buffered, else fall back to fresh snapshot
            min_buffered = self._history_buffer[0][0] if self._history_buffer else self._global_seq + 1
            if since_seq >= min_buffered - 1:
                auth_set = set(authorized_scan_ids)
                for seq, sid, msg in list(self._history_buffer):
                    if seq > since_seq and sid in auth_set:
                        await self.send_to_client(client_id, msg)
                return

        for scan_id in authorized_scan_ids:
            snap = snapshots_by_scan.get(scan_id)
            if snap is not None:
                await self.send_to_client(client_id, snap)

    async def publish_scan_event(self, scan_id: str, event_type: str, data: dict[str, Any]) -> None:
        seq = self.next_seq()
        payload = {"type": event_type, "seq": seq, "scan_id": scan_id, **data}
        self._history_buffer.append((seq, scan_id, payload))
        if len(self._history_buffer) > 2000:
            self._history_buffer = self._history_buffer[-1000:]

        targets = self._subs.subscribers_for_scan(scan_id)
        for cid in targets:
            await self.send_to_client(cid, payload)

    async def broadcast_heartbeat(self) -> None:
        payload = {
            "type": "heartbeat",
            "server_time": datetime.now(IST).isoformat(),
            "stream_lag_ms": round(self._metrics.consumer_lag_ms, 2),
            "feed_connected": self._metrics.feed_connected,
            "feed_paused": self._metrics.feed_paused,
            "stale_instrument_count": self._metrics.stale_instrument_count,
            "feed_receive_rate": self._metrics.feed_receive_rate(),
        }
        for cid in self._subs.all_client_ids():
            await self.send_to_client(cid, payload)
