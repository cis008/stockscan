from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.main import create_app
from app.market_data.models import IST


def test_user_isolation_and_rest_lifecycle():
    app = create_app(db_path=":memory:", start_worker=False)
    with TestClient(app) as client:
        # User A (demo)
        r_a = client.post("/api/auth/demo")
        assert r_a.status_code == 200
        tok_a = r_a.json()["access_token"]
        headers_a = {"Authorization": f"Bearer {tok_a}"}

        # User B (registered)
        r_b = client.post(
            "/api/auth/register",
            json={"email": "priya@stockscan.in", "password": "secretpassword", "full_name": "Priya"},
        )
        assert r_b.status_code == 201
        tok_b = r_b.json()["access_token"]
        headers_b = {"Authorization": f"Bearer {tok_b}"}

        # User A creates a private scan
        r_create = client.post(
            "/api/scans",
            headers=headers_a,
            json={
                "name": "Private RSI Scan",
                "universe": "NSE_CASH_LIQUID",
                "timeframe": "1m",
                "evaluation": "intrabar",
                "expression": {
                    "op": "GT",
                    "left": {"indicator": "RSI", "period": 14},
                    "right": {"constant": 45},
                },
                "enabled": True,
            },
        )
        assert r_create.status_code == 201
        scan_a = r_create.json()
        scan_id = scan_a["scan_id"]

        # User B cannot read, pause, or list User A's private scan
        assert client.get(f"/api/scans/{scan_id}", headers=headers_b).status_code == 403
        assert client.post(f"/api/scans/{scan_id}/pause", headers=headers_b).status_code == 403
        assert all(s["scan_id"] != scan_id for s in client.get("/api/scans", headers=headers_b).json())

        # User B cannot subscribe to User A's scan over WebSocket
        with client.websocket_connect(f"/ws?token={tok_b}") as ws_b:
            ws_b.send_json({"type": "subscribe", "scan_ids": [scan_id]})
            msg = ws_b.receive_json()
            assert msg["type"] == "error"
            assert msg["code"] == "FORBIDDEN_SCAN"
            assert scan_id in msg["scan_ids"]

        # User A can duplicate, pause, update (bumps version), and delete
        r_dup = client.post(f"/api/scans/{scan_id}/duplicate", headers=headers_a)
        assert r_dup.status_code == 201
        dup_id = r_dup.json()["scan_id"]
        assert r_dup.json()["status"] == "DISABLED"

        r_upd = client.put(f"/api/scans/{scan_id}", headers=headers_a, json={"name": "Private RSI v2"})
        assert r_upd.status_code == 200
        assert r_upd.json()["version"] == 2

        assert client.delete(f"/api/scans/{dup_id}", headers=headers_a).status_code == 200
        assert client.get(f"/api/scans/{dup_id}", headers=headers_a).status_code == 404


def test_websocket_snapshot_live_delivery_and_reconnect_no_duplicates():
    app = create_app(db_path=":memory:", start_worker=False)
    state = app.state.stockscan
    with TestClient(app) as client:
        tok = client.post("/api/auth/demo").json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        # Create a scan that triggers when CLOSE > 0 on RELIANCE (NSE_CASH_LIQUID)
        scan = client.post(
            "/api/scans",
            headers=headers,
            json={
                "name": "Close Above 10",
                "universe": "NSE_CASH_LIQUID",
                "timeframe": "1m",
                "evaluation": "intrabar",
                "expression": {
                    "op": "GT",
                    "left": {"indicator": "CLOSE"},
                    "right": {"constant": 10},
                },
                "enabled": True,
            },
        ).json()
        scan_id = scan["scan_id"]

        # Connect WebSocket -> receive snapshot with initial active matches (no duplicates)
        with client.websocket_connect(f"/ws?token={tok}") as ws:
            ws.send_json({"type": "subscribe", "scan_ids": [scan_id]})
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert snap["scan_id"] == scan_id
            assert len(snap["matches"]) == 12
            inst_ids = [m["instrument_id"] for m in snap["matches"]]
            assert len(inst_ids) == len(set(inst_ids))

        # Reconnect -> receives fresh consistent snapshot with same 12 unique instruments
        with client.websocket_connect(f"/ws?token={tok}") as ws2:
            ws2.send_json({"type": "subscribe", "scan_ids": [scan_id]})
            snap2 = ws2.receive_json()
            assert snap2["type"] == "snapshot"
            assert len(snap2["matches"]) == 12

        # Create a new scan with a high threshold, then drive a recorded tick above threshold
        scan2 = client.post(
            "/api/scans",
            headers=headers,
            json={
                "name": "RELIANCE Spike",
                "universe": "NSE_CASH_LIQUID",
                "timeframe": "1m",
                "evaluation": "intrabar",
                "expression": {
                    "op": "GT",
                    "left": {"indicator": "CLOSE"},
                    "right": {"constant": 9999},
                },
                "enabled": True,
            },
        ).json()
        scan2_id = scan2["scan_id"]

        t_future = datetime.now(IST) + timedelta(minutes=2)
        emitted = state.processor.process_raw_event(
            {
                "event_type": "trade",
                "symbol": "RELIANCE",
                "exchange_time": t_future.isoformat(),
                "sequence": 99999,
                "last_price": "10050.00",
                "last_quantity": 25,
                "cumulative_volume": 2_000_000,
            }
        )
        assert any(et == "match_entered" and rec.scan_id == scan2_id and rec.symbol == "RELIANCE" for et, rec in emitted)
        # Ensure unrelated instruments did not match scan2
        assert not any(rec.scan_id == scan2_id and rec.symbol != "RELIANCE" for _, rec in emitted)


def test_feed_worker_live_pipeline_and_disconnect_recovery():
    import time

    app = create_app(db_path=":memory:", start_worker=True, tick_interval_sec=0.02)
    with TestClient(app) as client:
        tok = client.post("/api/auth/demo").json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        # Wait briefly for simulated feed worker to process live ticks
        time.sleep(0.35)
        m1 = client.get("/api/metrics").json()
        assert m1["feed_connected"] is True
        assert m1["total_events_processed"] > 0

        # Simulate feed disconnect -> metrics show disconnected & stale instruments
        r_disc = client.post("/api/feed/disconnect", headers=headers)
        assert r_disc.status_code == 200
        d = r_disc.json()
        assert d["feed_connected"] is False
        assert d["feed_disconnects"] >= 1
        assert d["stale_instrument_count"] >= 12
        assert d["stale_instrument_count"] == len(app.state.stockscan.processor._quotes)

        # Reconnect -> feed resumes processing new ticks
        r_rec = client.post("/api/feed/reconnect", headers=headers)
        assert r_rec.status_code == 200
        assert r_rec.json()["feed_connected"] is True
        before_count = r_rec.json()["total_events_processed"]
        time.sleep(0.25)
        m2 = client.get("/api/metrics").json()
        assert m2["total_events_processed"] > before_count
