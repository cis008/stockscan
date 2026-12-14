import { useEffect, useRef, useState } from "react";
import type { MatchRecord } from "../types/stockscan";

export interface StreamHeartbeat {
  server_time: string;
  stream_lag_ms: number;
  feed_connected: boolean;
  feed_paused: boolean;
  stale_instrument_count: number;
  feed_receive_rate: number;
}

export interface StreamState {
  connected: boolean;
  stale: boolean;
  lastHeartbeat: StreamHeartbeat | null;
  matchesByScan: Record<string, Record<string, MatchRecord>>;
  recentEvents: Array<{ id: string; type: string; scan_id: string; symbol?: string; time: string; detail: string }>;
}

export function useScanStream(token: string | null, scanIds: string[]) {
  const [connected, setConnected] = useState(false);
  const [stale, setStale] = useState(false);
  const [lastHeartbeat, setLastHeartbeat] = useState<StreamHeartbeat | null>(null);
  const [matchesByScan, setMatchesByScan] = useState<Record<string, Record<string, MatchRecord>>>({});
  const [recentEvents, setRecentEvents] = useState<StreamState["recentEvents"]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const seqRef = useRef<number>(0);
  const scanIdsRef = useRef<string[]>(scanIds);
  scanIdsRef.current = scanIds;

  useEffect(() => {
    if (!token) {
      setConnected(false);
      return;
    }

    let cancelled = false;
    let attempt = 0;
    let reconnectTimer: number | null = null;

    const connect = () => {
      if (cancelled) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const wsUrl = `${proto}://${window.location.host}/ws?token=${encodeURIComponent(token)}`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        attempt = 0;
        setConnected(true);
        setStale(false);
        ws.send(
          JSON.stringify({
            type: "subscribe",
            scan_ids: scanIdsRef.current,
            since_seq: seqRef.current > 0 ? seqRef.current : undefined,
          })
        );
      };

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (typeof msg.seq === "number" && msg.seq > seqRef.current) {
            seqRef.current = msg.seq;
          }

          if (msg.type === "heartbeat") {
            setLastHeartbeat(msg as StreamHeartbeat);
            setStale(!msg.feed_connected || msg.stale_instrument_count > 0);
            return;
          }

          if (msg.type === "snapshot") {
            const sid = msg.scan_id as string;
            const nextMap: Record<string, MatchRecord> = {};
            for (const m of (msg.matches || []) as MatchRecord[]) {
              nextMap[m.instrument_id] = m;
            }
            setMatchesByScan((prev) => ({ ...prev, [sid]: nextMap }));
            return;
          }

          if (msg.type === "match_entered" || msg.type === "match_updated" || msg.type === "match_exited") {
            const m = msg.match as MatchRecord;
            if (!m) return;
            setMatchesByScan((prev) => {
              const scanMap = { ...(prev[m.scan_id] || {}) };
              if (msg.type === "match_exited") {
                delete scanMap[m.instrument_id];
              } else {
                scanMap[m.instrument_id] = m;
              }
              return { ...prev, [m.scan_id]: scanMap };
            });

            if (msg.type !== "match_updated") {
              setRecentEvents((prev) => [
                {
                  id: `${m.idempotency_key}-${Date.now()}`,
                  type: msg.type,
                  scan_id: m.scan_id,
                  symbol: m.symbol,
                  time: m.observed_at,
                  detail: `${m.symbol} ${m.state} @ ₹${m.ltp.toFixed(2)}`,
                },
                ...prev.slice(0, 49),
              ]);
            }
          }
        } catch {
          // ignore malformed messages
        }
      };

      ws.onclose = () => {
        setConnected(false);
        setStale(true);
        if (cancelled) return;
        // Exponential backoff + random jitter (Study Guide Section 9.3)
        const base = Math.min(10000, 500 * Math.pow(2, attempt));
        const jitter = Math.random() * 400;
        attempt += 1;
        reconnectTimer = window.setTimeout(connect, base + jitter);
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connect();

    return () => {
      cancelled = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [token]);

  // Re-subscribe when scan list changes while connected
  const scanKey = scanIds.join(",");
  useEffect(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "subscribe", scan_ids: scanIds }));
    }
  }, [scanKey, scanIds]);

  return { connected, stale, lastHeartbeat, matchesByScan, recentEvents };
}
