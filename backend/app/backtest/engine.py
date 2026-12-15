from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.market_data.adapters.simulated_nse import align_ist_boundary
from app.market_data.instruments import Instrument
from app.market_data.models import OHLCVBar, Timeframe
from app.market_engine.indicators.engine import IndicatorEngine, IndicatorSnapshot
from app.scans.compiler import compile_scan
from app.scans.evaluator import ScanEvaluator
from app.scans.schema import ExpressionNode

FillTiming = Literal["next_bar_open", "bar_close"]
DataSourceName = Literal["yahoo_nse", "simulated", "csv"]


class BacktestRequest(BaseModel):
    instrument_id: str | None = None
    timeframe: Timeframe | None = None
    data_source: DataSourceName = "yahoo_nse"
    range_str: str = "1y"
    fill_timing: FillTiming = "next_bar_open"
    initial_capital: float = Field(default=100_000.0, ge=1_000.0, le=100_000_000.0)
    commission_pct: float = Field(default=0.05, ge=0.0, le=2.0)
    slippage_ticks: int = Field(default=1, ge=0, le=50)
    stop_loss_pct: float | None = Field(default=3.0, gt=0.0, le=50.0)
    take_profit_pct: float | None = Field(default=6.0, gt=0.0, le=200.0)
    max_hold_bars: int | None = Field(default=20, ge=1, le=500)
    exit_on_signal_loss: bool = False
    max_positions: int = Field(default=5, ge=1, le=25)
    csv_content: str | None = None


class BacktestTrade(BaseModel):
    symbol: str
    instrument_id: str
    entry_time: datetime
    entry_bar_time: int
    entry_price: float
    exit_time: datetime
    exit_bar_time: int
    exit_price: float
    qty: int
    pnl: float
    pnl_pct: float
    commission: float
    bars_held: int
    exit_reason: str
    entry_reason: str


class EquityPoint(BaseModel):
    time: int
    timestamp: datetime
    equity: float
    benchmark_equity: float
    drawdown_pct: float


class BacktestSummary(BaseModel):
    initial_capital: float
    final_equity: float
    net_profit: float
    net_profit_pct: float
    cagr_pct: float
    benchmark_return_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: float
    profit_factor: float | None
    avg_trade_pct: float
    avg_win_pct: float
    avg_loss_pct: float
    max_drawdown: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    annualized_volatility_pct: float
    total_commission_paid: float
    exposure_pct: float


class BacktestResult(BaseModel):
    scan_id: str
    scan_name: str
    scan_version: int
    timeframe: Timeframe
    data_source: DataSourceName
    range_str: str
    fill_timing: FillTiming
    symbols_tested: list[str]
    bars_evaluated: int
    summary: BacktestSummary
    equity_curve: list[EquityPoint]
    trades: list[BacktestTrade]
    bars: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[str]


@dataclass
class _OpenPosition:
    instrument: Instrument
    qty: int
    entry_time: datetime
    entry_price: float
    entry_commission: float
    entry_reason: str
    bars_held: int = 0
    stop_price: float | None = None
    target_price: float | None = None
    entered_this_bar: bool = False


@dataclass
class _PendingOrder:
    side: Literal["BUY", "EXIT"]
    instrument: Instrument
    reason: str
    exit_reason: str = ""


@dataclass
class _HigherTfAggregator:
    """Aggregates lower-timeframe finalized bars into higher-timeframe bars without look-ahead."""

    timeframe: Timeframe
    current: OHLCVBar | None = None

    def push_bar(self, bar: OHLCVBar) -> list[OHLCVBar]:
        start_t, end_t = align_ist_boundary(bar.start_time, self.timeframe)
        out: list[OHLCVBar] = []
        if self.current is None:
            self.current = OHLCVBar(
                instrument_id=bar.instrument_id,
                timeframe=self.timeframe,
                start_time=start_t,
                end_time=end_t,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                finality="PROVISIONAL",
                last_event_time=bar.last_event_time,
            )
            out.append(self.current)
        elif start_t == self.current.start_time:
            self.current = OHLCVBar(
                instrument_id=bar.instrument_id,
                timeframe=self.timeframe,
                start_time=self.current.start_time,
                end_time=self.current.end_time,
                open=self.current.open,
                high=max(self.current.high, bar.high),
                low=min(self.current.low, bar.low),
                close=bar.close,
                volume=self.current.volume + bar.volume,
                finality="PROVISIONAL",
                last_event_time=bar.last_event_time,
            )
            out.append(self.current)
        else:
            finalized = self.current.model_copy(update={"finality": "FINALIZED"})
            out.append(finalized)
            self.current = OHLCVBar(
                instrument_id=bar.instrument_id,
                timeframe=self.timeframe,
                start_time=start_t,
                end_time=end_t,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                finality="PROVISIONAL",
                last_event_time=bar.last_event_time,
            )
            out.append(self.current)
        return out


