import { useEffect, useState } from "react";
import type { Root } from "../types/api";
import { formatAgo, formatDateTime, formatIn } from "../utils/format";

/** Re-render every ``ms`` so relative times ("5 min ago") stay current. */
function useTicker(ms: number): void {
  const [, setTick] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setTick((t) => t + 1), ms);
    return () => window.clearInterval(id);
  }, [ms]);
}

/** "Last scan: 25 min ago · Next scan: in 35 min" for the selected root. */
export function ScanTimes({ root }: { root: Root }) {
  useTicker(30_000);
  const { state } = root.scan;
  let next: React.ReactNode;
  if (state === "scanning") next = "scanning now";
  else if (state === "queued") next = "queued";
  else if (root.next_scan_at === null) next = <span className="muted">automatic scans off</span>;
  else next = <span title={formatDateTime(root.next_scan_at)}>{formatIn(root.next_scan_at)}</span>;
  return (
    <div className="scan-times small" aria-label="Scan schedule">
      <span>
        Last scan:{" "}
        <span title={formatDateTime(root.last_scan_completed)}>{formatAgo(root.last_scan_completed)}</span>
      </span>
      <span aria-hidden="true"> · </span>
      <span>Next scan: {next}</span>
    </div>
  );
}
