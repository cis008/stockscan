import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, BarChart3, Clock, History, Layers } from "lucide-react";
import { BacktestPanel } from "./features/backtest/BacktestPanel";
import { CandlestickPanel } from "./features/charts/CandlestickPanel";
import { ObservabilityBar } from "./features/market/ObservabilityBar";
import { ResultsTable } from "./features/scans/ResultsTable";
import { RuleBuilderModal } from "./features/scans/RuleBuilderModal";
import { ScanSidebar } from "./features/scans/ScanSidebar";
import { useScanStream } from "./hooks/useScanStream";
import { api, getStoredToken, setStoredToken } from "./services/api";
import type {
  AuditEvent,
  Instrument,
  MatchRecord,
  MetricsSnapshot,
  ScanCreatePayload,
  ScanDefinition,
  Timeframe,
  UserProfile,
} from "./types/stockscan";

export function App() {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [emailInput, setEmailInput] = useState("demo@stockscan.in");
  const [passwordInput, setPasswordInput] = useState("demo1234");
  const [isRegisterMode, setIsRegisterMode] = useState(false);
  const [fullNameInput, setFullNameInput] = useState("");

  const [scans, setScans] = useState<ScanDefinition[]>([]);
  const [selectedScanId, setSelectedScanId] = useState<string | null>(null);
  const [universes, setUniverses] = useState<string[]>(["NSE_CASH_LIQUID"]);
  const [universeCounts, setUniverseCounts] = useState<Record<string, number>>({});
  const [totalInstruments, setTotalInstruments] = useState<number>(0);
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [instrumentQuery, setInstrumentQuery] = useState("");
  const [selectedInstrumentId, setSelectedInstrumentId] = useState<string>("NSE:RELIANCE");
  const [chartTimeframe, setChartTimeframe] = useState<Timeframe>("1m");

  const [activeTab, setActiveTab] = useState<"live" | "history" | "audit" | "backtest">("live");
  const [matchHistory, setMatchHistory] = useState<MatchRecord[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [metrics, setMetrics] = useState<MetricsSnapshot | null>(null);
  const [showDiagnostics, setShowDiagnostics] = useState(true);

  const [builderOpen, setBuilderOpen] = useState(false);
  const [editingScan, setEditingScan] = useState<ScanDefinition | null>(null);

  const scanIds = useMemo(() => scans.map((s) => s.scan_id), [scans]);
  const stream = useScanStream(token, scanIds);

  const loadWorkspace = useCallback(async () => {
    const [me, scanList, instData, m] = await Promise.all([
      api.me(),
      api.listScans(),
      api.getInstruments(),
      api.getMetrics(),
    ]);
    setUser(me);
    setScans(scanList);
    setUniverses(instData.universes);
    setUniverseCounts(instData.universe_counts || {});
    setTotalInstruments(instData.total_instruments || instData.instruments.length);
    setInstruments(instData.instruments);
    setMetrics(m);
    if (scanList.length > 0) {
      setSelectedScanId((prev) => prev && scanList.some((s) => s.scan_id === prev) ? prev : scanList[0].scan_id);
    }
  }, []);

  useEffect(() => {
    if (!token) return;
    loadWorkspace().catch(() => {
      setStoredToken(null);
      setToken(null);
      setUser(null);
    });
  }, [token, loadWorkspace]);

  // Poll metrics periodically for p50/p95/p99 latency & queue depth
  useEffect(() => {
    if (!token) return;
    const timer = window.setInterval(() => {
      api.getMetrics().then(setMetrics).catch(() => {});
    }, 2500);
    return () => window.clearInterval(timer);
  }, [token]);

  // Search full NSE equity master when query changes
  useEffect(() => {
    if (!token) return;
    const timer = window.setTimeout(() => {
      api
        .getInstruments(instrumentQuery, undefined, 80)
        .then((res) => {
          setInstruments(res.instruments);
          if (instrumentQuery.trim() && res.instruments.length > 0) {
            setSelectedInstrumentId(res.instruments[0].instrument_id);
          }
        })
        .catch(() => {});
    }, 150);
    return () => window.clearTimeout(timer);
  }, [instrumentQuery, token]);

  const selectedScan = useMemo(
    () => scans.find((s) => s.scan_id === selectedScanId) ?? null,
    [scans, selectedScanId]
  );

  useEffect(() => {
    if (selectedScan) {
      setChartTimeframe(selectedScan.timeframe);
    }
  }, [selectedScan]);

  useEffect(() => {
    if (!selectedScanId || !token) return;
    if (activeTab === "history") {
      api.getScanMatches(selectedScanId, 100).then((r) => setMatchHistory(r.history)).catch(() => {});
    } else if (activeTab === "audit") {
      api.getScanAudit(selectedScanId).then(setAuditEvents).catch(() => {});
    }
  }, [selectedScanId, activeTab, token, scans]);

  const activeMatches: MatchRecord[] = useMemo(() => {
    if (!selectedScanId) return [];
    const map = stream.matchesByScan[selectedScanId] || {};
    return Object.values(map).sort((a, b) => a.symbol.localeCompare(b.symbol));
  }, [selectedScanId, stream.matchesByScan]);

  const handleAuthSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    try {
      const res = isRegisterMode
        ? await api.register(emailInput, passwordInput, fullNameInput || "Trader")
        : await api.login(emailInput, passwordInput);
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setUser(res.user);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    }
  };

  const handleDemoLogin = async () => {
    setAuthError(null);
    try {
      const res = await api.demoLogin();
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setUser(res.user);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Demo login failed");
    }
  };

  const handleLogout = () => {
    setStoredToken(null);
    setToken(null);
    setUser(null);
    setScans([]);
  };

  const handleSaveScan = async (payload: ScanCreatePayload, scanId?: string) => {
    if (scanId) {
      const updated = await api.updateScan(scanId, payload);
      setScans((prev) => prev.map((s) => (s.scan_id === scanId ? updated : s)));
      setSelectedScanId(updated.scan_id);
    } else {
      const created = await api.createScan(payload);
      setScans((prev) => [...prev, created]);
      setSelectedScanId(created.scan_id);
    }
  };

  const handleToggleStatus = async (scan: ScanDefinition) => {
    const updated =
      scan.status === "ACTIVE" ? await api.pauseScan(scan.scan_id) : await api.enableScan(scan.scan_id);
    setScans((prev) => prev.map((s) => (s.scan_id === scan.scan_id ? updated : s)));
  };

  const handleDuplicate = async (scanId: string) => {
    const dup = await api.duplicateScan(scanId);
    setScans((prev) => [...prev, dup]);
    setSelectedScanId(dup.scan_id);
  };

  const handleDelete = async (scanId: string) => {
    await api.deleteScan(scanId);
    setScans((prev) => {
      const next = prev.filter((s) => s.scan_id !== scanId);
      if (selectedScanId === scanId) {
        setSelectedScanId(next[0]?.scan_id ?? null);
      }
      return next;
    });
  };

  const handleFeedAction = async (action: "pause" | "resume" | "disconnect" | "reconnect" | "replay") => {
    const updated = await api.controlFeed(action, 50);
    setMetrics(updated);
  };

  if (!token || !user) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <div className="auth-logo">
            <Activity size={26} className="brand-icon" />
            <div>
              <h1>StockScan</h1>
              <p>Low-latency, event-driven Indian equity screener</p>
            </div>
          </div>

          {authError && <div className="error-banner">{authError}</div>}

          <button className="btn btn-primary btn-full" onClick={handleDemoLogin}>
            Enter Demo Workspace (demo@stockscan.in)
          </button>

          <div className="divider">
            <span>or sign in with credentials</span>
          </div>

          <form onSubmit={handleAuthSubmit} className="auth-form">
            {isRegisterMode && (
              <label>
                <span>Full Name</span>
                <input
                  value={fullNameInput}
                  onChange={(e) => setFullNameInput(e.target.value)}
                  placeholder="Priya Sharma"
                  required
                />
              </label>
            )}
            <label>
              <span>Email</span>
              <input
                type="email"
                value={emailInput}
                onChange={(e) => setEmailInput(e.target.value)}
                required
              />
            </label>
            <label>
              <span>Password</span>
              <input
                type="password"
                value={passwordInput}
                onChange={(e) => setPasswordInput(e.target.value)}
                required
              />
            </label>
            <button type="submit" className="btn btn-full">
              {isRegisterMode ? "Create Account" : "Sign In"}
            </button>
          </form>

          <button
            type="button"
            className="link-btn"
            onClick={() => setIsRegisterMode((v) => !v)}
          >
            {isRegisterMode ? "Already have an account? Sign in" : "Need a second user for isolation testing? Register"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <ObservabilityBar
        user={user}
        wsConnected={stream.connected}
        stale={stream.stale}
        heartbeat={stream.lastHeartbeat}
        metrics={metrics}
        showDiagnostics={showDiagnostics}
        onToggleDiagnostics={() => setShowDiagnostics((v) => !v)}
        onFeedAction={handleFeedAction}
        onLogout={handleLogout}
      />

      <div className="workspace">
        <ScanSidebar
          scans={scans}
          selectedScanId={selectedScanId}
          matchesByScan={stream.matchesByScan}
          onSelect={setSelectedScanId}
          onCreateNew={() => {
            setEditingScan(null);
            setBuilderOpen(true);
          }}
          onEdit={(scan) => {
            setEditingScan(scan);
            setBuilderOpen(true);
          }}
          onToggleStatus={handleToggleStatus}
          onDuplicate={handleDuplicate}
          onDelete={handleDelete}
        />

        <main className="main-pane">
          {selectedScan ? (
            <>
              <div className="scan-header">
                <div>
                  <div className="row-gap">
                    <h1>{selectedScan.name}</h1>
                    <span className={`badge badge-${selectedScan.status.toLowerCase()}`}>
                      {selectedScan.status}
                    </span>
                    <span className="pill pill-neutral">v{selectedScan.version}</span>
                  </div>
                  <p className="muted-sm">
                    {selectedScan.description || "Custom technical AST rule"} · Universe:{" "}
                    <strong>{selectedScan.universe}</strong> · Timeframe:{" "}
                    <strong>{selectedScan.timeframe}</strong> · Mode:{" "}
                    <strong>{selectedScan.evaluation}</strong>
                  </p>
                </div>

                <div className="tab-group">
                  <button
                    className={`tab-btn ${activeTab === "live" ? "active" : ""}`}
                    onClick={() => setActiveTab("live")}
                  >
                    <Layers size={14} /> Live Matches ({activeMatches.length})
                  </button>
                  <button
                    className={`tab-btn ${activeTab === "history" ? "active" : ""}`}
                    onClick={() => setActiveTab("history")}
                  >
                    <History size={14} /> Signal History
                  </button>
                  <button
                    className={`tab-btn ${activeTab === "audit" ? "active" : ""}`}
                    onClick={() => setActiveTab("audit")}
                  >
                    <Clock size={14} /> Audit Trail
                  </button>
                  <button
                    className={`tab-btn ${activeTab === "backtest" ? "active" : ""}`}
                    onClick={() => setActiveTab("backtest")}
                  >
                    <BarChart3 size={14} /> Backtest
                  </button>
                </div>
              </div>

              {activeTab === "live" && (
                <ResultsTable
                  matches={activeMatches}
                  stale={stream.stale}
                  selectedInstrumentId={selectedInstrumentId}
                  onSelectInstrument={setSelectedInstrumentId}
                />
              )}

              {activeTab === "history" && (
                <div className="table-wrap">
                  <table className="results-table">
                    <thead>
                      <tr>
                        <th>Observed</th>
                        <th>Symbol</th>
                        <th>State</th>
                        <th className="num">LTP (₹)</th>
                        <th>Finality</th>
                        <th>Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {matchHistory.map((h) => (
                        <tr
                          key={h.idempotency_key}
                          onClick={() => setSelectedInstrumentId(h.instrument_id)}
                        >
                          <td className="mono muted-xs">
                            {new Date(h.observed_at).toLocaleTimeString("en-IN", { hour12: false })}
                          </td>
                          <td>
                            <strong>{h.symbol}</strong>
                          </td>
                          <td>
                            <span className={`state-chip state-${h.state.toLowerCase().replace(/[^a-z]/g, "-")}`}>
                              {h.state}
                            </span>
                          </td>
                          <td className="num mono">{h.ltp.toFixed(2)}</td>
                          <td className="muted-xs">{h.finality}</td>
                          <td className="reason-cell">{h.reason}</td>
                        </tr>
                      ))}
                      {matchHistory.length === 0 && (
                        <tr>
                          <td colSpan={6} className="muted-sm" style={{ textAlign: "center", padding: "1.5rem" }}>
                            No persisted transitions recorded yet for this scan.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              )}

              {activeTab === "audit" && (
                <div className="table-wrap">
                  <table className="results-table">
                    <thead>
                      <tr>
                        <th>Timestamp</th>
                        <th>Actor</th>
                        <th>Action</th>
                        <th>Metadata</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditEvents.map((ev) => (
                        <tr key={ev.id}>
                          <td className="mono muted-xs">
                            {new Date(ev.timestamp).toLocaleString("en-IN", { hour12: false })}
                          </td>
                          <td className="mono">{ev.actor}</td>
                          <td>
                            <span className="pill pill-neutral">{ev.action}</span>
                          </td>
                          <td className="mono muted-xs">{JSON.stringify(ev.metadata)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {activeTab === "backtest" && (
                <BacktestPanel scan={selectedScan} selectedInstrumentId={selectedInstrumentId} />
              )}
            </>
          ) : (
            <div className="empty-state">
              <p>Create your first scan from the left sidebar.</p>
            </div>
          )}

          <div className="bottom-grid">
            <div className="chart-section">
              <div className="instrument-picker">
                <span className="muted-xs">
                  Inspect NSE Equity ({totalInstruments ? totalInstruments.toLocaleString("en-IN") : instruments.length} listed):
                </span>
                <input
                  type="search"
                  value={instrumentQuery}
                  onChange={(e) => setInstrumentQuery(e.target.value)}
                  placeholder="Search symbol or company (e.g. ZOMATO, MRF, TRENT)..."
                  style={{ minWidth: "230px" }}
                />
                <select
                  value={selectedInstrumentId}
                  onChange={(e) => setSelectedInstrumentId(e.target.value)}
                >
                  {!instruments.some((i) => i.instrument_id === selectedInstrumentId) && (
                    <option value={selectedInstrumentId}>{selectedInstrumentId}</option>
                  )}
                  {instruments.map((inst) => (
                    <option key={inst.instrument_id} value={inst.instrument_id}>
                      {inst.symbol} ({inst.series}) — {inst.name}
                    </option>
                  ))}
                </select>
              </div>
              <CandlestickPanel
                instrumentId={selectedInstrumentId}
                timeframe={chartTimeframe}
                onTimeframeChange={setChartTimeframe}
              />
            </div>

            <aside className="ticker-feed">
              <h3>Live Signal Tape</h3>
              <div className="tape-list">
                {stream.recentEvents.map((ev) => (
                  <div key={ev.id} className="tape-item">
                    <span className={`tape-dot ${ev.type === "match_entered" ? "up" : "down"}`} />
                    <div>
                      <div className="tape-detail">{ev.detail}</div>
                      <div className="muted-xs mono">
                        {new Date(ev.time).toLocaleTimeString("en-IN", { hour12: false })} · {ev.scan_id}
                      </div>
                    </div>
                  </div>
                ))}
                {stream.recentEvents.length === 0 && (
                  <p className="muted-xs">Waiting for new ENTERED / EXITED transitions...</p>
                )}
              </div>
            </aside>
          </div>
        </main>
      </div>

      {builderOpen && (
        <RuleBuilderModal
          universes={universes}
          universeCounts={universeCounts}
          editingScan={editingScan}
          onClose={() => setBuilderOpen(false)}
          onSave={handleSaveScan}
        />
      )}
    </div>
  );
}
export default App;
