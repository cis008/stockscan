import { Activity, PauseCircle, PlayCircle, Radio, RefreshCw, WifiOff, Zap } from "lucide-react";
import type { StreamHeartbeat } from "../../hooks/useScanStream";
import type { MetricsSnapshot, UserProfile } from "../../types/stockscan";

interface ObservabilityBarProps {
  user: UserProfile;
  wsConnected: boolean;
  stale: boolean;
  heartbeat: StreamHeartbeat | null;
  metrics: MetricsSnapshot | null;
  showDiagnostics: boolean;
  onToggleDiagnostics: () => void;
  onFeedAction: (action: "pause" | "resume" | "disconnect" | "reconnect" | "replay") => void;
  onLogout: () => void;
}

export function ObservabilityBar({
  user,
  wsConnected,
  stale,
  heartbeat,
  metrics,
  showDiagnostics,
  onToggleDiagnostics,
  onFeedAction,
  onLogout,
}: ObservabilityBarProps) {
  const feedConnected = heartbeat?.feed_connected ?? metrics?.feed_connected ?? false;
  const feedPaused = heartbeat?.feed_paused ?? metrics?.feed_paused ?? false;
  const rate = heartbeat?.feed_receive_rate ?? metrics?.feed_receive_rate ?? 0;
  const lagMs = heartbeat?.stream_lag_ms ?? metrics?.consumer_lag_ms ?? 0;

  return (
    <header className="topbar-wrap">
      <div className="topbar">
        <div className="brand">
          <Activity size={20} className="brand-icon" />
          <div>
            <strong>StockScan</strong>
            <span className="muted-xs">NSE Event-Driven Screener</span>
          </div>
        </div>

        <div className="status-pills">
          <span className={`pill ${wsConnected ? "pill-ok" : "pill-err"}`}>
            <Radio size={12} /> WS: {wsConnected ? "Connected" : "Reconnecting"}
          </span>
          <span className={`pill ${feedConnected && !stale ? (feedPaused ? "pill-warn" : "pill-ok") : "pill-err"}`}>
            {feedConnected ? (feedPaused ? "Feed: Paused" : "Feed: Live (IST)") : "Feed: Disconnected"}
          </span>
          <span className="pill pill-neutral mono">{rate.toFixed(1)} ev/s</span>
          <span className="pill pill-neutral mono">Lag: {lagMs.toFixed(1)} ms</span>
        </div>

        <div className="topbar-actions">
          <button
            className="btn btn-xs"
            title="Inject 50 simulated events"
            onClick={() => onFeedAction("replay")}
          >
            <Zap size={12} /> Replay 50
          </button>
          {feedPaused ? (
            <button className="btn btn-xs" onClick={() => onFeedAction("resume")}>
              <PlayCircle size={12} /> Resume
            </button>
          ) : (
            <button className="btn btn-xs" onClick={() => onFeedAction("pause")}>
              <PauseCircle size={12} /> Pause
            </button>
          )}
          {feedConnected ? (
            <button className="btn btn-xs btn-danger-outline" onClick={() => onFeedAction("disconnect")}>
              <WifiOff size={12} /> Sim Drop
            </button>
          ) : (
            <button className="btn btn-xs btn-primary" onClick={() => onFeedAction("reconnect")}>
              <RefreshCw size={12} /> Reconnect
            </button>
          )}
          <button className="btn btn-xs" onClick={onToggleDiagnostics}>
            {showDiagnostics ? "Hide Metrics" : "Metrics"}
          </button>
          <span className="user-pill">{user.full_name}</span>
          <button className="btn btn-xs" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </div>

      {showDiagnostics && metrics && (
        <div className="diagnostics-drawer">
          <div className="metric-box">
            <span>Events Processed</span>
            <strong className="mono">{metrics.total_events_processed}</strong>
          </div>
          <div className="metric-box">
            <span>Queue Depth</span>
            <strong className="mono">{metrics.queue_depth}</strong>
          </div>
          <div className="metric-box">
            <span>Event Proc p50 / p95 / p99</span>
            <strong className="mono">
              {metrics.event_processing_ms.p50} / {metrics.event_processing_ms.p95} /{" "}
              {metrics.event_processing_ms.p99} ms
            </strong>
          </div>
          <div className="metric-box">
            <span>Scan Eval p50 / p95 / p99</span>
            <strong className="mono">
              {metrics.scan_eval_ms.p50} / {metrics.scan_eval_ms.p95} / {metrics.scan_eval_ms.p99} ms
            </strong>
          </div>
          <div className="metric-box">
            <span>Feed-to-Result p95</span>
            <strong className="mono">{metrics.feed_to_result_ms.p95} ms</strong>
          </div>
          <div className="metric-box">
            <span>Seq Gaps / Dup Events</span>
            <strong className="mono">
              {metrics.sequence_gap_count} / {metrics.duplicate_events_dropped}
            </strong>
          </div>
          <div className="metric-box">
            <span>Match Dups Suppressed</span>
            <strong className="mono">{metrics.match_duplicate_count}</strong>
          </div>
          <div className="metric-box">
            <span>Stale Instruments</span>
            <strong className="mono">{metrics.stale_instrument_count}</strong>
          </div>
        </div>
      )}
    </header>
  );
}
