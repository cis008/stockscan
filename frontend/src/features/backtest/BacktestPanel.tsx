import { useEffect, useRef, useState } from "react";
import { createChart, ColorType, LineStyle, type SeriesMarker, type Time } from "lightweight-charts";
import { Maximize2, Minimize2, Play, Upload } from "lucide-react";
import { api } from "../../services/api";
import type { BacktestResult, ScanDefinition, Timeframe } from "../../types/stockscan";

interface BacktestPanelProps {
  scan: ScanDefinition;
  selectedInstrumentId: string;
}

export function BacktestPanel({ scan, selectedInstrumentId }: BacktestPanelProps) {
  const [scope, setScope] = useState<"single" | "universe">("single");
  const [dataSource, setDataSource] = useState<"yahoo_nse" | "simulated" | "csv">("yahoo_nse");
  const [timeframe, setTimeframe] = useState<Timeframe>("1d");
  const [rangeStr, setRangeStr] = useState("10y");
  const [fillTiming, setFillTiming] = useState<"next_bar_open" | "bar_close">("next_bar_open");
  const [initialCapital, setInitialCapital] = useState(100000);
  const [commissionPct, setCommissionPct] = useState(0.05);
  const [slippageTicks, setSlippageTicks] = useState(1);
  const [stopLossPct, setStopLossPct] = useState(3.0);
  const [takeProfitPct, setTakeProfitPct] = useState(6.0);
  const [maxHoldBars, setMaxHoldBars] = useState(20);
  const [exitOnSignalLoss, setExitOnSignalLoss] = useState(false);
  const [csvContent, setCsvContent] = useState("");

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [expandedChart, setExpandedChart] = useState<"equity" | "trades" | null>(null);

  const equityChartRef = useRef<HTMLDivElement | null>(null);
  const tradeChartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!expandedChart) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpandedChart(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expandedChart]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await api.runBacktest(scan.scan_id, {
        instrument_id: scope === "single" ? selectedInstrumentId : null,
        timeframe,
        data_source: dataSource,
        range_str: rangeStr,
        fill_timing: fillTiming,
        initial_capital: initialCapital,
        commission_pct: commissionPct,
        slippage_ticks: slippageTicks,
        stop_loss_pct: stopLossPct > 0 ? stopLossPct : null,
        take_profit_pct: takeProfitPct > 0 ? takeProfitPct : null,
        max_hold_bars: maxHoldBars > 0 ? maxHoldBars : null,
        exit_on_signal_loss: exitOnSignalLoss,
        max_positions: 5,
        csv_content: dataSource === "csv" ? csvContent : undefined,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Backtest failed");
    } finally {
      setRunning(false);
    }
  };

  // Render Equity Curve vs Benchmark
  useEffect(() => {
    const el = equityChartRef.current;
    if (!el || !result || result.equity_curve.length === 0) return;

    const chart = createChart(el, {
      layout: { background: { type: ColorType.Solid, color: "#0b111b" }, textColor: "#94a3b8" },
      grid: { vertLines: { color: "#172133" }, horzLines: { color: "#172133" } },
      width: el.clientWidth,
      height: 220,
      timeScale: { timeVisible: result.timeframe !== "1d", borderColor: "#1e293b" },
      rightPriceScale: { borderColor: "#1e293b" },
    });

    const stratSeries = chart.addLineSeries({ color: "#10b981", lineWidth: 2, title: "Strategy" });
    const benchSeries = chart.addLineSeries({
      color: "#64748b",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "Buy & Hold",
    });

    stratSeries.setData(result.equity_curve.map((p) => ({ time: p.time as Time, value: p.equity })));
    benchSeries.setData(
      result.equity_curve.map((p) => ({ time: p.time as Time, value: p.benchmark_equity }))
    );
    chart.timeScale().fitContent();

    const obs = new ResizeObserver(() => {
      if (equityChartRef.current) {
        const rect = equityChartRef.current.getBoundingClientRect();
        chart.applyOptions({
          width: Math.max(200, Math.floor(rect.width)),
          height: Math.max(220, Math.floor(rect.height)),
        });
      }
    });
    obs.observe(el);

    return () => {
      obs.disconnect();
      chart.remove();
    };
  }, [result]);

  // Render Price Candles + Buy/Sell Trade Markers (TradingView Strategy Tester style)
  useEffect(() => {
    const el = tradeChartRef.current;
    if (!el || !result || result.bars.length === 0) return;

    const chart = createChart(el, {
      layout: { background: { type: ColorType.Solid, color: "#0b111b" }, textColor: "#94a3b8" },
      grid: { vertLines: { color: "#172133" }, horzLines: { color: "#172133" } },
      width: el.clientWidth,
      height: 260,
      timeScale: { timeVisible: result.timeframe !== "1d", borderColor: "#1e293b" },
      rightPriceScale: { borderColor: "#1e293b" },
    });

    const candles = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });
    candles.setData(
      result.bars.map((b) => ({
        time: b.time as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    const markers: SeriesMarker<Time>[] = [];
    for (const tr of result.trades) {
      markers.push({
        time: tr.entry_bar_time as Time,
        position: "belowBar",
        color: "#10b981",
        shape: "arrowUp",
        text: `BUY ₹${tr.entry_price}`,
      });
      markers.push({
        time: tr.exit_bar_time as Time,
        position: "aboveBar",
        color: tr.pnl >= 0 ? "#38bdf8" : "#ef4444",
        shape: "arrowDown",
        text: `${tr.exit_reason} (${tr.pnl_pct >= 0 ? "+" : ""}${tr.pnl_pct.toFixed(1)}%)`,
      });
    }
    markers.sort((a, b) => Number(a.time) - Number(b.time));
    candles.setMarkers(markers);
    chart.timeScale().fitContent();

    const obs = new ResizeObserver(() => {
      if (tradeChartRef.current) {
        const rect = tradeChartRef.current.getBoundingClientRect();
        chart.applyOptions({
          width: Math.max(200, Math.floor(rect.width)),
          height: Math.max(260, Math.floor(rect.height)),
        });
      }
    });
    obs.observe(el);

    return () => {
      obs.disconnect();
      chart.remove();
    };
  }, [result]);

  const handleCsvUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => setCsvContent(String(reader.result || ""));
    reader.readAsText(file);
  };

  return (
    <div className="backtest-wrap">
      <div className="bt-config-card">
        <div className="bt-grid">
          <label>
            <span>Test Scope</span>
            <select value={scope} onChange={(e) => setScope(e.target.value as "single" | "universe")}>
              <option value="single">Selected Stock ({selectedInstrumentId})</option>
              <option value="universe">Scan Universe ({scan.universe}, sample)</option>
            </select>
          </label>
          <label>
            <span>Historical Data</span>
            <select
              value={dataSource}
              onChange={(e) => setDataSource(e.target.value as "yahoo_nse" | "simulated" | "csv")}
            >
              <option value="yahoo_nse">Real NSE Bars (Yahoo Finance)</option>
              <option value="simulated">Simulated NSE Bars (Offline)</option>
              <option value="csv">Upload OHLCV CSV</option>
            </select>
          </label>
          <label>
            <span>Timeframe</span>
            <select value={timeframe} onChange={(e) => setTimeframe(e.target.value as Timeframe)}>
              <option value="1d">1d (Daily)</option>
              <option value="1w">1w (Weekly)</option>
              <option value="1mo">1mo (Monthly)</option>
              <option value="15m">15m (up to 60d)</option>
              <option value="5m">5m (up to 60d)</option>
              <option value="1m">1m (up to 5d)</option>
            </select>
          </label>
          <label>
            <span>Date Range</span>
            <select value={rangeStr} onChange={(e) => setRangeStr(e.target.value)}>
              <option value="5d">5 Days</option>
              <option value="1mo">1 Month</option>
              <option value="3mo">3 Months</option>
              <option value="6mo">6 Months</option>
              <option value="1y">1 Year</option>
              <option value="2y">2 Years</option>
              <option value="3y">3 Years</option>
              <option value="5y">5 Years</option>
              <option value="10y">10 Years</option>
              <option value="max">20 Years (Max)</option>
            </select>
          </label>
          <label>
            <span>Order Fill Model</span>
            <select
              value={fillTiming}
              onChange={(e) => setFillTiming(e.target.value as "next_bar_open" | "bar_close")}
            >
              <option value="next_bar_open">Next Bar Open (TradingView Default)</option>
              <option value="bar_close">Same Bar Close (process_orders_on_close)</option>
            </select>
          </label>
          <label>
            <span>Capital (₹)</span>
            <input
              type="number"
              min={1000}
              value={initialCapital}
              onChange={(e) => setInitialCapital(Number(e.target.value) || 100000)}
            />
          </label>
          <label>
            <span>Commission (% / side)</span>
            <input
              type="number"
              step="0.01"
              min={0}
              value={commissionPct}
              onChange={(e) => setCommissionPct(Number(e.target.value) || 0)}
            />
          </label>
          <label>
            <span>Slippage (ticks × ₹0.05)</span>
            <input
              type="number"
              min={0}
              max={50}
              value={slippageTicks}
              onChange={(e) => setSlippageTicks(Number(e.target.value) || 0)}
            />
          </label>
          <label>
            <span>Stop Loss (%)</span>
            <input
              type="number"
              step="0.5"
              min={0}
              value={stopLossPct}
              onChange={(e) => setStopLossPct(Number(e.target.value) || 0)}
            />
          </label>
          <label>
            <span>Take Profit (%)</span>
            <input
              type="number"
              step="0.5"
              min={0}
              value={takeProfitPct}
              onChange={(e) => setTakeProfitPct(Number(e.target.value) || 0)}
            />
          </label>
          <label>
            <span>Max Hold (bars)</span>
            <input
              type="number"
              min={0}
              value={maxHoldBars}
              onChange={(e) => setMaxHoldBars(Number(e.target.value) || 0)}
            />
          </label>
          <div className="bt-actions">
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={exitOnSignalLoss}
                onChange={(e) => setExitOnSignalLoss(e.target.checked)}
              />
              <span>Exit on signal off</span>
            </label>
            <button className="btn btn-primary" onClick={handleRun} disabled={running}>
              <Play size={14} /> {running ? "Running Backtest..." : "Run Backtest"}
            </button>
          </div>
        </div>

        {dataSource === "csv" && (
          <div className="csv-box">
            <label className="btn btn-xs">
              <Upload size={12} /> Load CSV File
              <input type="file" accept=".csv" onChange={handleCsvUpload} style={{ display: "none" }} />
            </label>
            <textarea
              rows={3}
              value={csvContent}
              onChange={(e) => setCsvContent(e.target.value)}
              placeholder="Paste OHLCV CSV (date,open,high,low,close,volume)..."
            />
          </div>
        )}
      </div>

      {error && <div className="error-banner">{error}</div>}

      {result && (
        <>
          <div className="bt-kpis">
            <div className="metric-box">
              <span>Net Profit</span>
              <strong className={`mono ${result.summary.net_profit >= 0 ? "text-green" : "text-red"}`}>
                ₹{result.summary.net_profit.toLocaleString("en-IN")} ({result.summary.net_profit_pct >= 0 ? "+" : ""}
                {result.summary.net_profit_pct}%)
              </strong>
            </div>
            <div className="metric-box">
              <span>Buy &amp; Hold Benchmark</span>
              <strong className="mono">{result.summary.benchmark_return_pct}%</strong>
            </div>
            <div className="metric-box">
              <span>Win Rate / Trades</span>
              <strong className="mono">
                {result.summary.win_rate_pct}% ({result.summary.winning_trades}/{result.summary.total_trades})
              </strong>
            </div>
            <div className="metric-box">
              <span>Profit Factor</span>
              <strong className="mono">{result.summary.profit_factor ?? "—"}</strong>
            </div>
            <div className="metric-box">
              <span>Max Drawdown</span>
              <strong className="mono text-red">-{result.summary.max_drawdown_pct}%</strong>
            </div>
            <div className="metric-box">
              <span>Sharpe / Sortino</span>
              <strong className="mono">
                {result.summary.sharpe_ratio} / {result.summary.sortino_ratio}
              </strong>
            </div>
            <div className="metric-box">
              <span>CAGR / Exposure</span>
              <strong className="mono">
                {result.summary.cagr_pct}% / {result.summary.exposure_pct}%
              </strong>
            </div>
            <div className="metric-box">
              <span>Commissions Paid</span>
              <strong className="mono">₹{result.summary.total_commission_paid.toLocaleString("en-IN")}</strong>
            </div>
          </div>

          {expandedChart && <div className="chart-backdrop" onClick={() => setExpandedChart(null)} />}
          <div className="bt-charts-grid">
            <div className={`chart-panel ${expandedChart === "equity" ? "chart-panel-expanded" : ""}`}>
              <div className="chart-header">
                <div className="chart-title">
                  <strong>Equity Curve (Green) vs. Buy &amp; Hold (Dashed)</strong>
                  <span className="muted-xs">
                    {result.symbols_tested.join(", ")} · {result.bars_evaluated} bars
                    {result.equity_curve.length > 0 &&
                      ` (${result.equity_curve[0].timestamp.slice(0, 10)} → ${result.equity_curve[result.equity_curve.length - 1].timestamp.slice(0, 10)})`}
                  </span>
                </div>
                <button
                  type="button"
                  className="btn btn-xs"
                  onClick={() => setExpandedChart((c) => (c === "equity" ? null : "equity"))}
                >
                  {expandedChart === "equity" ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                  {expandedChart === "equity" ? "Minimize" : "Enlarge"}
                </button>
              </div>
              <div
                ref={equityChartRef}
                className={`bt-chart-canvas ${expandedChart === "equity" ? "expanded" : ""}`}
              />
            </div>

            {result.bars.length > 0 && (
              <div className={`chart-panel ${expandedChart === "trades" ? "chart-panel-expanded" : ""}`}>
                <div className="chart-header">
                  <div className="chart-title">
                    <strong>Trade Executions on {result.symbols_tested[0]}</strong>
                    <span className="muted-xs">Green ↑ Entry · Blue/Red ↓ Exit</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => setExpandedChart((c) => (c === "trades" ? null : "trades"))}
                  >
                    {expandedChart === "trades" ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                    {expandedChart === "trades" ? "Minimize" : "Enlarge"}
                  </button>
                </div>
                <div
                  ref={tradeChartRef}
                  className={`bt-chart-canvas-tall ${expandedChart === "trades" ? "expanded" : ""}`}
                />
              </div>
            )}
          </div>

          <div className="table-wrap">
            <table className="results-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Entry Time</th>
                  <th className="num">Entry (₹)</th>
                  <th>Exit Time</th>
                  <th className="num">Exit (₹)</th>
                  <th className="num">Qty</th>
                  <th className="num">Net PnL (₹)</th>
                  <th className="num">Return</th>
                  <th>Bars</th>
                  <th>Exit Reason</th>
                </tr>
              </thead>
              <tbody>
                {result.trades.map((tr, idx) => (
                  <tr key={`${tr.symbol}-${tr.entry_bar_time}-${idx}`}>
                    <td>
                      <strong>{tr.symbol}</strong>
                    </td>
                    <td className="mono muted-xs">{new Date(tr.entry_time).toLocaleString("en-IN", { hour12: false })}</td>
                    <td className="num mono">{tr.entry_price.toFixed(2)}</td>
                    <td className="mono muted-xs">{new Date(tr.exit_time).toLocaleString("en-IN", { hour12: false })}</td>
                    <td className="num mono">{tr.exit_price.toFixed(2)}</td>
                    <td className="num mono">{tr.qty}</td>
                    <td className={`num mono ${tr.pnl >= 0 ? "text-green" : "text-red"}`}>
                      {tr.pnl >= 0 ? "+" : ""}
                      {tr.pnl.toFixed(2)}
                    </td>
                    <td className={`num mono ${tr.pnl_pct >= 0 ? "text-green" : "text-red"}`}>
                      {tr.pnl_pct >= 0 ? "+" : ""}
                      {tr.pnl_pct.toFixed(2)}%
                    </td>
                    <td className="mono">{tr.bars_held}</td>
                    <td>
                      <span className="pill pill-neutral">{tr.exit_reason}</span>
                    </td>
                  </tr>
                ))}
                {result.trades.length === 0 && (
                  <tr>
                    <td colSpan={10} className="muted-sm" style={{ textAlign: "center", padding: "1.2rem" }}>
                      No trades triggered for this rule and date range. Try loosening thresholds or testing another symbol/timeframe.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="bt-assumptions">
            <strong>Model Assumptions (Study Guide Ch. 11):</strong>
            <ul>
              {result.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </div>
        </>
      )}
    </div>
  );
}
