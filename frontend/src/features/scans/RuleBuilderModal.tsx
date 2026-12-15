import { useState } from "react";
import { Plus, Trash2, X } from "lucide-react";
import type {
  EvaluationMode,
  ExpressionNode,
  IndicatorOperand,
  Operand,
  ScanCreatePayload,
  ScanDefinition,
  Timeframe,
} from "../../types/stockscan";

interface RuleBuilderModalProps {
  universes: string[];
  universeCounts: Record<string, number>;
  editingScan: ScanDefinition | null;
  onClose: () => void;
  onSave: (payload: ScanCreatePayload, scanId?: string) => Promise<void>;
}

const INDICATORS = [
  "RSI",
  "EMA",
  "SMA",
  "HMA",
  "MACD",
  "MACD_SIGNAL",
  "MACD_HIST",
  "ATR",
  "REL_VOL",
  "CLOSE",
  "OPEN",
  "HIGH",
  "LOW",
  "VOLUME",
];

const NO_PERIOD_INDICATORS = new Set(["CLOSE", "OPEN", "HIGH", "LOW", "VOLUME", "LTP"]);

function defaultBinaryRule(): ExpressionNode {
  return {
    op: "GT",
    left: { indicator: "RSI", period: 14 },
    right: { constant: 55 },
  };
}

function defaultOperand(isConstant: boolean): Operand {
  return isConstant ? { constant: 50 } : { indicator: "EMA", period: 21 };
}

function OperandEditor({
  operand,
  onChange,
  allowConstant = true,
}: {
  operand: Operand;
  onChange: (next: Operand) => void;
  allowConstant?: boolean;
}) {
  const isConst = "constant" in operand;

  return (
    <div className="operand-editor">
      {allowConstant && (
        <select
          value={isConst ? "constant" : "indicator"}
          onChange={(e) => onChange(defaultOperand(e.target.value === "constant"))}
        >
          <option value="indicator">Indicator</option>
          <option value="constant">Constant</option>
        </select>
      )}
      {isConst ? (
        <input
          type="number"
          step="any"
          value={operand.constant}
          onChange={(e) => onChange({ constant: Number(e.target.value) || 0 })}
          className="num-input"
        />
      ) : (
        <>
          <select
            value={operand.indicator}
            onChange={(e) =>
              onChange({
                indicator: e.target.value,
                period: operand.period ?? 14,
                fast_period: operand.fast_period ?? 12,
                slow_period: operand.slow_period ?? 26,
                signal_period: operand.signal_period ?? 9,
                timeframe: operand.timeframe,
              })
            }
          >
            {INDICATORS.map((ind) => (
              <option key={ind} value={ind}>
                {ind}
              </option>
            ))}
          </select>
          <select
            title="Optional timeframe override (e.g., Weekly RSI inside Daily scan)"
            value={operand.timeframe ?? ""}
            onChange={(e) =>
              onChange({
                ...operand,
                timeframe: e.target.value ? (e.target.value as Timeframe) : undefined,
              })
            }
          >
            <option value="">Scan TF</option>
            <option value="1m">1m</option>
            <option value="5m">5m</option>
            <option value="15m">15m</option>
            <option value="1d">1d</option>
            <option value="1w">1w</option>
            <option value="1mo">1mo</option>
          </select>
          {operand.indicator.startsWith("MACD") ? (
            <div className="macd-params">
              <input
                type="number"
                min={1}
                max={200}
                title="Fast period"
                value={operand.fast_period ?? 12}
                onChange={(e) => onChange({ ...operand, fast_period: Math.max(1, Number(e.target.value) || 12) })}
                className="num-input sm"
              />
              <input
                type="number"
                min={2}
                max={200}
                title="Slow period"
                value={operand.slow_period ?? 26}
                onChange={(e) => onChange({ ...operand, slow_period: Math.max(2, Number(e.target.value) || 26) })}
                className="num-input sm"
              />
              <input
                type="number"
                min={1}
                max={200}
                title="Signal period"
                value={operand.signal_period ?? 9}
                onChange={(e) => onChange({ ...operand, signal_period: Math.max(1, Number(e.target.value) || 9) })}
                className="num-input sm"
              />
            </div>
          ) : (
            !NO_PERIOD_INDICATORS.has(operand.indicator) && (
              <input
                type="number"
                min={1}
                max={200}
                title="Period"
                value={operand.period ?? 14}
                onChange={(e) => onChange({ ...operand, period: Math.max(1, Number(e.target.value) || 14) })}
                className="num-input sm"
              />
            )
          )}
        </>
      )}
    </div>
  );
}

