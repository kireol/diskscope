import type { DiskUsage } from "../types/api";
import { formatBytes, percent } from "../utils/format";

export function Meter({ value, label, tone = "accent" }: { value: number; label?: string; tone?: string }) {
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div
      className={`meter meter-${tone}`}
      role="meter"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
      aria-label={label}
    >
      <div className="meter-fill" style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Capacity of the filesystem holding a root (statvfs). */
export function UsageBar({ usage, indexed }: { usage: DiskUsage | null; indexed: number }) {
  if (!usage) {
    return (
      <div className="usage">
        <span className="muted">Indexed {formatBytes(indexed)} · capacity unavailable</span>
      </div>
    );
  }
  const pct = percent(usage.used, usage.total);
  const tone = pct > 95 ? "danger" : pct > 85 ? "warn" : "accent";
  return (
    <div className="usage" title={`Free: ${formatBytes(usage.free)}`}>
      <span className="usage-text">
        Used <strong>{formatBytes(usage.used)}</strong> / {formatBytes(usage.total)}
        <span className="muted"> · {formatBytes(usage.free)} free · indexed {formatBytes(indexed)}</span>
      </span>
      <Meter value={pct} tone={tone} label={`Disk usage ${pct.toFixed(0)}%`} />
    </div>
  );
}
