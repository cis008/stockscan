import { useEffect, useRef, useState } from "react";
import { createChart, ColorType, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { Maximize2, Minimize2 } from "lucide-react";
import { api } from "../../services/api";
import type { BarPoint, Instrument, Timeframe } from "../../types/stockscan";

interface CandlestickPanelProps {
  instrumentId: string;
  timeframe: Timeframe;
  onTimeframeChange: (tf: Timeframe) => void;
}

const TIMEFRAMES: Timeframe[] = ["1m", "5m", "15m", "1d", "1w", "1mo"];

export function CandlestickPanel({ instrumentId, timeframe, onTimeframeChange }: CandlestickPanelProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);

  const [instrument, setInstrument] = useState<Instrument | null>(null);
  const [indicators, setIndicators] = useState<
    Record<string, { status: string; value: number | null; finality: string }>
  >({});
  const [lastBar, setLastBar] = useState<BarPoint | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#0b111b" },
        textColor: "#94a3b8",
      },
      grid: {
        vertLines: { color: "#172133" },
        horzLines: { color: "#172133" },
      },
      width: el.clientWidth,
      height: 300,
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: "#1e293b",
      },
      rightPriceScale: {
        borderColor: "#1e293b",
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    const volumeSeries = chart.addHistogramSeries({
      color: "#334155",
      priceFormat: { type: "volume" },
      priceScaleId: "",
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;

    const observer = new ResizeObserver(() => {
      if (containerRef.current) {
        const rect = containerRef.current.getBoundingClientRect();
        chart.applyOptions({
          width: Math.max(200, Math.floor(rect.width)),
          height: Math.max(260, Math.floor(rect.height)),
        });
      }
    });
    observer.observe(el);

    return () => {
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const useYahoo = timeframe === "1d" || timeframe === "1w" || timeframe === "1mo";
        const res = await api.getBars(
          instrumentId,
          timeframe,
          useYahoo ? 2600 : 252,
          useYahoo ? "yahoo_nse" : "sim",
          "10y"
        );
        if (!active) return;
        setInstrument(res.instrument);
        setIndicators(res.indicators);
        if (res.bars.length > 0) {
          setLastBar(res.bars[res.bars.length - 1]);
        }
        if (candleSeriesRef.current && volumeSeriesRef.current) {
          // Deduplicate strictly increasing timestamps for lightweight-charts
          const seen = new Set<number>();
          const uniqueBars = res.bars.filter((b) => {
            if (seen.has(b.time)) return false;
            seen.add(b.time);
            return true;
          });
          candleSeriesRef.current.setData(
            uniqueBars.map((b) => ({
              time: b.time as Time,
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
            }))
          );
          volumeSeriesRef.current.setData(
            uniqueBars.map((b) => ({
              time: b.time as Time,
              value: b.volume,
              color: b.close >= b.open ? "rgba(16, 185, 129, 0.35)" : "rgba(239, 68, 68, 0.35)",
            }))
          );
        }
      } catch {
        // ignore transient errors
      }
    };

    load();
    if (timeframe === "1d" || timeframe === "1w" || timeframe === "1mo") {
      return () => {
        active = false;
      };
    }
    const timer = window.setInterval(load, 1500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [instrumentId, timeframe]);

  const indicatorTags = Object.entries(indicators).filter(
    ([k, v]) => !["OPEN", "HIGH", "LOW", "CLOSE", "LTP", "VOLUME"].includes(k) && v.value !== null
  );

  return (
    <>
      {expanded && <div className="chart-backdrop" onClick={() => setExpanded(false)} />}
      <section className={`chart-panel ${expanded ? "chart-panel-expanded" : ""}`}>
        <div className="chart-header">
          <div className="chart-title">
            <strong>{instrument ? `${instrument.symbol} · ${instrument.name}` : instrumentId}</strong>
            {lastBar && (
              <span className="mono muted-xs">
                O:{lastBar.open.toFixed(2)} H:{lastBar.high.toFixed(2)} L:{lastBar.low.toFixed(2)} C:
                {lastBar.close.toFixed(2)} ({lastBar.finality})
              </span>
            )}
          </div>
          <div className="row-gap">
            <div className="tf-tabs">
              {TIMEFRAMES.map((tf) => (
                <button
                  key={tf}
                  className={`tf-btn ${tf === timeframe ? "active" : ""}`}
                  onClick={() => onTimeframeChange(tf)}
                >
                  {tf}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="btn btn-xs"
              title={expanded ? "Exit enlarged view (Esc)" : "Enlarge chart"}
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
              {expanded ? "Minimize" : "Enlarge"}
            </button>
          </div>
        </div>

        {indicatorTags.length > 0 && (
          <div className="chart-indicators-strip">
            {indicatorTags.map(([k, v]) => (
              <span key={k} className="ind-chip">
                {k}: <strong>{v.value?.toFixed(2)}</strong>
              </span>
            ))}
          </div>
        )}

        <div ref={containerRef} className={`chart-canvas ${expanded ? "expanded" : ""}`} />
      </section>
    </>
  );
}