function NodeEditor({
  node,
  onChange,
  onRemove,
  depth = 0,
}: {
  node: ExpressionNode;
  onChange: (next: ExpressionNode) => void;
  onRemove?: () => void;
  depth?: number;
}) {
  if (node.op === "AND" || node.op === "OR") {
    return (
      <div className={`ast-group depth-${depth % 2}`}>
        <div className="ast-group-head">
          <div className="row-gap">
            <select
              value={node.op}
              onChange={(e) => onChange({ ...node, op: e.target.value as "AND" | "OR" })}
            >
              <option value="AND">ALL (AND)</option>
              <option value="OR">ANY (OR)</option>
            </select>
            <button
              type="button"
              className="btn btn-xs"
              onClick={() => onChange({ ...node, children: [...node.children, defaultBinaryRule()] })}
            >
              <Plus size={12} /> Condition
            </button>
            {depth < 3 && (
              <button
                type="button"
                className="btn btn-xs"
                onClick={() =>
                  onChange({
                    ...node,
                    children: [...node.children, { op: "OR", children: [defaultBinaryRule()] }],
                  })
                }
              >
                <Plus size={12} /> Sub-group
              </button>
            )}
          </div>
          {onRemove && (
            <button type="button" className="icon-btn danger" onClick={onRemove}>
              <Trash2 size={13} />
            </button>
          )}
        </div>
        <div className="ast-children">
          {node.children.map((child, idx) => (
            <NodeEditor
              key={idx}
              node={child}
              depth={depth + 1}
              onChange={(updated) => {
                const next = [...node.children];
                next[idx] = updated;
                onChange({ ...node, children: next });
              }}
              onRemove={
                node.children.length > 1
                  ? () =>
                      onChange({
                        ...node,
                        children: node.children.filter((_, i) => i !== idx),
                      })
                  : undefined
              }
            />
          ))}
        </div>
      </div>
    );
  }

  if (node.op === "NOT") {
    return (
      <div className="ast-leaf">
        <span className="not-tag">NOT</span>
        <NodeEditor
          node={node.child}
          depth={depth + 1}
          onChange={(updated) => onChange({ op: "NOT", child: updated })}
        />
        {onRemove && (
          <button type="button" className="icon-btn danger" onClick={onRemove}>
            <Trash2 size={13} />
          </button>
        )}
      </div>
    );
  }

  const switchRuleKind = (op: string) => {
    if (op === "BETWEEN") {
      onChange({ op: "BETWEEN", operand: { indicator: "RSI", period: 14 }, low: 40, high: 65 });
    } else if (op === "PCT_CHANGE") {
      onChange({
        op: "PCT_CHANGE",
        operand: { indicator: "CLOSE" },
        lookback: 3,
        comparator: "GT",
        threshold: 0.5,
      });
    } else if (op === "RISING" || op === "FALLING") {
      onChange({ op, operand: { indicator: "CLOSE" }, bars: 3 });
    } else {
      const left: Operand = "left" in node ? node.left : { indicator: "RSI", period: 14 };
      const right: Operand = "right" in node ? node.right : { constant: 50 };
      onChange({
        op: op as "GT" | "GTE" | "LT" | "LTE" | "EQ" | "NE" | "CROSS_ABOVE" | "CROSS_BELOW",
        left,
        right,
      });
    }
  };

  if (node.op === "BETWEEN") {
    return (
      <div className="ast-leaf">
        <OperandEditor operand={node.operand} onChange={(operand) => onChange({ ...node, operand })} />
        <select value={node.op} onChange={(e) => switchRuleKind(e.target.value)}>
          <option value="GT">&gt;</option>
          <option value="GTE">&gt;=</option>
          <option value="LT">&lt;</option>
          <option value="LTE">&lt;=</option>
          <option value="CROSS_ABOVE">CROSS ABOVE</option>
          <option value="CROSS_BELOW">CROSS BELOW</option>
          <option value="BETWEEN">BETWEEN</option>
          <option value="PCT_CHANGE">PCT CHANGE</option>
          <option value="RISING">RISING</option>
          <option value="FALLING">FALLING</option>
        </select>
        <input
          type="number"
          step="any"
          value={node.low}
          onChange={(e) => onChange({ ...node, low: Number(e.target.value) || 0 })}
          className="num-input sm"
        />
        <span className="muted-xs">to</span>
        <input
          type="number"
          step="any"
          value={node.high}
          onChange={(e) => onChange({ ...node, high: Number(e.target.value) || 0 })}
          className="num-input sm"
        />
        {onRemove && (
          <button type="button" className="icon-btn danger" onClick={onRemove}>
            <Trash2 size={13} />
          </button>
        )}
      </div>
    );
  }

  if (node.op === "PCT_CHANGE") {
    return (
      <div className="ast-leaf">
        <OperandEditor
          operand={node.operand}
          allowConstant={false}
          onChange={(op) => onChange({ ...node, operand: op as IndicatorOperand })}
        />
        <select value={node.op} onChange={(e) => switchRuleKind(e.target.value)}>
          <option value="GT">&gt;</option>
          <option value="CROSS_ABOVE">CROSS ABOVE</option>
          <option value="CROSS_BELOW">CROSS BELOW</option>
          <option value="BETWEEN">BETWEEN</option>
          <option value="PCT_CHANGE">PCT CHANGE</option>
          <option value="RISING">RISING</option>
          <option value="FALLING">FALLING</option>
        </select>
        <span className="muted-xs">over</span>
        <input
          type="number"
          min={1}
          max={30}
          value={node.lookback}
          onChange={(e) => onChange({ ...node, lookback: Math.max(1, Number(e.target.value) || 1) })}
          className="num-input sm"
        />
        <span className="muted-xs">bars &gt;</span>
        <input
          type="number"
          step="any"
          value={node.threshold}
          onChange={(e) => onChange({ ...node, threshold: Number(e.target.value) || 0 })}
          className="num-input sm"
        />
        <span className="muted-xs">%</span>
        {onRemove && (
          <button type="button" className="icon-btn danger" onClick={onRemove}>
            <Trash2 size={13} />
          </button>
        )}
      </div>
    );
  }

  if (node.op === "RISING" || node.op === "FALLING") {
    return (
      <div className="ast-leaf">
        <OperandEditor
          operand={node.operand}
          allowConstant={false}
          onChange={(op) => onChange({ ...node, operand: op as IndicatorOperand })}
        />
        <select value={node.op} onChange={(e) => switchRuleKind(e.target.value)}>
          <option value="GT">&gt;</option>
          <option value="CROSS_ABOVE">CROSS ABOVE</option>
          <option value="CROSS_BELOW">CROSS BELOW</option>
          <option value="BETWEEN">BETWEEN</option>
          <option value="PCT_CHANGE">PCT CHANGE</option>
          <option value="RISING">RISING</option>
          <option value="FALLING">FALLING</option>
        </select>
        <span className="muted-xs">for</span>
        <input
          type="number"
          min={2}
          max={20}
          value={node.bars}
          onChange={(e) => onChange({ ...node, bars: Math.max(2, Number(e.target.value) || 2) })}
          className="num-input sm"
        />
        <span className="muted-xs">bars</span>
        {onRemove && (
          <button type="button" className="icon-btn danger" onClick={onRemove}>
            <Trash2 size={13} />
          </button>
        )}
      </div>
    );
  }

  if (!("left" in node)) {
    return null;
  }

  return (
    <div className="ast-leaf">
      <OperandEditor
        operand={node.left}
        onChange={(left) => onChange({ ...node, left })}
      />
      <select value={node.op} onChange={(e) => switchRuleKind(e.target.value)}>
        <option value="GT">&gt;</option>
        <option value="GTE">&gt;=</option>
        <option value="LT">&lt;</option>
        <option value="LTE">&lt;=</option>
        <option value="EQ">==</option>
        <option value="NE">!=</option>
        <option value="CROSS_ABOVE">CROSS ABOVE</option>
        <option value="CROSS_BELOW">CROSS BELOW</option>
        <option value="BETWEEN">BETWEEN</option>
        <option value="PCT_CHANGE">PCT CHANGE</option>
        <option value="RISING">RISING</option>
        <option value="FALLING">FALLING</option>
      </select>
      <OperandEditor
        operand={node.right}
        onChange={(right) => onChange({ ...node, right })}
      />
      {onRemove && (
        <button type="button" className="icon-btn danger" onClick={onRemove}>
          <Trash2 size={13} />
        </button>
      )}
    </div>
  );
}

