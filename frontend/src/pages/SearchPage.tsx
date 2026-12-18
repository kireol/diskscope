import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { EntryName } from "../components/EntryName";
import { useHotkeys } from "../hooks/useHotkeys";
import { useApp } from "../stores/appStore";
import type { SearchItem, SearchResult } from "../types/api";
import { formatBytes, formatCount, formatDate } from "../utils/format";
import { navigate } from "../utils/route";
import { CopyButton } from "../components/CopyButton";

const PAGE = 100;

interface Props {
  q: string;
  rootId: number | null;
  cs: boolean | null;
}

export function openSearchResult(item: SearchItem): void {
  if (item.type === "dir" && !item.error) {
    navigate({ page: "browse", rootId: item.root_id, dirId: item.id, focus: null });
  } else {
    navigate({ page: "browse", rootId: item.root_id, dirId: item.parent_id, focus: item.id });
  }
}

export function SearchPage({ q, rootId, cs }: Props) {
  const roots = useApp((s) => s.roots);
  const settings = useApp((s) => s.settings);
  const caseSensitive = cs ?? settings?.case_sensitive_search ?? false;
  const [sort, setSort] = useState<"size" | "name" | "mtime">("size");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [items, setItems] = useState<SearchItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [cursor, setCursor] = useState(0);
  const body = useRef<HTMLTableSectionElement>(null);

  const load = (offset: number, signal?: AbortSignal) => {
    setLoading(true);
    return api
      .search({ q, root_id: rootId, case_sensitive: caseSensitive, sort, limit: PAGE, offset }, signal)
      .then((res) => {
        setResult(res);
        setItems((prev) => (offset === 0 ? res.items : [...prev, ...res.items]));
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof ApiError ? err.message : String(err));
        if (offset === 0) setItems([]);
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!q.trim()) return;
    const ctl = new AbortController();
    setCursor(0);
    void load(0, ctl.signal);
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load is recreated every render
  }, [q, rootId, caseSensitive, sort]);

  useEffect(() => {
    body.current?.querySelector<HTMLElement>(`[data-index="${cursor}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [cursor]);

  useHotkeys((e) => {
    if (e.key === "ArrowDown" || e.key === "j") {
      setCursor((c) => Math.min(items.length - 1, c + 1));
      return true;
    }
    if (e.key === "ArrowUp" || e.key === "k") {
      setCursor((c) => Math.max(0, c - 1));
      return true;
    }
    if (e.key === "Enter") {
      const item = items[cursor];
      if (item) openSearchResult(item);
      return true;
    }
    return false;
  });

  const setParams = (patch: Partial<Props>) =>
    navigate({ page: "search", q, rootId, cs, ...patch }, true);

  return (
    <div className="search-page">
      <div className="toolbar">
        <h1 className="toolbar-title">
          Search: <span className="query">{q}</span>
        </h1>
        <div className="toolbar-actions">
          <label className="inline">
            In
            <select
              value={rootId ?? ""}
              onChange={(e) => setParams({ rootId: e.target.value === "" ? null : Number(e.target.value) })}
              aria-label="Search scope"
            >
              <option value="">All roots</option>
              {roots
                .filter((r) => r.enabled)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
            </select>
          </label>
          <label className="check inline">
            <input type="checkbox" checked={caseSensitive} onChange={(e) => setParams({ cs: e.target.checked })} />
            Case sensitive
          </label>
          <label className="inline">
            Sort
            <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} aria-label="Sort results">
              <option value="size">Size</option>
              <option value="name">Name</option>
              <option value="mtime">Modified</option>
            </select>
          </label>
        </div>
      </div>
      {error ? (
        <div className="banner banner-error" role="alert">
          {error}
        </div>
      ) : (
        <p className="muted small search-summary">
          {loading && items.length === 0
            ? "Searching…"
            : result
              ? `${formatCount(result.total)}${result.total_capped ? "+" : ""} result${result.total === 1 ? "" : "s"} in ${result.took_ms} ms`
              : ""}
          <span className="hint">
            {" "}
            · Syntax: <code>*.mkv</code> <code>&gt;10GB</code> <code>&lt;100MB</code> <code>type:dir</code>{" "}
            <code>"exact phrase"</code>
          </span>
        </p>
      )}
      {items.length > 0 && (
        <div className="table-wrap">
          <table className="ncdu search-results" aria-label="Search results">
            <thead>
              <tr>
                <th className="c-name">Name</th>
                <th className="c-type">Type</th>
                <th className="c-size">Size</th>
                <th className="c-path">Full path</th>
                <th className="c-mtime">Modified</th>
              </tr>
            </thead>
            <tbody ref={body}>
              {items.map((item, i) => (
                <tr
                  key={`${item.root_id}-${item.id}`}
                  data-index={i}
                  className={`row ${i === cursor ? "active" : ""}`}
                  onClick={() => setCursor(i)}
                  onDoubleClick={() => openSearchResult(item)}
                >
                  <td className="c-name">
                    <a
                      href="#"
                      onClick={(e) => {
                        e.preventDefault();
                        openSearchResult(item);
                      }}
                    >
                      <EntryName entry={item} />
                    </a>
                  </td>
                  <td className="c-type">{item.type === "file" ? item.ext || "file" : item.type}</td>
                  <td className="c-size">{item.type === "link" ? "--" : formatBytes(item.total_size)}</td>
                  <td className="c-path" title={item.path}>
                    {rootId === null && <span className="muted">{item.root_name}: </span>}
                    <CopyButton text={item.path} />
                    {item.path}
                  </td>
                  <td className="c-mtime">{formatDate(item.mtime)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {result && items.length < result.total && (
        <div className="pad">
          <button type="button" className="btn" disabled={loading} onClick={() => void load(items.length)}>
            {loading ? "Loading…" : `Load more (${formatCount(result.total - items.length)} remaining)`}
          </button>
        </div>
      )}
    </div>
  );
}
