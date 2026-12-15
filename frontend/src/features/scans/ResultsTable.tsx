import { AlertTriangle, TrendingUp } from "lucide-react";
import type { MatchRecord } from "../../types/stockscan";

interface ResultsTableProps {
  matches: MatchRecord[];
  stale: boolean;
  selectedInstrumentId: string | null;
  onSelectInstrument: (instrumentId: string) => void;
}

function formatTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("en-IN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function ResultsTable({
  matches,
  stale,
  selectedInstrumentId,
  onSelectInstrument,
}: ResultsTableProps) {
  if (matches.length === 0) {
    return (
      <div className="empty-state">
        <TrendingUp size={28} />
        <p>No active matches right now for this scan.</p>
        <span className="muted-xs">
          As ticks arrive from the NSE event stream, qualifying equities appear here automatically.
        </span>
      </div>
    );
  }

  const visibleMatches = matches.slice(0, 250);

  return (
    <div className="table-wrap">
      {matches.length > visibleMatches.length && (
        <div className="muted-xs" style={{ padding: "8px 12px", borderBottom: "1px solid var(--border)" }}>
          Showing first {visibleMatches.length} of {matches.length.toLocaleString("en-IN")} active matches.
        </div>
      )}
      <table className="results-table">
        <thead>
          <tr>
            <th>Symbol</th>
            <th>State</th>
            <th className="num">LTP (₹)</th>
            <th className="num">Bar Volume</th>
            <th>Indicators</th>
            <th>Rule Explanation</th>
            <th>Vendor Time</th>
            <th>Observed</th>
            <th>Freshness</th>
          </tr>
        </thead>
        <tbody>
          {visibleMatches.map((m) => {
            const isSelected = m.instrument_id === selectedInstrumentId;
            const indicatorEntries = Object.entries(m.indicator_values).filter(
              ([k]) => k !== "CLOSE" && k !== "VOLUME"
            );
            return (
              <tr
                key={m.instrument_id}
                className={isSelected ? "selected-row" : ""}
                onClick={() => onSelectInstrument(m.instrument_id)}
              >
                <td>
                  <div className="symbol-cell">
                    <strong>{m.symbol}</strong>
                    <span className="muted-xs">{m.instrument_id}</span>
                  </div>
                </td>
                <td>
                  <span className={`state-chip state-${m.state.toLowerCase().replace(/[^a-z]/g, "-")}`}>
                    {m.state}
                  </span>
                </td>
                <td className="num mono">{m.ltp.toFixed(2)}</td>
                <td className="num mono">{m.volume.toLocaleString("en-IN")}</td>
                <td>
                  <div className="indicator-chips">
                    {indicatorEntries.map(([k, v]) => (
                      <span key={k} className="ind-chip">
                        {k}: <strong>{typeof v === "number" ? v.toFixed(2) : v}</strong>
                      </span>
                    ))}
                  </div>
                </td>
                <td className="reason-cell" title={m.reason}>
                  {m.reason}
                </td>
                <td className="mono muted-xs">{formatTime(m.vendor_timestamp)}</td>
                <td className="mono muted-xs">{formatTime(m.observed_at)}</td>
                <td>
                  {stale ? (
                    <span className="fresh-badge stale">
                      <AlertTriangle size={11} /> STALE
                    </span>
                  ) : (
                    <span className="fresh-badge live">{m.finality}</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