def _periods_per_year(tf: Timeframe) -> float:
    if tf == "1mo":
        return 12.0
    if tf == "1w":
        return 52.0
    if tf == "1d":
        return 252.0
    if tf == "15m":
        return 252.0 * 25.0
    if tf == "5m":
        return 252.0 * 75.0
    return 252.0 * 375.0


def run_backtest(
    *,
    scan_id: str,
    scan_name: str,
    scan_version: int,
    expression: ExpressionNode,
    timeframe: Timeframe,
    bars_by_instrument: dict[str, tuple[Instrument, list[OHLCVBar]]],
    config: BacktestRequest,
) -> BacktestResult:
    """
    Deterministic bar-by-bar strategy simulator sharing exact AST and indicator semantics
    with the live StockScan engine (Study Guide Section 11.2 & 11.3).
    """
    compiled = compile_scan(scan_id, expression)
    ind_engines: dict[str, IndicatorEngine] = {}
    extra_engines: dict[tuple[str, Timeframe], tuple[_HigherTfAggregator, IndicatorEngine]] = {}
    evaluators: dict[str, ScanEvaluator] = {}
    timeline_map: dict[datetime, list[tuple[Instrument, OHLCVBar]]] = {}

    symbols_tested: list[str] = []
    for inst_id, (inst, bars) in bars_by_instrument.items():
        if not bars:
            continue
        symbols_tested.append(inst.symbol)
        eng = IndicatorEngine()
        for spec in compiled.required_specs:
            eng.register_spec(spec)
        ind_engines[inst_id] = eng
        for extra_tf in compiled.extra_timeframes:
            if extra_tf != timeframe:
                ex_eng = IndicatorEngine()
                for spec in compiled.required_specs:
                    ex_eng.register_spec(spec)
                extra_engines[(inst_id, extra_tf)] = (_HigherTfAggregator(extra_tf), ex_eng)
        evaluators[inst_id] = ScanEvaluator()
        for b in bars:
            timeline_map.setdefault(b.start_time, []).append((inst, b))

    timestamps = sorted(timeline_map.keys())
    if not timestamps:
        raise ValueError("No historical bars available to backtest")

    cash = config.initial_capital
    positions: dict[str, _OpenPosition] = {}
    pending_orders: dict[str, _PendingOrder] = {}
    trades: list[BacktestTrade] = []
    equity_curve: list[EquityPoint] = []
    last_close: dict[str, float] = {}
    first_ready_close: dict[str, float] = {}
    total_commission = 0.0
    bars_in_market = 0
    ready_bars_count = 0

    peak_equity = config.initial_capital
    max_dd = 0.0
    max_dd_pct = 0.0
    bar_returns: list[float] = []
    prev_equity = config.initial_capital

    is_single_symbol = len(symbols_tested) == 1
    max_slots = 1 if is_single_symbol else config.max_positions
    comm_rate = config.commission_pct / 100.0

    def _apply_slippage(price: float, side: Literal["BUY", "SELL"], tick_size: float) -> float:
        slip = config.slippage_ticks * tick_size
        return price + slip if side == "BUY" else max(0.05, price - slip)

    def _open_position(inst: Instrument, raw_price: float, fill_time: datetime, reason: str) -> None:
        nonlocal cash, total_commission
        if inst.instrument_id in positions or len(positions) >= max_slots:
            return
        fill_price = _apply_slippage(raw_price, "BUY", float(inst.tick_size))
        total_eq = cash + sum(p.qty * last_close.get(iid, p.entry_price) for iid, p in positions.items())
        target_alloc = min(cash, total_eq / max_slots)
        # Leave room for commission
        qty = int(target_alloc // (fill_price * (1.0 + comm_rate)))
        if qty <= 0:
            return
        notional = qty * fill_price
        comm = notional * comm_rate
        cash -= notional + comm
        total_commission += comm
        sl = fill_price * (1.0 - config.stop_loss_pct / 100.0) if config.stop_loss_pct else None
        tp = fill_price * (1.0 + config.take_profit_pct / 100.0) if config.take_profit_pct else None
        positions[inst.instrument_id] = _OpenPosition(
            instrument=inst,
            qty=qty,
            entry_time=fill_time,
            entry_price=fill_price,
            entry_commission=comm,
            entry_reason=reason,
            bars_held=0,
            stop_price=sl,
            target_price=tp,
            entered_this_bar=True,
        )

    def _close_position(inst_id: str, raw_price: float, fill_time: datetime, exit_reason: str) -> None:
        nonlocal cash, total_commission
        pos = positions.pop(inst_id, None)
        if pos is None:
            return
        fill_price = _apply_slippage(raw_price, "SELL", float(pos.instrument.tick_size))
        notional = pos.qty * fill_price
        comm = notional * comm_rate
        cash += notional - comm
        total_commission += comm
        gross_pnl = (fill_price - pos.entry_price) * pos.qty
        net_pnl = gross_pnl - pos.entry_commission - comm
        cost_basis = pos.entry_price * pos.qty
        pnl_pct = (net_pnl / cost_basis * 100.0) if cost_basis > 0 else 0.0
        trades.append(
            BacktestTrade(
                symbol=pos.instrument.symbol,
                instrument_id=inst_id,
                entry_time=pos.entry_time,
                entry_bar_time=int(pos.entry_time.timestamp()),
                entry_price=round(pos.entry_price, 2),
                exit_time=fill_time,
                exit_bar_time=int(fill_time.timestamp()),
                exit_price=round(fill_price, 2),
                qty=pos.qty,
                pnl=round(net_pnl, 2),
                pnl_pct=round(pnl_pct, 3),
                commission=round(pos.entry_commission + comm, 2),
                bars_held=max(1, pos.bars_held),
                exit_reason=exit_reason,
                entry_reason=pos.entry_reason,
            )
        )

    for ts in timestamps:
        slice_items = timeline_map[ts]
        bar_by_id = {inst.instrument_id: bar for inst, bar in slice_items}

        # Reset intra-bar marker
        for pos in positions.values():
            pos.entered_this_bar = False

        # 1. Execute pending orders from previous bar at current bar's OPEN (TradingView default)
        if pending_orders:
            # Process exits first to free slots and cash
            for iid, order in list(pending_orders.items()):
                if order.side == "EXIT" and iid in bar_by_id:
                    _close_position(iid, float(bar_by_id[iid].open), bar_by_id[iid].start_time, order.exit_reason)
                    pending_orders.pop(iid, None)
            for iid, order in list(pending_orders.items()):
                if order.side == "BUY" and iid in bar_by_id:
                    _open_position(order.instrument, float(bar_by_id[iid].open), bar_by_id[iid].start_time, order.reason)
                    pending_orders.pop(iid, None)

        # 2. Check intrabar Stop-Loss / Take-Profit on open positions (SL checked first conservatively)
        for iid in list(positions.keys()):
            if iid not in bar_by_id:
                continue
            pos = positions[iid]
            bar = bar_by_id[iid]
            o, h, l = float(bar.open), float(bar.high), float(bar.low)
            if pos.stop_price is not None:
                if o <= pos.stop_price:
                    _close_position(iid, o, bar.start_time, "STOP_LOSS_GAP")
                    continue
                if l <= pos.stop_price:
                    _close_position(iid, pos.stop_price, bar.start_time, "STOP_LOSS")
                    continue
            if pos.target_price is not None:
                if o >= pos.target_price:
                    _close_position(iid, o, bar.start_time, "TAKE_PROFIT_GAP")
                    continue
                if h >= pos.target_price:
                    _close_position(iid, pos.target_price, bar.start_time, "TAKE_PROFIT")
                    continue

        # 3. Update indicators & evaluate AST rules on bar close
        any_ready = False
        for inst, bar in slice_items:
            iid = inst.instrument_id
            last_close[iid] = float(bar.close)
            snaps: dict[str, IndicatorSnapshot] = dict(ind_engines[iid].update(bar))
            for extra_tf in compiled.extra_timeframes:
                if extra_tf == timeframe:
                    for k, v in list(snaps.items()):
                        snaps[f"{k}@{extra_tf}"] = v
                elif (iid, extra_tf) in extra_engines:
                    agg, ex_eng = extra_engines[(iid, extra_tf)]
                    ex_snaps: dict[str, IndicatorSnapshot] = {}
                    for hbar in agg.push_bar(bar):
                        ex_snaps = ex_eng.update(hbar)
                    for k, v in ex_snaps.items():
                        snaps[f"{k}@{extra_tf}"] = v

            ev_res = evaluators[iid].evaluate(
                scan_id=scan_id,
                scan_version=scan_version,
                instrument_id=iid,
                expression=expression,
                snapshots=snaps,
            )
            if ev_res.ready:
                any_ready = True
                first_ready_close.setdefault(iid, float(bar.close))

            if iid in positions:
                pos = positions[iid]
                pos.bars_held += 1
                should_exit = False
                exit_why = ""
                if config.exit_on_signal_loss and ev_res.ready and not ev_res.matched:
                    should_exit = True
                    exit_why = "SIGNAL_EXIT"
                elif config.max_hold_bars is not None and pos.bars_held >= config.max_hold_bars:
                    should_exit = True
                    exit_why = "MAX_HOLD"

                if should_exit:
                    if config.fill_timing == "bar_close":
                        _close_position(iid, float(bar.close), bar.end_time, exit_why)
                    else:
                        pending_orders[iid] = _PendingOrder(
                            side="EXIT", instrument=inst, reason="", exit_reason=exit_why
                        )
            elif ev_res.ready and ev_res.matched:
                if config.fill_timing == "bar_close":
                    _open_position(inst, float(bar.close), bar.end_time, ev_res.reason)
                else:
                    pending_orders[iid] = _PendingOrder(
                        side="BUY", instrument=inst, reason=ev_res.reason
                    )

        # 4. Mark-to-market equity & benchmark tracking once indicators have warmed up
        if any_ready:
            ready_bars_count += 1
            if positions:
                bars_in_market += 1
            equity = cash + sum(p.qty * last_close.get(iid, p.entry_price) for iid, p in positions.items())
            if equity > peak_equity:
                peak_equity = equity
            dd = peak_equity - equity
            dd_pct = (dd / peak_equity * 100.0) if peak_equity > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

            if prev_equity > 0:
                bar_returns.append((equity - prev_equity) / prev_equity)
            prev_equity = equity

            if first_ready_close:
                avg_bh_ratio = sum(
                    last_close[iid] / base_p for iid, base_p in first_ready_close.items() if base_p > 0
                ) / len(first_ready_close)
                bench_eq = config.initial_capital * avg_bh_ratio
            else:
                bench_eq = config.initial_capital

            equity_curve.append(
                EquityPoint(
                    time=int(ts.timestamp()),
                    timestamp=ts,
                    equity=round(equity, 2),
                    benchmark_equity=round(bench_eq, 2),
                    drawdown_pct=round(dd_pct, 2),
                )
            )

    # Close any open positions at the final bar close so report reflects realized trades
    final_ts = timestamps[-1]
    final_bars = {inst.instrument_id: bar for inst, bar in timeline_map[final_ts]}
    for iid in list(positions.keys()):
        bar = final_bars.get(iid)
        close_px = float(bar.close) if bar else last_close.get(iid, positions[iid].entry_price)
        close_dt = bar.end_time if bar else final_ts
        _close_position(iid, close_px, close_dt, "END_OF_DATA")

    final_equity = cash
    if equity_curve:
        equity_curve[-1] = EquityPoint(
            time=equity_curve[-1].time,
            timestamp=equity_curve[-1].timestamp,
            equity=round(final_equity, 2),
            benchmark_equity=equity_curve[-1].benchmark_equity,
            drawdown_pct=equity_curve[-1].drawdown_pct,
        )

    net_profit = final_equity - config.initial_capital
    net_profit_pct = (net_profit / config.initial_capital) * 100.0
    bench_return_pct = (
        ((equity_curve[-1].benchmark_equity - config.initial_capital) / config.initial_capital) * 100.0
        if equity_curve
        else 0.0
    )

    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 0 else (None if not wins else 999.0)

    total_trades = len(trades)
    win_rate = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
    avg_trade_pct = (sum(t.pnl_pct for t in trades) / total_trades) if total_trades > 0 else 0.0
    avg_win_pct = (sum(t.pnl_pct for t in wins) / len(wins)) if wins else 0.0
    avg_loss_pct = (sum(t.pnl_pct for t in losses) / len(losses)) if losses else 0.0

    # Annualized CAGR, Volatility, Sharpe, Sortino
    span_days = max(1.0, (timestamps[-1] - timestamps[0]).total_seconds() / 86400.0)
    years = span_days / 365.25
    cagr_pct = (
        ((final_equity / config.initial_capital) ** (1.0 / years) - 1.0) * 100.0
        if final_equity > 0 and years > 0.02
        else net_profit_pct
    )

    ppy = _periods_per_year(timeframe)
    if len(bar_returns) >= 2:
        mean_r = sum(bar_returns) / len(bar_returns)
        var_r = sum((r - mean_r) ** 2 for r in bar_returns) / (len(bar_returns) - 1)
        std_r = math.sqrt(var_r)
        downside_sq = [min(0.0, r) ** 2 for r in bar_returns]
        down_std = math.sqrt(sum(downside_sq) / len(bar_returns))
        ann_vol_pct = std_r * math.sqrt(ppy) * 100.0
        sharpe = (mean_r / std_r) * math.sqrt(ppy) if std_r > 1e-12 else 0.0
        sortino = (mean_r / down_std) * math.sqrt(ppy) if down_std > 1e-12 else 0.0
    else:
        ann_vol_pct = 0.0
        sharpe = 0.0
        sortino = 0.0

    exposure_pct = (bars_in_market / ready_bars_count * 100.0) if ready_bars_count > 0 else 0.0

    single_bars: list[dict[str, Any]] = []
    if is_single_symbol:
        only_bars = next(iter(bars_by_instrument.values()))[1]
        single_bars = [
            {
                "time": int(b.start_time.timestamp()),
                "open": float(b.open),
                "high": float(b.high),
                "low": float(b.low),
                "close": float(b.close),
                "volume": b.volume,
            }
            for b in only_bars
        ]

    assumptions = [
        f"Data source: {config.data_source} ({len(timestamps)} bars, timeframe={timeframe}).",
        "Signal semantics: uses the exact live ScanEvaluator AST and IndicatorEngine warm-up state (zero look-ahead).",
        f"Order execution: {'next bar open (TradingView default)' if config.fill_timing == 'next_bar_open' else 'same bar close (process_orders_on_close)'}.",
        f"Trading friction: {config.commission_pct}% commission per side + {config.slippage_ticks} tick(s) adverse slippage.",
        "Intrabar ambiguity: Stop-Loss is checked before Take-Profit when both fall within one OHLC bar (conservative heuristic).",
    ]

    return BacktestResult(
        scan_id=scan_id,
        scan_name=scan_name,
        scan_version=scan_version,
        timeframe=timeframe,
        data_source=config.data_source,
        range_str=config.range_str,
        fill_timing=config.fill_timing,
        symbols_tested=symbols_tested,
        bars_evaluated=len(timestamps),
        summary=BacktestSummary(
            initial_capital=round(config.initial_capital, 2),
            final_equity=round(final_equity, 2),
            net_profit=round(net_profit, 2),
            net_profit_pct=round(net_profit_pct, 2),
            cagr_pct=round(cagr_pct, 2),
            benchmark_return_pct=round(bench_return_pct, 2),
            total_trades=total_trades,
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate_pct=round(win_rate, 2),
            profit_factor=profit_factor,
            avg_trade_pct=round(avg_trade_pct, 3),
            avg_win_pct=round(avg_win_pct, 3),
            avg_loss_pct=round(avg_loss_pct, 3),
            max_drawdown=round(max_dd, 2),
            max_drawdown_pct=round(max_dd_pct, 2),
            sharpe_ratio=round(sharpe, 2),
            sortino_ratio=round(sortino, 2),
            annualized_volatility_pct=round(ann_vol_pct, 2),
            total_commission_paid=round(total_commission, 2),
            exposure_pct=round(exposure_pct, 2),
        ),
        equity_curve=equity_curve,
        trades=trades,
        bars=single_bars,
        assumptions=assumptions,
    )
