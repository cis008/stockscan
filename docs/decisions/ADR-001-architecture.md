# ADR-001: Modular Monolith with SQLite/In-Memory Bus MVP

- **Date**: 2026-12-14
- **Context**: The local workstation has Python 3.12 and Node 22 without Docker/PostgreSQL/Redis installed. The Study Guide (Section 6.3) recommends starting as a modular monolith with clear module boundaries before splitting services.
- **Decision**: Implement a modular FastAPI monolith separating control plane (`api/`, `auth/`, `storage/`) from data plane (`market_data/`, `market_engine/`, `workers/`, `realtime/`). Persist control-plane state and match history in SQLite using the exact relational schema from Section 10.4, and decouple ingestion from evaluation via a bounded `asyncio.Queue`.
- **Consequences**: Runs immediately offline with zero external infra dependencies while keeping repository, adapter, and gateway interfaces ready for PostgreSQL and Redis Streams when scaling.

# ADR-002: Non-Mutating Provisional Indicator Previews & Entry Idempotency

- **Date**: 2026-12-14
- **Context**: Intrabar ticks update the currently forming candle repeatedly before candle close. Mutating recursive indicator state (`EMA`, Wilder `RSI`, `MACD`) on every tick corrupts historical series, and re-evaluating `CROSS_ABOVE` on consecutive ticks can emit duplicate alerts.
- **Decision**: Commit indicator state only on `FINALIZED` bars and evaluate `PROVISIONAL` bars via pure preview calculations (`snapshot(provisional_bar)`). Pair edge-triggered crossover memory in `ScanEvaluator` with candle-scoped `ENTRY` idempotency keys in `MatchManager`.
- **Consequences**: Prevents recursive indicator drift and eliminates duplicate intrabar crossover alerts while supporting both `intrabar` and `candle_close` evaluation modes over the same AST.
