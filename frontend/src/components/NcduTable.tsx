import { useEffect, useRef } from "react";
import type { Entry, SortKey, SortOrder } from "../types/api";
import { formatBytes, formatCount, formatDate, percent } from "../utils/format";
import { EntryName, isOpenable } from "./EntryName";
import { Icon } from "./Icon";

export type Row = { kind: "up"; id: number } | { kind: "entry"; entry: Entry };

export interface ViewProps {
  rows: Row[];
  dirTotal: number;
  cursor: number;
  selected: Set<number>;
  focusId: number | null;
  sort: SortKey;
  order: SortOrder;
  selectable: boolean;
  onSort: (key: SortKey) => void;
  onCursor: (index: number) => void;
  onOpen: (row: Row) => void;
  onToggleSelect: (id: number) => void;
}

function SortHeader({ label, k, sort, order, onSort, className }: {
  label: string; k: SortKey; sort: SortKey; order: SortOrder; onSort: (k: SortKey) => void; className?: string;
}) {
  const active = sort === k;
  return (
    <th className={className} aria-sort={active ? (order === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" className={`th-btn ${active ? "active" : ""}`} onClick={() => onSort(k)}>
        {label}
        {active ? (order === "asc" ? " ▲" : " ▼") : ""}
      </button>
    </th>
  );
}

function Bar({ pct }: { pct: number }) {
  // ncdu-style [######    ] bar plus numeric percentage
  const filled = Math.round(pct / 10);
  return (
    <span className="pct-cell" title={`${pct.toFixed(1)}% of this directory`}>
      <span className="pct-bar" aria-hidden="true">
        <span className="pct-bar-fill" style={{ width: `${pct}%` }} />
      </span>
      <span className="pct-text">{pct >= 10 ? pct.toFixed(0) : pct.toFixed(1)}%</span>
      <span className="sr-only">{"#".repeat(filled)}</span>
    </span>
  );
}

/** Dense ncdu-inspired listing. */
export function NcduTable(p: ViewProps) {
  const body = useRef<HTMLTableSectionElement>(null);
  useEffect(() => {
    const el = body.current?.querySelector<HTMLElement>(`[data-index="${p.cursor}"]`);
    el?.scrollIntoView?.({ block: "nearest" });
  }, [p.cursor, p.rows]);

  return (
    <div className="table-wrap">
      <table className="ncdu" aria-label="Directory contents">
        <thead>
          <tr>
            {p.selectable && <th className="c-sel" aria-label="Select" />}
            <SortHeader label="Name" k="name" {...p} className="c-name" />
            <SortHeader label="Size" k="size" {...p} className="c-size" />
            <SortHeader label="%" k="size" {...p} className="c-pct" />
            <SortHeader label="Files" k="files" {...p} className="c-files" />
            <SortHeader label="Modified" k="mtime" {...p} className="c-mtime" />
          </tr>
        </thead>
        <tbody ref={body}>
          {p.rows.map((row, i) => {
            const active = i === p.cursor;
            if (row.kind === "up") {
              return (
                <tr
                  key="up"
                  data-index={i}
                  className={`row row-up ${active ? "active" : ""}`}
                  onClick={() => p.onCursor(i)}
                  onDoubleClick={() => p.onOpen(row)}
                >
                  {p.selectable && <td className="c-sel" />}
                  <td className="c-name">
                    <a
                      href="#"
                      className="entry-name t-dir"
                      onClick={(e) => {
                        e.preventDefault();
                        p.onOpen(row);
                      }}
                      title="Parent directory"
                    >
                      <span className="entry-icon" aria-hidden="true"><Icon name="up" /></span>
                      <span className="entry-label">..</span>
                    </a>
                  </td>
                  <td className="c-size">--</td>
                  <td className="c-pct" />
                  <td className="c-files">--</td>
                  <td className="c-mtime">--</td>
                </tr>
              );
            }
            const e = row.entry;
            const pct = percent(e.total_size, p.dirTotal);
            const sel = p.selected.has(e.id);
            return (
              <tr
                key={e.id}
                data-index={i}
                aria-selected={sel}
                className={`row ${active ? "active" : ""} ${sel ? "selected" : ""} ${e.id === p.focusId ? "flash" : ""}`}
                onClick={() => p.onCursor(i)}
                onDoubleClick={() => p.onOpen(row)}
              >
                {p.selectable && (
                  <td className="c-sel">
                    <input
                      type="checkbox"
                      aria-label={`Select ${e.name}`}
                      checked={sel}
                      disabled={e.excluded}
                      onChange={() => p.onToggleSelect(e.id)}
                      onClick={(ev) => ev.stopPropagation()}
                    />
                  </td>
                )}
                <td className="c-name">
                  {isOpenable(e) ? (
                    <a
                      href="#"
                      onClick={(ev) => {
                        ev.preventDefault();
                        p.onOpen(row);
                      }}
                    >
                      <EntryName entry={e} />
                    </a>
                  ) : (
                    <EntryName entry={e} />
                  )}
                </td>
                <td className="c-size">
                  {e.excluded || (e.error && e.type === "dir") ? (
                    <span className="muted">--</span>
                  ) : e.pending ? (
                    <span className="muted" title="Size not calculated yet; a scan will measure it">
                      …
                    </span>
                  ) : e.type === "link" ? (
                    <span className="muted" title="Symbolic links are not followed">
                      link
                    </span>
                  ) : (
                    <span title={`${formatCount(e.total_size)} bytes`}>{formatBytes(e.total_size)}</span>
                  )}
                </td>
                <td className="c-pct">{e.type !== "link" && !e.error && !e.pending && !e.excluded && <Bar pct={pct} />}</td>
                <td className="c-files">
                  {e.excluded || e.type === "link"
                    ? "--"
                    : e.type === "dir"
                      ? e.error
                        ? "--"
                        : formatCount(e.file_count)
                      : "1"}
                </td>
                <td className="c-mtime">{formatDate(e.mtime)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
