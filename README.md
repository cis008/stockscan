# StockScan — Low-Latency Indian Equity Screener (MVP)

Implemented following the **StockScan Complete Engineering Study Guide (v1.0)**:

- **Normalized Market Data & Simulated NSE Feed** (`backend/app/market_data/`): `MarketEvent` contract with `Decimal`-safe prices, `Asia/Kolkata` (IST) event timestamps, sequence gap & duplicate detection, and a built-in simulated NSE cash equity stream + deterministic historical warm-up.
- **Event-Time Candle & Incremental Indicator Engine** (`backend/app/market_engine/`): `[start, end)` IST interval boundaries, separate `PROVISIONAL` vs `FINALIZED` candle states, cumulative-volume delta tracking across resets, and non-mutating provisional updates over `SMA`, `EMA`, `RSI`, `MACD`, `HMA`, `ATR`, and `REL_VOL`.
- **Safe AST Scan Language & Dependency Indexing** (`backend/app/scans/`): Validated JSON AST (`AND`/`OR`/`NOT`, `GT`/`GTE`/`LT`/`LTE`/`EQ`/`NE`, `CROSS_ABOVE`/`CROSS_BELOW`, `BETWEEN`, `PCT_CHANGE`, `RISING`/`FALLING`), dependency index mapping `(instrument_id, timeframe, indicator)` to affected scans, and idempotent match lifecycle (`ENTERED`, `STILL_MATCHING`, `EXITED`, `RE-ENTERED`).
- **Control Plane + WebSocket Gateway** (`backend/app/api/`, `backend/app/realtime/`, `backend/app/storage/`): FastAPI REST endpoints with JWT ownership isolation, SQLite persistence (`scans`, `scan_versions`, `bars`, `scan_matches`, `audit_events`), WebSocket snapshot + live delta streaming with reconnect cursor/resnapshot, and p50/p95/p99 latency & lag metrics.
- **React + TradingView Lightweight Charts UI** (`frontend/`): Visual AST rule builder, live matches table with freshness & vendor timestamps, candlestick + volume chart panel, live signal tape, and feed disconnect/replay controls.

## Quick Start

### 1. Start the Backend (FastAPI + Simulated NSE Feed)

```bash
cd /Users/architjagtap/stockscan
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --reload --port 8000
```

### 2. Start the Frontend (Vite + React)

```bash
cd /Users/architjagtap/stockscan/frontend
npm run dev
```

Open `http://localhost:5173` and click **Enter Demo Workspace (`demo@stockscan.in`)**.

### 3. Run the Test Suite

```bash
cd /Users/architjagtap/stockscan
.venv/bin/pytest -v tests
```

### 4. Deploy to Cloud (Single-Service Docker)

This repository includes a multi-stage `Dockerfile` (builds `frontend/dist` and serves it from FastAPI alongside `/api/*` and `/ws`) and a `render.yaml` Blueprint.

- **Render (One-Click Blueprint):**
  1. Go to [Render Dashboard](https://dashboard.render.com/) → **New +** → **Blueprint**
  2. Connect `cis008/stockscan` and click **Apply** (`render.yaml` provisions the Docker web service with `/health` check and auto-generates `STOCKSCAN_JWT_SECRET`).
- **Railway / Fly.io:**
  - Point a new service at `cis008/stockscan` (auto-detects `Dockerfile`, exposes port `8000` / `$PORT`).
