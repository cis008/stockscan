from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from app.market_data.models import IST, OHLCVBar
from app.scans.schema import ExpressionNode, MatchRecord, ScanCreateRequest, ScanDefinition, ScanStatus, ScanUpdateRequest

_EXPRESSION_ADAPTER = TypeAdapter(ExpressionNode)


class StorageRepository:
    """
    Durable control-plane and historical bar store backed by SQLite (MVP).
    Schema mirrors Study Guide Section 10.4 (scans, scan_versions, instruments,
    bars, scan_matches, notifications, audit_events) with Section 10.5 composite indexes.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scans (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    current_version INTEGER NOT NULL,
                    last_error TEXT,
                    last_evaluated_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id)
                );

                CREATE TABLE IF NOT EXISTS scan_versions (
                    id TEXT PRIMARY KEY,
                    scan_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    ast_json TEXT NOT NULL,
                    universe TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    evaluation_mode TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(scan_id, version),
                    FOREIGN KEY(scan_id) REFERENCES scans(id)
                );

                CREATE TABLE IF NOT EXISTS instruments (
                    instrument_id TEXT PRIMARY KEY,
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    token INTEGER NOT NULL,
                    token_version INTEGER NOT NULL,
                    series TEXT NOT NULL,
                    name TEXT NOT NULL,
                    sector TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bars (
                    instrument_id TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume INTEGER NOT NULL,
                    finality TEXT NOT NULL,
                    last_event_time TEXT NOT NULL,
                    PRIMARY KEY (instrument_id, timeframe, start_time)
                );

                CREATE INDEX IF NOT EXISTS idx_bars_lookup
                    ON bars (instrument_id, timeframe, start_time);

                CREATE TABLE IF NOT EXISTS scan_matches (
                    id TEXT PRIMARY KEY,
                    scan_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    user_id TEXT NOT NULL,
                    instrument_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    state TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    ltp REAL NOT NULL,
                    volume INTEGER NOT NULL,
                    indicator_values_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    evaluation_mode TEXT NOT NULL,
                    finality TEXT NOT NULL,
                    vendor_timestamp TEXT NOT NULL,
                    observed_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_scan_matches_scan_time
                    ON scan_matches (scan_id, observed_at DESC);

                CREATE TABLE IF NOT EXISTS audit_events (
                    id TEXT PRIMARY KEY,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    # --- Users ---

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def create_user(self, *, user_id: str, email: str, password_hash: str, full_name: str) -> dict[str, Any]:
        now = datetime.now(IST).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO users (id, email, password_hash, full_name, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, email.lower(), password_hash, full_name, now),
            )
            self._conn.commit()
        return {"id": user_id, "email": email.lower(), "full_name": full_name, "created_at": now}

    # --- Scans & Versioning ---

    def _row_to_scan(self, row: sqlite3.Row) -> ScanDefinition:
        expr = _EXPRESSION_ADAPTER.validate_json(row["ast_json"])
        return ScanDefinition(
            scan_id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            description=row["description"],
            version=row["current_version"],
            status=row["status"],
            universe=row["universe"],
            timeframe=row["timeframe"],
            evaluation=row["evaluation_mode"],
            expression=expr,
            last_error=row["last_error"],
            last_evaluated_at=datetime.fromisoformat(row["last_evaluated_at"])
            if row["last_evaluated_at"]
            else None,
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def create_scan(self, user_id: str, req: ScanCreateRequest, *, scan_id: str | None = None) -> ScanDefinition:
        sid = scan_id or f"scan_{uuid.uuid4().hex[:10]}"
        now = datetime.now(IST).isoformat()
        status: ScanStatus = "ACTIVE" if req.enabled else "DISABLED"
        ast_json = _EXPRESSION_ADAPTER.dump_json(req.expression).decode("utf-8")

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO scans (id, user_id, name, description, status, current_version, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (sid, user_id, req.name, req.description, status, now, now),
            )
            self._conn.execute(
                """
                INSERT INTO scan_versions (id, scan_id, version, ast_json, universe, timeframe, evaluation_mode, created_at)
                VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, sid, ast_json, req.universe, req.timeframe, req.evaluation, now),
            )
            self._conn.commit()
        self.record_audit(user_id, "SCAN_CREATED", sid, {"name": req.name, "version": 1})
        created = self.get_scan(sid)
        assert created is not None
        return created

    def get_scan(self, scan_id: str) -> ScanDefinition | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.*, sv.ast_json, sv.universe, sv.timeframe, sv.evaluation_mode
                FROM scans s
                JOIN scan_versions sv ON sv.scan_id = s.id AND sv.version = s.current_version
                WHERE s.id = ? AND s.status != 'DELETED'
                """,
                (scan_id,),
            ).fetchone()
            return self._row_to_scan(row) if row else None

    def list_scans(self, user_id: str | None = None) -> list[ScanDefinition]:
        with self._lock:
            if user_id is None:
                rows = self._conn.execute(
                    """
                    SELECT s.*, sv.ast_json, sv.universe, sv.timeframe, sv.evaluation_mode
                    FROM scans s
                    JOIN scan_versions sv ON sv.scan_id = s.id AND sv.version = s.current_version
                    WHERE s.status != 'DELETED'
                    ORDER BY s.created_at ASC
                    """
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT s.*, sv.ast_json, sv.universe, sv.timeframe, sv.evaluation_mode
                    FROM scans s
                    JOIN scan_versions sv ON sv.scan_id = s.id AND sv.version = s.current_version
                    WHERE s.user_id = ? AND s.status != 'DELETED'
                    ORDER BY s.created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            return [self._row_to_scan(r) for r in rows]

    def update_scan(self, scan_id: str, user_id: str, req: ScanUpdateRequest) -> ScanDefinition | None:
        existing = self.get_scan(scan_id)
        if existing is None or existing.user_id != user_id:
            return None

        new_version = existing.version + 1
        now = datetime.now(IST).isoformat()
        new_name = req.name if req.name is not None else existing.name
        new_desc = req.description if req.description is not None else existing.description
        new_universe = req.universe if req.universe is not None else existing.universe
        new_tf = req.timeframe if req.timeframe is not None else existing.timeframe
        new_eval = req.evaluation if req.evaluation is not None else existing.evaluation
        new_expr = req.expression if req.expression is not None else existing.expression
        ast_json = _EXPRESSION_ADAPTER.dump_json(new_expr).decode("utf-8")

        with self._lock:
            self._conn.execute(
                """
                UPDATE scans
                SET name = ?, description = ?, current_version = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_desc, new_version, now, scan_id),
            )
            self._conn.execute(
                """
                INSERT INTO scan_versions (id, scan_id, version, ast_json, universe, timeframe, evaluation_mode, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, scan_id, new_version, ast_json, new_universe, new_tf, new_eval, now),
            )
            self._conn.commit()
        self.record_audit(user_id, "SCAN_UPDATED", scan_id, {"version": new_version})
        return self.get_scan(scan_id)

    def set_scan_status(self, scan_id: str, status: ScanStatus, *, actor: str = "system", error: str | None = None) -> ScanDefinition | None:
        now = datetime.now(IST).isoformat()
        with self._lock:
            self._conn.execute(
                "UPDATE scans SET status = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (status, error, now, scan_id),
            )
            self._conn.commit()
        self.record_audit(actor, f"SCAN_STATUS_{status}", scan_id, {"error": error} if error else {})
        return self.get_scan(scan_id) if status != "DELETED" else None

    def duplicate_scan(self, scan_id: str, user_id: str) -> ScanDefinition | None:
        existing = self.get_scan(scan_id)
        if existing is None or existing.user_id != user_id:
            return None
        req = ScanCreateRequest(
            name=f"{existing.name} (Copy)",
            description=existing.description,
            universe=existing.universe,
            timeframe=existing.timeframe,
            evaluation=existing.evaluation,
            expression=existing.expression,
            enabled=False,
        )
        return self.create_scan(user_id, req)

    # --- Matches & Audit ---

    def record_matches_batch(self, records: list[MatchRecord]) -> int:
        if not records:
            return 0
        rows = [
            (
                uuid.uuid4().hex,
                r.scan_id,
                r.scan_version,
                r.user_id,
                r.instrument_id,
                r.symbol,
                r.timeframe,
                r.state,
                r.event_key,
                r.idempotency_key,
                r.ltp,
                r.volume,
                json.dumps(r.indicator_values),
                r.reason,
                r.evaluation_mode,
                r.finality,
                r.vendor_timestamp.isoformat(),
                r.observed_at.isoformat(),
            )
            for r in records
        ]
        with self._lock:
            cur = self._conn.executemany(
                """
                INSERT OR IGNORE INTO scan_matches (
                    id, scan_id, version, user_id, instrument_id, symbol, timeframe,
                    state, event_key, idempotency_key, ltp, volume,
                    indicator_values_json, reason, evaluation_mode, finality,
                    vendor_timestamp, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            self._conn.commit()
            return cur.rowcount

    def record_match(self, record: MatchRecord) -> bool:
        """Persist match record idempotently. Returns True if newly inserted, False if duplicate."""
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO scan_matches (
                        id, scan_id, version, user_id, instrument_id, symbol, timeframe,
                        state, event_key, idempotency_key, ltp, volume,
                        indicator_values_json, reason, evaluation_mode, finality,
                        vendor_timestamp, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        record.scan_id,
                        record.scan_version,
                        record.user_id,
                        record.instrument_id,
                        record.symbol,
                        record.timeframe,
                        record.state,
                        record.event_key,
                        record.idempotency_key,
                        record.ltp,
                        record.volume,
                        json.dumps(record.indicator_values),
                        record.reason,
                        record.evaluation_mode,
                        record.finality,
                        record.vendor_timestamp.isoformat(),
                        record.observed_at.isoformat(),
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def list_matches(self, scan_id: str, limit: int = 100) -> list[MatchRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM scan_matches
                WHERE scan_id = ?
                ORDER BY observed_at DESC
                LIMIT ?
                """,
                (scan_id, limit),
            ).fetchall()
        out: list[MatchRecord] = []
        for r in rows:
            out.append(
                MatchRecord(
                    scan_id=r["scan_id"],
                    scan_version=r["version"],
                    user_id=r["user_id"],
                    instrument_id=r["instrument_id"],
                    symbol=r["symbol"],
                    timeframe=r["timeframe"],
                    state=r["state"],
                    event_key=r["event_key"],
                    idempotency_key=r["idempotency_key"],
                    ltp=r["ltp"],
                    volume=r["volume"],
                    indicator_values=json.loads(r["indicator_values_json"]),
                    reason=r["reason"],
                    evaluation_mode=r["evaluation_mode"],
                    finality=r["finality"],
                    vendor_timestamp=datetime.fromisoformat(r["vendor_timestamp"]),
                    observed_at=datetime.fromisoformat(r["observed_at"]),
                )
            )
        return out

    def record_audit(self, actor: str, action: str, resource: str, metadata: dict[str, Any] | None = None) -> None:
        now = datetime.now(IST).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_events (id, actor, action, resource, timestamp, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, actor, action, resource, now, json.dumps(metadata or {})),
            )
            self._conn.commit()

    def list_audit_events(self, resource: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            if resource:
                rows = self._conn.execute(
                    "SELECT * FROM audit_events WHERE resource = ? ORDER BY timestamp DESC LIMIT ?",
                    (resource, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM audit_events ORDER BY timestamp DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "actor": r["actor"],
                "action": r["action"],
                "resource": r["resource"],
                "timestamp": r["timestamp"],
                "metadata": json.loads(r["metadata_json"]),
            }
            for r in rows
        ]

    def upsert_bar(self, bar: OHLCVBar) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO bars (
                    instrument_id, timeframe, start_time, end_time,
                    open, high, low, close, volume, finality, last_event_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(instrument_id, timeframe, start_time) DO UPDATE SET
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume,
                    finality = excluded.finality,
                    last_event_time = excluded.last_event_time
                """,
                (
                    bar.instrument_id,
                    bar.timeframe,
                    bar.start_time.isoformat(),
                    bar.end_time.isoformat(),
                    float(bar.open),
                    float(bar.high),
                    float(bar.low),
                    float(bar.close),
                    bar.volume,
                    bar.finality,
                    bar.last_event_time.isoformat(),
                ),
            )
            self._conn.commit()
