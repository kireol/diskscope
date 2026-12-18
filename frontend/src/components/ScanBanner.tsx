import { api } from "../api/client";
import { actions } from "../stores/appStore";
import type { Root } from "../types/api";
import { formatBytes, formatCount, formatDuration } from "../utils/format";
import { CopyButton } from "./CopyButton";

function ProgressBar({ pct }: { pct: number | null }) {
  if (pct === null) {
    return <div className="progress indeterminate" role="progressbar" aria-label="Scan progress" />;
  }
  return (
    <div
      className="progress"
      role="progressbar"
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div className="progress-fill" style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Scan progress / status for the selected root. Browsing keeps working underneath. */
export function ScanBanner({ root }: { root: Root }) {
  const { scan } = root;
  if (scan.state === "queued") {
    return (
      <div className="banner banner-info" role="status">
        {scan.trigger === "folder" ? "Folder rescan queued…" : `Scan queued for ${root.name}…`}
      </div>
    );
  }
  if (scan.state === "scanning") {
    const p = scan.progress;
    const initial = !root.indexed;
    return (
      <div className="banner banner-info scan-banner" role="status" aria-live="polite">
        <div className="scan-head">
          <strong>
            {initial
              ? "Initial scan in progress"
              : scan.trigger === "folder"
                ? "Rescanning folder…"
                : "Scanning…"}
          </strong>
          {p?.percent !== null && p?.percent !== undefined && (
            <span className="scan-pct">{p.percent.toFixed(0)}%</span>
          )}
          <button
            type="button"
            className="btn btn-small"
            onClick={() => api.cancelScan(root.id).catch(actions.error)}
            title="Cancel this scan (data already indexed is kept)"
          >
            Cancel
          </button>
        </div>
        <ProgressBar pct={p?.percent ?? null} />
        {p && (
          <div className="scan-stats">
            <span>Files scanned: {formatCount(p.files)}</span>
            <span>Directories scanned: {formatCount(p.dirs)}</span>
            <span>{formatBytes(p.bytes)}</span>
            {p.errors > 0 && <span className="text-warn">Errors: {formatCount(p.errors)}</span>}
            <span>{formatDuration(p.elapsed)}</span>
          </div>
        )}
        {p && (
          <div className="scan-path" title={p.current_path}>
            <CopyButton text={p.current_path} /> Current path: {p.current_path}
          </div>
        )}
      </div>
    );
  }
  if (root.scan_status === "error") {
    return (
      <div className="banner banner-error" role="alert">
        Last scan failed: {root.scan_error ?? "unknown error"}
        {root.indexed ? " — showing cached data." : ""}
      </div>
    );
  }
  if (!root.indexed && root.scan_status !== "complete" && root.scan_status !== "partial") {
    return (
      <div className="banner banner-info" role="status">
        This root has not been scanned yet.
      </div>
    );
  }
  return null;
}
