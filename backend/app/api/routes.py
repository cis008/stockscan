from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field

from app.auth.security import (
    UserProfile,
    create_access_token,
    decode_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.backtest.engine import BacktestRequest, BacktestResult, run_backtest
from app.market_data.historical import (
    fetch_yahoo_nse_bars,
    load_simulated_backtest_bars,
    parse_csv_bars,
)
from app.market_data.instruments import Instrument
from app.market_data.models import OHLCVBar, Timeframe
from app.scans.ast_validator import ASTValidationError, validate_scan_request
from app.scans.schema import ScanCreateRequest, ScanDefinition, ScanUpdateRequest


class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=6, max_length=100)
    full_name: str = Field(min_length=1, max_length=80)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserProfile


def build_router(state: Any) -> APIRouter:
    router = APIRouter()

    # --- Health & Auth ---

    @router.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "feed_connected": state.metrics.feed_connected,
            "instruments": len(state.registry.list_all()),
        }

    @router.post("/api/auth/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
    def register(req: RegisterRequest) -> AuthResponse:
        existing = state.storage.get_user_by_email(req.email)
        if existing:
            raise HTTPException(status_code=400, detail="Email is already registered")
        uid = f"usr_{uuid.uuid4().hex[:10]}"
        created = state.storage.create_user(
            user_id=uid,
            email=req.email,
            password_hash=hash_password(req.password),
            full_name=req.full_name,
        )
        profile = UserProfile(user_id=created["id"], email=created["email"], full_name=created["full_name"])
        return AuthResponse(access_token=create_access_token(profile), user=profile)

    @router.post("/api/auth/login", response_model=AuthResponse)
    def login(req: LoginRequest) -> AuthResponse:
        user_row = state.storage.get_user_by_email(req.email)
        if not user_row or not verify_password(req.password, user_row["password_hash"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
        profile = UserProfile(
            user_id=user_row["id"],
            email=user_row["email"],
            full_name=user_row["full_name"],
        )
        return AuthResponse(access_token=create_access_token(profile), user=profile)

    @router.post("/api/auth/demo", response_model=AuthResponse)
    def demo_login() -> AuthResponse:
        """One-click demo session for local exploration."""
        user_row = state.storage.get_user_by_email("demo@stockscan.in")
        if not user_row:
            raise HTTPException(status_code=500, detail="Demo user not seeded")
        profile = UserProfile(
            user_id=user_row["id"],
            email=user_row["email"],
            full_name=user_row["full_name"],
        )
        return AuthResponse(access_token=create_access_token(profile), user=profile)

    @router.get("/api/auth/me", response_model=UserProfile)
    def me(user: UserProfile = Depends(get_current_user)) -> UserProfile:
        return user

    # --- Control Plane: Scans (Study Guide Section 9.1) ---

    def _get_owned_scan(scan_id: str, user: UserProfile) -> ScanDefinition:
        scan = state.storage.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="Scan not found")
        if scan.user_id != user.user_id:
            raise HTTPException(status_code=403, detail="Not authorized to access this scan")
        return scan

    @router.post("/api/scans", response_model=ScanDefinition, status_code=status.HTTP_201_CREATED)
    async def create_scan(req: ScanCreateRequest, user: UserProfile = Depends(get_current_user)) -> ScanDefinition:
        try:
            validate_scan_request(req, state.registry)
        except ASTValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        scan = state.storage.create_scan(user.user_id, req)
        state.processor.upsert_scan(scan)
        await state.gateway.publish_scan_event(scan.scan_id, "status", {"state": scan.status})
        return scan

    @router.get("/api/scans", response_model=list[ScanDefinition])
    def list_scans(user: UserProfile = Depends(get_current_user)) -> list[ScanDefinition]:
        return state.storage.list_scans(user_id=user.user_id)

    @router.get("/api/scans/{scan_id}", response_model=ScanDefinition)
    def read_scan(scan_id: str, user: UserProfile = Depends(get_current_user)) -> ScanDefinition:
        return _get_owned_scan(scan_id, user)

    @router.put("/api/scans/{scan_id}", response_model=ScanDefinition)
    async def update_scan(
        scan_id: str,
        req: ScanUpdateRequest,
        user: UserProfile = Depends(get_current_user),
    ) -> ScanDefinition:
        existing = _get_owned_scan(scan_id, user)
        merged = ScanCreateRequest(
            name=req.name if req.name is not None else existing.name,
            description=req.description if req.description is not None else existing.description,
            universe=req.universe if req.universe is not None else existing.universe,
            timeframe=req.timeframe if req.timeframe is not None else existing.timeframe,
            evaluation=req.evaluation if req.evaluation is not None else existing.evaluation,
            expression=req.expression if req.expression is not None else existing.expression,
            enabled=existing.status == "ACTIVE",
        )
        try:
            validate_scan_request(merged, state.registry)
        except ASTValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        updated = state.storage.update_scan(scan_id, user.user_id, req)
        assert updated is not None
        state.processor.clear_scan(scan_id) if hasattr(state.processor, "clear_scan") else None
        state.processor.match_manager.clear_scan(scan_id)
        state.processor.evaluator.clear_scan(scan_id)
        state.processor.upsert_scan(updated)
        snap = state.processor.get_scan_snapshot(scan_id)
        if snap:
            await state.gateway.publish_scan_event(scan_id, "snapshot", {"status": snap["status"], "version": snap["version"], "matches": snap["matches"]})
        return updated

    @router.post("/api/scans/{scan_id}/enable", response_model=ScanDefinition)
    async def enable_scan(scan_id: str, user: UserProfile = Depends(get_current_user)) -> ScanDefinition:
        _get_owned_scan(scan_id, user)
        updated = state.storage.set_scan_status(scan_id, "ACTIVE", actor=user.user_id)
        assert updated is not None
        state.processor.upsert_scan(updated)
        await state.gateway.publish_scan_event(scan_id, "status", {"state": updated.status})
        return updated

    @router.post("/api/scans/{scan_id}/pause", response_model=ScanDefinition)
    async def pause_scan(scan_id: str, user: UserProfile = Depends(get_current_user)) -> ScanDefinition:
        _get_owned_scan(scan_id, user)
        updated = state.storage.set_scan_status(scan_id, "PAUSED", actor=user.user_id)
        assert updated is not None
        state.processor.upsert_scan(updated)
        await state.gateway.publish_scan_event(scan_id, "status", {"state": updated.status})
        return updated

    @router.post("/api/scans/{scan_id}/duplicate", response_model=ScanDefinition, status_code=status.HTTP_201_CREATED)
    def duplicate_scan(scan_id: str, user: UserProfile = Depends(get_current_user)) -> ScanDefinition:
        _get_owned_scan(scan_id, user)
        dup = state.storage.duplicate_scan(scan_id, user.user_id)
        assert dup is not None
        state.processor.upsert_scan(dup)
        return dup

    @router.delete("/api/scans/{scan_id}")
    async def delete_scan(scan_id: str, user: UserProfile = Depends(get_current_user)) -> dict[str, str]:
        _get_owned_scan(scan_id, user)
        state.storage.set_scan_status(scan_id, "DELETED", actor=user.user_id)
        state.processor.remove_scan(scan_id)
        await state.gateway.publish_scan_event(scan_id, "status", {"state": "DELETED"})
        return {"status": "deleted", "scan_id": scan_id}

    @router.get("/api/scans/{scan_id}/matches")
    def scan_matches(
        scan_id: str,
        limit: int = Query(default=100, ge=1, le=500),
        user: UserProfile = Depends(get_current_user),
    ) -> dict[str, Any]:
        _get_owned_scan(scan_id, user)
        active = state.processor.match_manager.get_active_matches(scan_id)
        history = state.storage.list_matches(scan_id, limit=limit)
        return {
            "scan_id": scan_id,
            "active_matches": [m.model_dump(mode="json") for m in active],
            "history": [m.model_dump(mode="json") for m in history],
        }

    @router.get("/api/scans/{scan_id}/audit")
    def scan_audit(scan_id: str, user: UserProfile = Depends(get_current_user)) -> list[dict[str, Any]]:
        _get_owned_scan(scan_id, user)
        return state.storage.list_audit_events(resource=scan_id, limit=100)

    @router.post("/api/scans/{scan_id}/backtest", response_model=BacktestResult)
    async def backtest_scan(
        scan_id: str,
        req: BacktestRequest,
        user: UserProfile = Depends(get_current_user),
    ) -> BacktestResult:
        scan = _get_owned_scan(scan_id, user)
        tf = req.timeframe or scan.timeframe

        if req.instrument_id:
            inst = state.registry.get(req.instrument_id)
            if inst is None:
                raise HTTPException(status_code=404, detail=f"Instrument not found: {req.instrument_id}")
            target_instruments: list[Instrument] = [inst]
        else:
            pool = state.registry.get_universe(scan.universe)
            cap = 25 if req.data_source == "yahoo_nse" else 200
            target_instruments = pool[:cap]

        if not target_instruments:
            raise HTTPException(status_code=400, detail="No instruments in target universe")

        bars_by_inst: dict[str, tuple[Instrument, list[OHLCVBar]]] = {}
        try:
            if req.data_source == "csv":
                if not req.csv_content or not req.csv_content.strip():
                    raise HTTPException(status_code=400, detail="csv_content is required when data_source='csv'")
                inst0 = target_instruments[0]
                bars_by_inst[inst0.instrument_id] = (inst0, parse_csv_bars(inst0.instrument_id, tf, req.csv_content))
            elif req.data_source == "simulated":
                for inst in target_instruments:
                    bars = load_simulated_backtest_bars(state.adapter, inst.instrument_id, tf, req.range_str)
                    bars_by_inst[inst.instrument_id] = (inst, bars)
            else:
                async def _load_one(inst: Instrument) -> tuple[Instrument, list[OHLCVBar]]:
                    bars = await fetch_yahoo_nse_bars(inst, tf, req.range_str)
                    return inst, bars

                results = await asyncio.gather(*(_load_one(i) for i in target_instruments), return_exceptions=True)
                for item in results:
                    if isinstance(item, Exception):
                        continue
                    inst, bars = item
                    if bars:
                        bars_by_inst[inst.instrument_id] = (inst, bars)
                if not bars_by_inst:
                    raise HTTPException(
                        status_code=502,
                        detail="Unable to fetch Yahoo Finance NSE bars (symbol may be delisted/offline). Try 'simulated' or CSV.",
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            return run_backtest(
                scan_id=scan.scan_id,
                scan_name=scan.name,
                scan_version=scan.version,
                expression=scan.expression,
                timeframe=tf,
                bars_by_instrument=bars_by_inst,
                config=req,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Market Instruments, Bars & Quotes ---

    @router.get("/api/instruments")
    def search_instruments(
        q: str = "",
        universe: str | None = None,
        limit: int = Query(default=100, ge=1, le=3000),
    ) -> dict[str, Any]:
        items = state.registry.search(query=q, universe=universe, limit=limit)
        return {
            "universes": state.registry.list_universes(),
            "universe_counts": state.registry.universe_counts(),
            "total_instruments": len(state.registry.list_all()),
            "instruments": [i.model_dump(mode="json") for i in items],
        }

    @router.get("/api/instruments/{instrument_id}/bars")
    async def get_instrument_bars(
        instrument_id: str,
        timeframe: Timeframe = "1m",
        limit: int = Query(default=120, ge=1, le=5000),
        source: str = Query(default="sim"),
        range_str: str = Query(default="10y"),
    ) -> dict[str, Any]:
        inst = state.registry.get(instrument_id)
        if inst is None:
            raise HTTPException(status_code=404, detail="Instrument not found")

        bars: list[OHLCVBar] = []
        if source == "yahoo_nse":
            try:
                bars = await fetch_yahoo_nse_bars(inst, timeframe, range_str)
            except Exception:
                bars = []

        if not bars:
            state.processor.ensure_warmed_up(instrument_id, timeframe)
            bars = state.processor.candle_builder.get_bars(
                instrument_id, timeframe, include_provisional=True, limit=limit
            )
        else:
            bars = bars[-limit:]

        snaps = state.processor.indicator_engine.get_snapshots(instrument_id, timeframe)
        return {
            "instrument": inst.model_dump(mode="json"),
            "timeframe": timeframe,
            "bars": [
                {
                    "time": int(b.start_time.timestamp()),
                    "start_time": b.start_time.isoformat(),
                    "open": float(b.open),
                    "high": float(b.high),
                    "low": float(b.low),
                    "close": float(b.close),
                    "volume": b.volume,
                    "finality": b.finality,
                }
                for b in bars
            ],
            "indicators": {
                k: {
                    "status": s.status,
                    "value": round(s.value, 4) if s.value is not None else None,
                    "previous_value": round(s.previous_value, 4) if s.previous_value is not None else None,
                    "finality": s.finality,
                }
                for k, s in snaps.items()
            },
        }

    @router.get("/api/quotes")
    def get_quotes() -> list[dict[str, Any]]:
        return state.processor.get_quotes()

    # --- Observability & Feed Controls ---

    @router.get("/api/metrics")
    def get_metrics() -> dict[str, Any]:
        state.processor.refresh_staleness()
        return state.metrics.snapshot()

    @router.post("/api/feed/{action}")
    async def control_feed(
        action: str,
        count: int = Query(default=40, ge=1, le=500),
        user: UserProfile = Depends(get_current_user),
    ) -> dict[str, Any]:
        if action == "pause":
            state.worker.pause()
        elif action == "resume":
            state.worker.resume()
        elif action == "disconnect":
            await state.worker.simulate_disconnect()
        elif action == "reconnect":
            await state.worker.reconnect()
        elif action == "replay":
            injected = await state.worker.inject_replay_burst(count=count)
            return {"action": action, "enqueued": injected, **state.metrics.snapshot()}
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported feed action: {action}")
        return {"action": action, **state.metrics.snapshot()}

    # --- WebSocket Data Delivery (Study Guide Section 9.2-9.3) ---

    @router.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token")
        if not token:
            await websocket.close(code=4401)
            return
        try:
            user = decode_access_token(token)
        except HTTPException:
            await websocket.close(code=4401)
            return

        client_id = await state.gateway.connect(websocket, user.user_id)
        try:
            while True:
                msg = await websocket.receive_json()
                msg_type = msg.get("type")
                if msg_type == "subscribe":
                    requested = msg.get("scan_ids", [])
                    since_seq = msg.get("since_seq")
                    authorized: list[str] = []
                    denied: list[str] = []
                    snapshots: dict[str, dict[str, Any]] = {}
                    for sid in requested:
                        scan = state.storage.get_scan(str(sid))
                        if scan is not None and scan.user_id == user.user_id:
                            authorized.append(scan.scan_id)
                            snap = state.processor.get_scan_snapshot(scan.scan_id)
                            if snap:
                                snapshots[scan.scan_id] = snap
                        else:
                            denied.append(str(sid))

                    if denied:
                        await state.gateway.send_to_client(
                            client_id,
                            {
                                "type": "error",
                                "code": "FORBIDDEN_SCAN",
                                "scan_ids": denied,
                                "detail": "Cannot subscribe to scans not owned by current user",
                            },
                        )

                    await state.gateway.update_subscriptions(
                        client_id,
                        authorized,
                        snapshots,
                        since_seq=int(since_seq) if since_seq is not None else None,
                    )
                elif msg_type == "ping":
                    await state.gateway.send_to_client(client_id, {"type": "pong"})
        except WebSocketDisconnect:
            await state.gateway.disconnect(client_id)
        except Exception:
            await state.gateway.disconnect(client_id)

    return router