const UNIVERSE_ORDER = ["NSE_ALL_EQ", "NIFTY_50", "NSE_ALL_LISTED", "NSE_CASH_LIQUID", "BANKING_IT"];

export function RuleBuilderModal({ universes, universeCounts, editingScan, onClose, onSave }: RuleBuilderModalProps) {
  const orderedUniverses = [...universes].sort((a, b) => {
    const ia = UNIVERSE_ORDER.indexOf(a);
    const ib = UNIVERSE_ORDER.indexOf(b);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
  const [name, setName] = useState(editingScan?.name ?? "New Intraday Scan");
  const [description, setDescription] = useState(editingScan?.description ?? "");
  const [universe, setUniverse] = useState(
    editingScan?.universe ?? (orderedUniverses.includes("NSE_ALL_EQ") ? "NSE_ALL_EQ" : orderedUniverses[0] ?? "NSE_ALL_EQ")
  );
  const [timeframe, setTimeframe] = useState<Timeframe>(editingScan?.timeframe ?? "1m");
  const [evaluation, setEvaluation] = useState<EvaluationMode>(editingScan?.evaluation ?? "intrabar");
  const [expression, setExpression] = useState<ExpressionNode>(
    editingScan?.expression ?? {
      op: "AND",
      children: [defaultBinaryRule()],
    }
  );
  const [showJson, setShowJson] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onSave(
        {
          name,
          description,
          universe,
          timeframe,
          evaluation,
          expression,
          enabled: true,
        },
        editingScan?.scan_id
      );
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save scan");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop">
      <div className="modal-card">
        <div className="modal-head">
          <h3>{editingScan ? `Edit Scan (v${editingScan.version} -> v${editingScan.version + 1})` : "Create New Scan"}</h3>
          <button className="icon-btn" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="modal-body">
          {error && <div className="error-banner">{error}</div>}

          <div className="form-grid">
            <label>
              <span>Scan Name</span>
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label>
              <span>Universe</span>
              <select value={universe} onChange={(e) => setUniverse(e.target.value)}>
                {orderedUniverses.map((u) => (
                  <option key={u} value={u}>
                    {u} {universeCounts[u] ? `(${universeCounts[u].toLocaleString("en-IN")} stocks)` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>Timeframe</span>
              <select value={timeframe} onChange={(e) => setTimeframe(e.target.value as Timeframe)}>
                <option value="1m">1m</option>
                <option value="5m">5m</option>
                <option value="15m">15m</option>
                <option value="1d">1d</option>
                <option value="1w">1w</option>
                <option value="1mo">1mo (Monthly)</option>
              </select>
            </label>
            <label>
              <span>Evaluation Mode</span>
              <select value={evaluation} onChange={(e) => setEvaluation(e.target.value as EvaluationMode)}>
                <option value="intrabar">Intrabar (Provisional Tick)</option>
                <option value="candle_close">Candle Close (Confirmed)</option>
              </select>
            </label>
          </div>

          <label className="full-width">
            <span>Description</span>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Explain what setup this rule screens for..."
            />
          </label>

          <div className="builder-section">
            <div className="builder-section-head">
              <span>Rule AST Builder</span>
              <button type="button" className="btn btn-xs" onClick={() => setShowJson((s) => !s)}>
                {showJson ? "Hide AST JSON" : "Inspect AST JSON"}
              </button>
            </div>
            <NodeEditor node={expression} onChange={setExpression} />
            {showJson && <pre className="ast-json">{JSON.stringify(expression, null, 2)}</pre>}
          </div>

          <div className="modal-foot">
            <button type="button" className="btn" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Saving..." : editingScan ? "Save New Version" : "Create & Activate Scan"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
