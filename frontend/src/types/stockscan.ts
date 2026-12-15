export type Timeframe = "1m" | "5m" | "15m" | "1d" | "1w" | "1mo";
export type EvaluationMode = "intrabar" | "candle_close";
export type ScanStatus = "DISABLED" | "STARTING" | "ACTIVE" | "PAUSED" | "STALE" | "ERROR" | "DELETED";
export type MatchState = "ENTERED" | "STILL_MATCHING" | "EXITED" | "RE-ENTERED" | "INVALIDATED";

export type IndicatorOperand = {
  indicator: string;
  period?: number;
  fast_period?: number;
  slow_period?: number;
  signal_period?: number;
  timeframe?: Timeframe;
};

export type ConstantOperand = {
  constant: number;
};

export type Operand = IndicatorOperand | ConstantOperand;

export type ExpressionNode =
  | { op: "AND" | "OR"; children: ExpressionNode[] }
  | { op: "NOT"; child: ExpressionNode }
  | {
      op: "GT" | "GTE" | "LT" | "LTE" | "EQ" | "NE" | "CROSS_ABOVE" | "CROSS_BELOW";
      left: Operand;
      right: Operand;
    }
  | { op: "BETWEEN"; operand: Operand; low: number; high: number }
  | {
      op: "PCT_CHANGE";
      operand: IndicatorOperand;
      lookback: number;
      comparator: "GT" | "GTE" | "LT" | "LTE";
      threshold: number;
    }
  | { op: "RISING" | "FALLING"; operand: IndicatorOperand; bars: number };

export interface ScanDefinition {
  scan_id: string;
  user_id: string;
  name: string;
  description: string;
  version: number;
  status: ScanStatus;
  universe: string;
  timeframe: Timeframe;
  evaluation: EvaluationMode;
  expression: ExpressionNode;
  last_error: string | null;
  last_evaluated_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScanCreatePayload {
  name: string;
  description: string;
  universe: string;
  timeframe: Timeframe;
  evaluation: EvaluationMode;
  expression: ExpressionNode;
  enabled: boolean;
}

export interface MatchRecord {
  scan_id: string;
  scan_version: number;
  user_id: string;
  instrument_id: string;
  symbol: string;
  timeframe: Timeframe;
  state: MatchState;
  event_key: string;
  idempotency_key: string;
  ltp: number;
  volume: number;
  indicator_values: Record<string, number>;
  reason: string;
  evaluation_mode: EvaluationMode;
  finality: string;
  vendor_timestamp: string;
  observed_at: string;
  sequence: number | null;
}

export interface Instrument {
  instrument_id: string;
  exchange: string;
  symbol: string;
  name: string;
  token: number;
  series: string;
  sector: string;
  reference_price: string;
  universes: string[];
}

export interface BarPoint {
  time: number;
  start_time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  finality: string;
}

export interface LatencyStats {
  p50: number;
  p95: number;
  p99: number;
  samples: number;
}

export interface MetricsSnapshot {
  feed_receive_rate: number;
  feed_connected: boolean;
  feed_paused: boolean;
  feed_disconnects: number;
  sequence_gap_count: number;
  duplicate_events_dropped: number;
  late_events_ignored: number;
  total_events_processed: number;
  queue_depth: number;
  consumer_lag_ms: number;
  event_processing_ms: LatencyStats;
  scan_eval_ms: LatencyStats;
  feed_to_result_ms: LatencyStats;
  websocket_clients: number;
  websocket_drops: number;
  stale_instrument_count: number;
  match_duplicate_count: number;
  last_event_at: string | null;
}

export interface UserProfile {
  user_id: string;
  email: string;
  full_name: string;
}

export interface AuditEvent {
  id: string;
  actor: string;
  action: string;
  resource: string;
  timestamp: string;
  metadata: Record<string, unknown>;
}

export interface BacktestRequest {
  instrument_id: string | null;
  timeframe: Timeframe;
  data_source: "yahoo_nse" | "simulated" | "csv";
  range_str: string;
  fill_timing: "next_bar_open" | "bar_close";
  initial_capital: number;
  commission_pct: number;
  slippage_ticks: number;
  stop_loss_pct: number | null;
  take_profit_pct: number | null;
  max_hold_bars: number | null;
  exit_on_signal_loss: boolean;
  max_positions: number;
  csv_content?: string;
}

export interface BacktestTrade {
  symbol: string;
  instrument_id: string;
  entry_time: string;
  entry_bar_time: number;
  entry_price: number;
  exit_time: string;
  exit_bar_time: number;
  exit_price: number;
  qty: number;
  pnl: number;
  pnl_pct: number;
  commission: number;
  bars_held: number;
  exit_reason: string;
  entry_reason: string;
}

export interface EquityPoint {
  time: number;
  timestamp: string;
  equity: number;
  benchmark_equity: number;
  drawdown_pct: number;
}

export interface BacktestSummary {
  initial_capital: number;
  final_equity: number;
  net_profit: number;
  net_profit_pct: number;
  cagr_pct: number;
  benchmark_return_pct: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  profit_factor: number | null;
  avg_trade_pct: number;
  avg_win_pct: number;
  avg_loss_pct: number;
  max_drawdown: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  sortino_ratio: number;
  annualized_volatility_pct: number;
  total_commission_paid: number;
  exposure_pct: number;
}

export interface BacktestResult {
  scan_id: string;
  scan_name: string;
  scan_version: number;
  timeframe: Timeframe;
  data_source: string;
  range_str: string;
  fill_timing: string;
  symbols_tested: string[];
  bars_evaluated: number;
  summary: BacktestSummary;
  equity_curve: EquityPoint[];
  trades: BacktestTrade[];
  bars: Array<{ time: number; open: number; high: number; low: number; close: number; volume: number }>;
  assumptions: string[];
}
