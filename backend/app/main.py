from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import build_router
from app.auth.security import hash_password
from app.market_data.adapters.simulated_nse import SimulatedNSEAdapter
from app.market_data.instruments import InstrumentRegistry
from app.market_engine.event_processor import EventProcessor
from app.observability.metrics import MetricsRegistry
from app.realtime.websocket import WebSocketGateway
from app.scans.schema import (
    BinaryExpr,
    ConstantOperand,
    GroupExpr,
    IndicatorOperand,
    ScanCreateRequest,
)
from app.storage.database import StorageRepository
from app.workers.feed_worker import FeedWorker


@dataclass
class AppState:
    registry: InstrumentRegistry
    storage: StorageRepository
    metrics: MetricsRegistry
    adapter: SimulatedNSEAdapter
    processor: EventProcessor
    gateway: WebSocketGateway
    worker: FeedWorker


def _seed_defaults(storage: StorageRepository) -> None:
    demo = storage.get_user_by_email("demo@stockscan.in")
    if demo is None:
        storage.create_user(
            user_id="usr_demo",
            email="demo@stockscan.in",
            password_hash=hash_password("demo1234"),
            full_name="Arjun Mehta (Demo)",
        )
        # Seed 3 illustrative scans matching the Study Guide examples
        storage.create_scan(
            "usr_demo",
            ScanCreateRequest(
                name="Momentum RSI > 55 & EMA(9) > EMA(21)",
                description="Intraday momentum scan combining Wilder RSI(14) strength with fast/slow EMA alignment.",
                universe="NSE_CASH_LIQUID",
                timeframe="1m",
                evaluation="intrabar",
                expression=GroupExpr(
                    op="AND",
                    children=[
                        BinaryExpr(
                            op="GT",
                            left=IndicatorOperand(indicator="RSI", period=14),
                            right=ConstantOperand(constant=55.0),
                        ),
                        BinaryExpr(
                            op="GT",
                            left=IndicatorOperand(indicator="EMA", period=9),
                            right=IndicatorOperand(indicator="EMA", period=21),
                        ),
                    ],
                ),
                enabled=True,
            ),
            scan_id="scan_momentum_rsi",
        )
        storage.create_scan(
            "usr_demo",
            ScanCreateRequest(
                name="HMA(30) / HMA(45) Bullish Crossover",
                description="Study Guide Section 5.1 example: RSI > 50 and HMA(30) crossing above HMA(45).",
                universe="NSE_CASH_LIQUID",
                timeframe="1m",
                evaluation="intrabar",
                expression=GroupExpr(
                    op="AND",
                    children=[
                        BinaryExpr(
                            op="GT",
                            left=IndicatorOperand(indicator="RSI", period=14),
                            right=ConstantOperand(constant=50.0),
                        ),
                        BinaryExpr(
                            op="CROSS_ABOVE",
                            left=IndicatorOperand(indicator="HMA", period=30),
                            right=IndicatorOperand(indicator="HMA", period=45),
                        ),
                    ],
                ),
                enabled=True,
            ),
            scan_id="scan_hma_cross",
        )
        storage.create_scan(
            "usr_demo",
            ScanCreateRequest(
                name="MACD > Signal (5m Candle Close)",
                description="Confirmed candle-close MACD bullish momentum across NIFTY 50 equities (all sectors).",
                universe="NIFTY_50",
                timeframe="5m",
                evaluation="candle_close",
                expression=BinaryExpr(
                    op="GT",
                    left=IndicatorOperand(indicator="MACD", fast_period=12, slow_period=26, signal_period=9),
                    right=IndicatorOperand(indicator="MACD_SIGNAL", fast_period=12, slow_period=26, signal_period=9),
                ),
                enabled=True,
            ),
            scan_id="scan_macd_5m",
        )
    if storage.get_user_by_email("demo@stockscan.in") is not None and storage.get_scan("scan_chartink_ema20") is None:
        storage.create_scan(
            "usr_demo",
            ScanCreateRequest(
                name="Chartink EMA/SMA 20 Multi-TF Cross",
                description=(
                    "Daily Close x> EMA(20), Close x> SMA(20), EMA(20) x> SMA(20), "
                    "Weekly RSI(14) > 60 & Daily RSI(14) > 60 across NIFTY 50 (>₹2000 Cr; switchable to NSE_ALL_EQ)."
                ),
                universe="NIFTY_50",
                timeframe="1d",
                evaluation="candle_close",
                expression=GroupExpr(
                    op="AND",
                    children=[
                        BinaryExpr(
                            op="CROSS_ABOVE",
                            left=IndicatorOperand(indicator="CLOSE"),
                            right=IndicatorOperand(indicator="EMA", period=20),
                        ),
                        BinaryExpr(
                            op="CROSS_ABOVE",
                            left=IndicatorOperand(indicator="CLOSE"),
                            right=IndicatorOperand(indicator="SMA", period=20),
                        ),
                        BinaryExpr(
                            op="CROSS_ABOVE",
                            left=IndicatorOperand(indicator="EMA", period=20),
                            right=IndicatorOperand(indicator="SMA", period=20),
                        ),
                        BinaryExpr(
                            op="GT",
                            left=IndicatorOperand(indicator="RSI", period=14, timeframe="1w"),
                            right=ConstantOperand(constant=60.0),
                        ),
                        BinaryExpr(
                            op="GT",
                            left=IndicatorOperand(indicator="RSI", period=14),
                            right=ConstantOperand(constant=60.0),
                        ),
                    ],
                ),
                enabled=True,
            ),
            scan_id="scan_chartink_ema20",
        )


def create_app(
    *,
    db_path: str | Path | None = None,
    start_worker: bool = True,
    tick_interval_sec: float = 0.25,
) -> FastAPI:
    resolved_db = db_path or os.environ.get(
        "STOCKSCAN_DB_PATH",
        str(Path(__file__).resolve().parents[2] / "data" / "stockscan.db"),
    )

    registry = InstrumentRegistry()
    storage = StorageRepository(resolved_db)
    _seed_defaults(storage)

    metrics = MetricsRegistry()
    adapter = SimulatedNSEAdapter(registry, tick_interval_sec=tick_interval_sec)
    processor = EventProcessor(
        registry=registry,
        storage=storage,
        metrics=metrics,
        adapter=adapter,
    )
    processor.warmup_from_adapter()
    processor.sync_scans_from_storage()

    gateway = WebSocketGateway(metrics)
    worker = FeedWorker(
        adapter=adapter,
        processor=processor,
        gateway=gateway,
        metrics=metrics,
    )
    app_state = AppState(
        registry=registry,
        storage=storage,
        metrics=metrics,
        adapter=adapter,
        processor=processor,
        gateway=gateway,
        worker=worker,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            await worker.start()
        try:
            yield
        finally:
            if start_worker:
                await worker.stop()
            storage.close()

    app = FastAPI(
        title="StockScan API",
        description="Low-latency, multi-scan Indian equity screener MVP",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.stockscan = app_state
    app.include_router(build_router(app_state))

    dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    index_html = dist_dir / "index.html"
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    if index_html.is_file():
        @app.get("/", include_in_schema=False)
        def serve_spa_root() -> FileResponse:
            return FileResponse(index_html)

    return app


if os.environ.get("STOCKSCAN_SKIP_DEFAULT_APP") != "1":
    app = create_app()
