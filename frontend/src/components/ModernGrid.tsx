import { useEffect, useRef } from "react";
import { formatBytes, formatCount, formatDate, percent } from "../utils/format";
import { entryIcon, entryTitle, isOpenable } from "./EntryName";
import { Icon } from "./Icon";
import type { ViewProps } from "./NcduTable";
import { Treemap } from "./Treemap";
import { Meter } from "./UsageBar";

/** Card-based presentation of the same listing (optional "modern" UI mode). */
export function ModernGrid(p: ViewProps) {
  const grid = useRef<HTMLDivElement>(null);
  useEffect(() => {
    grid.current?.querySelector<HTMLElement>(`[data-index="${p.cursor}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [p.cursor, p.rows]);

  const entries = p.rows.flatMap((r) => (r.kind === "entry" ? [r.entry] : []));

  return (
    <div className="modern">
      <section className="modern-treemap" aria-label="Usage breakdown">
        <Treemap
          items={entries}
          onOpen={(e) => {
            const idx = p.rows.findIndex((r) => r.kind === "entry" && r.entry.id === e.id);
            if (idx >= 0) {
              p.onCursor(idx);
              const row = p.rows[idx];
              if (row && e.type === "dir") p.onOpen(row);
            }
          }}
        />
      </section>
      <div className="modern-sortbar" role="toolbar" aria-label="Sort">
        {(["size", "name", "files", "mtime", "type"] as const).map((k) => (
          <button
            type="button"
            key={k}
            className={`chip ${p.sort === k ? "chip-active" : ""}`}
            onClick={() => p.onSort(k)}
            aria-pressed={p.sort === k}
          >
            {{ size: "Size", name: "Name", files: "Files", mtime: "Modified", type: "Type" }[k]}
            {p.sort === k ? (p.order === "asc" ? " ▲" : " ▼") : ""}
          </button>
        ))}
      </div>
      <div className="cards" ref={grid} role="list" aria-label="Directory contents">
        {p.rows.map((row, i) => {
          const active = i === p.cursor;
          if (row.kind === "up") {
            return (
              <button
                type="button"
                key="up"
                role="listitem"
                data-index={i}
                className={`card card-up ${active ? "active" : ""}`}
                onClick={() => p.onOpen(row)}
              >
                <span className="card-icon"><Icon name="up" /></span>
                <span className="card-name">..</span>
                <span className="muted small">Parent directory</span>
              </button>
            );
          }
          const e = row.entry;
          const pct = percent(e.total_size, p.dirTotal);
          const sel = p.selected.has(e.id);
          return (
            <div
              key={e.id}
              role="listitem"
              data-index={i}
              aria-selected={sel}
              className={`card t-${e.type} ${active ? "active" : ""} ${sel ? "selected" : ""} ${e.error ? "is-error" : ""} ${e.excluded ? "is-excluded" : ""} ${e.id === p.focusId ? "flash" : ""}`}
              onClick={() => p.onCursor(i)}
              onDoubleClick={() => p.onOpen(row)}
              title={entryTitle(e)}
            >
              <div className="card-top">
                {p.selectable && (
                  <input
                    type="checkbox"
                    aria-label={`Select ${e.name}`}
                    checked={sel}
                    disabled={e.excluded}
                    onChange={() => p.onToggleSelect(e.id)}
                    onClick={(ev) => ev.stopPropagation()}
                  />
                )}
                <span className="card-icon" aria-hidden="true">
                  <Icon name={entryIcon(e)} />
                </span>
                {isOpenable(e) ? (
                  <a
                    href="#"
                    className="card-name"
                    onClick={(ev) => {
                      ev.preventDefault();
                      p.onOpen(row);
                    }}
                  >
                    {e.name}
                  </a>
                ) : (
                  <span className="card-name">{e.name}</span>
                )}
              </div>
              {e.excluded ? (
                <div className="muted small">
                  {e.linked_root ? `Excluded · indexed by ${e.linked_root.name}` : "Excluded from scanning"}
                </div>
              ) : e.type === "link" ? (
                <div className="muted small link-target">→ {e.link_target}</div>
              ) : e.error ? (
                <div className="text-error small"><Icon name="lock" /> {e.error === "Permission denied" ? "Inaccessible" : e.error}</div>
              ) : (
                <>
                  <div className="card-size">
                    <strong>{e.pending ? "…" : formatBytes(e.total_size)}</strong>
                    <span className="muted"> · {pct.toFixed(1)}%</span>
                  </div>
                  <Meter value={pct} label={`${e.name} share of directory`} />
                </>
              )}
              <div className="card-meta muted small">
                {e.type === "dir" && !e.error && !e.excluded && <span>{formatCount(e.file_count)} files</span>}
                <span>{formatDate(e.mtime)}</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
