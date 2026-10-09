import { useState } from "react";
import { api } from "../api/client";
import { actions, useApp } from "../stores/appStore";
import { formatBytes, percent } from "../utils/format";
import { Meter } from "./UsageBar";

/** Progress of copy/move jobs (bottom-right). */
export function JobsPanel() {
  const jobs = useApp((s) => s.jobs);
  const [open, setOpen] = useState(true);
  const recent = jobs.filter((j) => !j.finished_at || Date.now() / 1000 - j.finished_at < 60);
  if (recent.length === 0) return null;
  const active = recent.filter((j) => j.status === "running" || j.status === "queued").length;
  return (
    <aside className="jobs-panel" aria-label="File operations">
      <button type="button" className="jobs-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        {active ? `${active} operation${active === 1 ? "" : "s"} running` : "Operations"} {open ? "▾" : "▴"}
      </button>
      {open && (
        <ul>
          {recent.map((j) => (
            <li key={j.id} className={`job job-${j.status}`}>
              <div className="job-line">
                <span className="job-desc">{j.description}</span>
                <span className="job-status">{j.status}</span>
                {(j.status === "running" || j.status === "queued") && (
                  <button type="button" className="btn btn-small" onClick={() => api.cancelJob(j.id).catch(actions.error)}>
                    Cancel
                  </button>
                )}
              </div>
              {j.status === "running" && (
                <>
                  <Meter value={percent(j.bytes_done, j.bytes_total)} label="Operation progress" />
                  <div className="muted small">
                    {formatBytes(j.bytes_done)} / {formatBytes(j.bytes_total)}
                  </div>
                </>
              )}
              {j.error && <div className="text-error small">{j.error}</div>}
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
