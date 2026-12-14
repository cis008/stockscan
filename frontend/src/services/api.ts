import type {
  AuditEvent,
  BacktestRequest,
  BacktestResult,
  BarPoint,
  Instrument,
  MatchRecord,
  MetricsSnapshot,
  ScanCreatePayload,
  ScanDefinition,
  Timeframe,
  UserProfile,
} from "../types/stockscan";

const TOKEN_STORAGE_KEY = "stockscan_jwt";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      // ignore json error
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  demoLogin: () => request<{ access_token: string; user: UserProfile }>("/api/auth/demo", { method: "POST" }),
  login: (email: string, password: string) =>
    request<{ access_token: string; user: UserProfile }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string, full_name: string) =>
    request<{ access_token: string; user: UserProfile }>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, full_name }),
    }),
  me: () => request<UserProfile>("/api/auth/me"),

  listScans: () => request<ScanDefinition[]>("/api/scans"),
  createScan: (payload: ScanCreatePayload) =>
    request<ScanDefinition>("/api/scans", { method: "POST", body: JSON.stringify(payload) }),
  updateScan: (scanId: string, payload: Partial<ScanCreatePayload>) =>
    request<ScanDefinition>(`/api/scans/${scanId}`, { method: "PUT", body: JSON.stringify(payload) }),
  enableScan: (scanId: string) => request<ScanDefinition>(`/api/scans/${scanId}/enable`, { method: "POST" }),
  pauseScan: (scanId: string) => request<ScanDefinition>(`/api/scans/${scanId}/pause`, { method: "POST" }),
  duplicateScan: (scanId: string) => request<ScanDefinition>(`/api/scans/${scanId}/duplicate`, { method: "POST" }),
  deleteScan: (scanId: string) => request<{ status: string }>(`/api/scans/${scanId}`, { method: "DELETE" }),

  getScanMatches: (scanId: string, limit = 100) =>
    request<{ scan_id: string; active_matches: MatchRecord[]; history: MatchRecord[] }>(
      `/api/scans/${scanId}/matches?limit=${limit}`
    ),
  getScanAudit: (scanId: string) => request<AuditEvent[]>(`/api/scans/${scanId}/audit`),

  runBacktest: (scanId: string, payload: BacktestRequest) =>
    request<BacktestResult>(`/api/scans/${scanId}/backtest`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getInstruments: (q = "", universe?: string, limit = 100) => {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (universe) params.set("universe", universe);
    params.set("limit", String(limit));
    return request<{
      universes: string[];
      universe_counts: Record<string, number>;
      total_instruments: number;
      instruments: Instrument[];
    }>(`/api/instruments?${params.toString()}`);
  },

  getBars: (instrumentId: string, timeframe: Timeframe, limit = 120, source: "sim" | "yahoo_nse" = "sim", rangeStr = "10y") =>
    request<{
      instrument: Instrument;
      timeframe: Timeframe;
      bars: BarPoint[];
      indicators: Record<string, { status: string; value: number | null; previous_value: number | null; finality: string }>;
    }>(
      `/api/instruments/${encodeURIComponent(instrumentId)}/bars?timeframe=${timeframe}&limit=${limit}&source=${source}&range_str=${rangeStr}`
    ),

  getMetrics: () => request<MetricsSnapshot>("/api/metrics"),
  controlFeed: (action: "pause" | "resume" | "disconnect" | "reconnect" | "replay", count = 50) =>
    request<MetricsSnapshot & { action: string; enqueued?: number }>(
      `/api/feed/${action}?count=${count}`,
      { method: "POST" }
    ),
};
