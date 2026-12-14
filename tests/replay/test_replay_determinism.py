from __future__ import annotations

from datetime import datetime, timedelta

from app.market_data.adapters.simulated_nse import SimulatedNSEAdapter
from app.market_data.instruments import InstrumentRegistry
from app.market_data.models import IST
from app.market_engine.event_processor import EventProcessor
from app.observability.metrics import MetricsRegistry
from app.scans.schema import BinaryExpr, ConstantOperand, GroupExpr, IndicatorOperand, ScanCreateRequest
from app.storage.database import StorageRepository


def _build_pipeline(recorded_anchor: datetime):
    reg = InstrumentRegistry()
    storage = StorageRepository(":memory:")
    storage.create_user(user_id="usr_1", email="u1@test.in", password_hash="x", full_name="U1")
    metrics = MetricsRegistry()
    adapter = SimulatedNSEAdapter(reg, seed=7, anchor_time=recorded_anchor)
    proc = EventProcessor(registry=reg, storage=storage, metrics=metrics, adapter=adapter)
    proc.warmup_from_adapter()

    scan = storage.create_scan(
        "usr_1",
        ScanCreateRequest(
            name="Replay Momentum",
            universe="NSE_CASH_LIQUID",
            timeframe="1m",
            evaluation="intrabar",
            expression=GroupExpr(
                op="AND",
                children=[
                    BinaryExpr(op="GT", left=IndicatorOperand(indicator="RSI", period=14), right=ConstantOperand(constant=50.0)),
                    BinaryExpr(op="GT", left=IndicatorOperand(indicator="EMA", period=9), right=IndicatorOperand(indicator="EMA", period=21)),
                ],
            ),
            enabled=True,
        ),
        scan_id="scan_replay",
    )
    proc.upsert_scan(scan)
    return reg, storage, adapter, proc


def test_recorded_event_replay_is_deterministic():
    anchor = datetime(2026, 12, 14, 10, 30, 0, tzinfo=IST)
    reg1, st1, ad1, proc1 = _build_pipeline(anchor)
    reg2, st2, ad2, proc2 = _build_pipeline(anchor)

    # Record 80 synthetic market events across 4 minutes
    recorded_events = []
    instruments = reg1.list_all()
    for idx in range(80):
        inst = instruments[idx % len(instruments)]
        ev_time = anchor + timedelta(seconds=idx * 3)
        recorded_events.append(ad1.generate_next_raw_event(inst, exchange_time=ev_time))

    out1 = []
    for raw in recorded_events:
        res = proc1.process_raw_event(raw, received_time=anchor)
        out1.extend((et, r.event_key, r.ltp, r.indicator_values) for et, r in res)

    out2 = []
    for raw in recorded_events:
        res = proc2.process_raw_event(raw, received_time=anchor)
        out2.extend((et, r.event_key, r.ltp, r.indicator_values) for et, r in res)

    assert out1 == out2
    assert len(out1) > 0
    st1.close()
    st2.close()
