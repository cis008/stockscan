from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ClientSession:
    client_id: str
    user_id: str
    subscribed_scans: set[str] = field(default_factory=set)
    last_seq_sent: int = 0


class SubscriptionManager:
    """Tracks WebSocket client subscriptions per scan_id with strict user isolation."""

    def __init__(self) -> None:
        self._clients: dict[str, ClientSession] = {}
        self._by_scan: dict[str, set[str]] = {}

    def add_client(self, client_id: str, user_id: str) -> ClientSession:
        session = ClientSession(client_id=client_id, user_id=user_id)
        self._clients[client_id] = session
        return session

    def remove_client(self, client_id: str) -> None:
        session = self._clients.pop(client_id, None)
        if session is None:
            return
        for scan_id in session.subscribed_scans:
            bucket = self._by_scan.get(scan_id)
            if bucket is not None:
                bucket.discard(client_id)
                if not bucket:
                    del self._by_scan[scan_id]

    def set_subscriptions(self, client_id: str, scan_ids: list[str]) -> None:
        session = self._clients.get(client_id)
        if session is None:
            return
        for old_sid in list(session.subscribed_scans):
            bucket = self._by_scan.get(old_sid)
            if bucket is not None:
                bucket.discard(client_id)
                if not bucket:
                    del self._by_scan[old_sid]
        session.subscribed_scans = set(scan_ids)
        for sid in session.subscribed_scans:
            self._by_scan.setdefault(sid, set()).add(client_id)

    def subscribers_for_scan(self, scan_id: str) -> list[str]:
        return list(self._by_scan.get(scan_id, ()))

    def all_client_ids(self) -> list[str]:
        return list(self._clients.keys())

    def get_client(self, client_id: str) -> ClientSession | None:
        return self._clients.get(client_id)
