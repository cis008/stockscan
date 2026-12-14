import { Copy, Pause, Play, Plus, Trash2, Edit3 } from "lucide-react";
import type { MatchRecord, ScanDefinition } from "../../types/stockscan";

interface ScanSidebarProps {
  scans: ScanDefinition[];
  selectedScanId: string | null;
  matchesByScan: Record<string, Record<string, MatchRecord>>;
  onSelect: (scanId: string) => void;
  onCreateNew: () => void;
  onEdit: (scan: ScanDefinition) => void;
  onToggleStatus: (scan: ScanDefinition) => void;
  onDuplicate: (scanId: string) => void;
  onDelete: (scanId: string) => void;
}

export function ScanSidebar({
  scans,
  selectedScanId,
  matchesByScan,
  onSelect,
  onCreateNew,
  onEdit,
  onToggleStatus,
  onDuplicate,
  onDelete,
}: ScanSidebarProps) {
  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div>
          <h2>Scans</h2>
          <span className="muted-xs">{scans.length} saved definitions</span>
        </div>
        <button className="btn btn-primary btn-sm" onClick={onCreateNew}>
          <Plus size={14} /> New Scan
        </button>
      </div>

      <div className="scan-list">
        {scans.map((scan) => {
          const activeCount = Object.keys(matchesByScan[scan.scan_id] || {}).length;
          const isSelected = scan.scan_id === selectedScanId;
          return (
            <div
              key={scan.scan_id}
              className={`scan-card ${isSelected ? "selected" : ""}`}
              onClick={() => onSelect(scan.scan_id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") onSelect(scan.scan_id);
              }}
            >
              <div className="scan-card-top">
                <span className="scan-name">{scan.name}</span>
                <span className={`badge badge-${scan.status.toLowerCase()}`}>{scan.status}</span>
              </div>

              <div className="scan-meta">
                <span>{scan.timeframe}</span>
                <span>•</span>
                <span>{scan.evaluation}</span>
                <span>•</span>
                <span>v{scan.version}</span>
                <span className="match-pill">{activeCount} matches</span>
              </div>

              <div className="scan-actions" onClick={(e) => e.stopPropagation()}>
                <button
                  className="icon-btn"
                  title={scan.status === "ACTIVE" ? "Pause scan" : "Enable scan"}
                  onClick={() => onToggleStatus(scan)}
                >
                  {scan.status === "ACTIVE" ? <Pause size={13} /> : <Play size={13} />}
                </button>
                <button className="icon-btn" title="Edit rule" onClick={() => onEdit(scan)}>
                  <Edit3 size={13} />
                </button>
                <button className="icon-btn" title="Duplicate scan" onClick={() => onDuplicate(scan.scan_id)}>
                  <Copy size={13} />
                </button>
                <button className="icon-btn danger" title="Delete scan" onClick={() => onDelete(scan.scan_id)}>
                  <Trash2 size={13} />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </aside>
  );
}
