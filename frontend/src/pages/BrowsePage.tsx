import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { Breadcrumbs } from "../components/Breadcrumbs";
import { DeleteDialog } from "../components/dialogs/DeleteDialog";
import { InfoDialog } from "../components/dialogs/InfoDialog";
import { NameDialog } from "../components/dialogs/NameDialog";
import { TransferDialog } from "../components/dialogs/TransferDialog";
import { refreshFolder, refreshRoot } from "../components/Header";
import { HelpOverlay } from "../components/HelpOverlay";
import { ModernGrid } from "../components/ModernGrid";
import { NcduTable, type Row } from "../components/NcduTable";
import { ScanBanner } from "../components/ScanBanner";
import { ScanTimes } from "../components/ScanTimes";
import { UsageBar } from "../components/UsageBar";
import { useHotkeys } from "../hooks/useHotkeys";
import { actions, useApp } from "../stores/appStore";
import type { BrowseResult, Entry, Root, SortKey } from "../types/api";
import { formatBytes, formatCount } from "../utils/format";
import { navigate } from "../utils/route";
import { CopyButton } from "../components/CopyButton";

const SORT_CYCLE: SortKey[] = ["size", "name", "files", "mtime", "items", "type"];
const SORT_LABELS: Record<SortKey, string> = {
  size: "Size",
  name: "Name",
  files: "File count",
  items: "Items",
  mtime: "Modified",
  type: "Type",
};

type PageReq = { key: string; cursor: string; direction: "next" | "prev"; cursorAt: "first" | "last" };
type Dialog =
  | { kind: "delete"; entries: Entry[] }
  | { kind: "rename"; entry: Entry }
  | { kind: "mkdir" }
  | { kind: "copy" | "move"; entries: Entry[] }
  | { kind: "info"; id: number }
  | { kind: "help" }
  | null;

interface Props {
  root: Root;
  dirId: number | null;
  focus: number | null;
}

export function BrowsePage({ root, dirId, focus }: Props) {
  const sort = useApp((s) => s.sort);
  const order = useApp((s) => s.order);
  const settings = useApp((s) => s.settings);
  const version = useApp((s) => s.dataVersion[root.id] ?? 0);
  const pageSize = settings?.page_size ?? 250;
  const dirsFirst = settings?.dirs_first ?? false;
  const mode = settings?.ui_mode ?? "ncdu";

  const viewKey = `${root.id}:${dirId ?? "top"}:${sort}:${order}:${dirsFirst}:${pageSize}`;
  const [pageReq, setPageReq] = useState<PageReq | null>(null);
  const activeReq = pageReq?.key === viewKey ? pageReq : null;
  const [data, setData] = useState<BrowseResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [cursor, setCursor] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [dialog, setDialog] = useState<Dialog>(null);
  const [focusId, setFocusId] = useState<number | null>(focus);
  const dataRef = useRef<BrowseResult | null>(null);
  const cursorRef = useRef(0);
  const navKeyRef = useRef("");
  cursorRef.current = cursor;

  // Reset selection and cursor when the directory changes.
  useEffect(() => {
    setSelected(new Set());
    setCursor(0);
    setFocusId(focus);
  }, [root.id, dirId, focus]);

  useEffect(() => {
    const ctl = new AbortController();
    setLoading(true);
    api
      .browse(
        {
          root_id: root.id,
          dir_id: dirId,
          sort,
          order,
          dirs_first: dirsFirst,
          limit: pageSize,
          cursor: activeReq?.cursor ?? null,
          direction: activeReq?.direction ?? "next",
          focus: activeReq ? null : focusId,
        },
        ctl.signal,
      )
      .then((res) => {
        // Keep the highlighted entry across refreshes when possible.
        const prev = dataRef.current;
        const c = cursorRef.current;
        const offset = res.dir !== null && res.dir.parent_id !== null ? 1 : 0;
        let next = Math.min(c, Math.max(0, res.items.length - 1 + offset));
        const samePrevDir = prev !== null && prev.dir?.id === res.dir?.id;
        const prevId = samePrevDir ? prev.items[c - (prev.dir?.parent_id !== null ? 1 : 0)]?.id : undefined;
        // Focus / page position apply once per navigation; live refreshes keep the cursor on the same entry.
        const navKey = `${viewKey}|${activeReq?.cursor ?? ""}|${activeReq?.direction ?? ""}|${focusId ?? ""}`;
        const isRefresh = navKeyRef.current === navKey;
        navKeyRef.current = navKey;
        if (isRefresh) {
          if (prevId !== undefined) {
            const idx = res.items.findIndex((e) => e.id === prevId);
            if (idx >= 0) next = idx + offset;
          }
        } else if (focusId !== null && !activeReq) {
          const idx = res.items.findIndex((e) => e.id === focusId);
          if (idx >= 0) next = idx + offset;
        } else if (activeReq?.cursorAt === "last" && res.items.length) {
          next = res.items.length - 1 + offset;
        } else if (activeReq?.cursorAt === "first") {
          next = offset;
        } else if (prevId !== undefined) {
          const idx = res.items.findIndex((e) => e.id === prevId);
          if (idx >= 0) next = idx + offset;
        }
        dataRef.current = res;
        setData(res);
        setCursor(next);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof ApiError ? err : new ApiError(0, "error", String(err)));
      })
      .finally(() => setLoading(false));
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- focusId/activeReq are read intentionally at fetch time
  }, [
    root.id,
    dirId,
    sort,
    order,
    dirsFirst,
    pageSize,
    activeReq?.cursor,
    activeReq?.direction,
    version,
    focus,
  ]);

  const dir = data?.dir ?? null;
  const rows: Row[] = useMemo(() => {
    if (!data || !dir) return [];
    const r: Row[] = dir.parent_id !== null ? [{ kind: "up", id: dir.parent_id }] : [];
    for (const e of data.items) r.push({ kind: "entry", entry: e });
    return r;
  }, [data, dir]);
  const writable = root.allow_writes && !!data?.writable;

  const goParent = useCallback(() => {
    if (!dir || dir.parent_id === null) return;
    const parentIsTop = data !== null && data.breadcrumbs.length === 2;
    navigate({ page: "browse", rootId: root.id, dirId: parentIsTop ? null : dir.parent_id, focus: dir.id });
  }, [dir, data, root.id]);

  const open = useCallback(
    (row: Row) => {
      if (row.kind === "up") return goParent();
      const e = row.entry;
      if (e.excluded && e.linked_root)
        navigate({ page: "browse", rootId: e.linked_root.id, dirId: null, focus: null });
      else if (e.excluded) setDialog({ kind: "info", id: e.id });
      else if (e.type === "dir" && !e.error)
        navigate({ page: "browse", rootId: root.id, dirId: e.id, focus: null });
      else setDialog({ kind: "info", id: e.id });
    },
    [goParent, root.id],
  );

  const setSort = (key: SortKey) => {
    if (key === sort) actions.setSort(key, order === "asc" ? "desc" : "asc");
    else actions.setSort(key, key === "name" || key === "type" ? "asc" : "desc");
  };

  const page = (dirn: "next" | "prev", cursorAt: "first" | "last" = "first") => {
    const c = dirn === "next" ? data?.next_cursor : data?.prev_cursor;
    if (!c) return false;
    setFocusId(null);
    setPageReq({ key: viewKey, cursor: c, direction: dirn, cursorAt });
    setCursor(0);
    return true;
  };

  const current = rows[cursor];
  const currentEntry = current?.kind === "entry" ? current.entry : null;
  const targets = (): Entry[] => {
    if (selected.size) return data?.items.filter((e) => selected.has(e.id)) ?? [];
    return currentEntry ? [currentEntry] : [];
  };
  const toggleSelect = (id: number) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const reload = () => actions.bump(root.id);
  const saveDirsFirst = (value: boolean) =>
    api.saveSettings({ dirs_first: value }).then(actions.setSettings).catch(actions.error);

  useHotkeys((e) => {
    const n = rows.length;
    switch (e.key) {
      case "ArrowDown":
      case "j":
        if (cursor >= n - 1) return page("next") || true;
        setCursor(cursor + 1);
        return true;
      case "ArrowUp":
      case "k":
        if (cursor <= 0) return page("prev", "last") || true;
        setCursor(cursor - 1);
        return true;
      case "PageDown":
        setCursor(Math.min(n - 1, cursor + 20));
        return true;
      case "PageUp":
        setCursor(Math.max(0, cursor - 20));
        return true;
      case "Home":
        setCursor(0);
        return true;
      case "End":
        setCursor(Math.max(0, n - 1));
        return true;
      case "Enter":
      case "ArrowRight":
      case "l":
        if (current) open(current);
        return true;
      case "Backspace":
      case "ArrowLeft":
      case "h":
        goParent();
        return true;
      case "]":
        page("next");
        return true;
      case "[":
        page("prev");
        return true;
      case "s": {
        const next = SORT_CYCLE[(SORT_CYCLE.indexOf(sort) + 1) % SORT_CYCLE.length] ?? "size";
        actions.setSort(next, next === "name" || next === "type" ? "asc" : "desc");
        return true;
      }
      case "o":
        actions.setSort(sort, order === "asc" ? "desc" : "asc");
        return true;
      case "t":
        void saveDirsFirst(!dirsFirst);
        return true;
      case "r":
        void refreshRoot(root);
        return true;
      case "R":
        void refreshFolder(root, dir && dir.parent_id !== null ? dir.id : null);
        return true;
      case " ":
        if (currentEntry && writable) toggleSelect(currentEntry.id);
        if (cursor < n - 1) setCursor(cursor + 1);
        return true;
      case "i":
        if (currentEntry) setDialog({ kind: "info", id: currentEntry.id });
        return true;
      case "?":
        setDialog({ kind: "help" });
        return true;
      case "d":
      case "Delete":
        if (writable && targets().length) setDialog({ kind: "delete", entries: targets() });
        return true;
      case "F2":
        if (writable && currentEntry) setDialog({ kind: "rename", entry: currentEntry });
        return true;
      case "m":
      case "c":
        if (writable && targets().length)
          setDialog({ kind: e.key === "m" ? "move" : "copy", entries: targets() });
        else if (e.key === "c" && targets().length) setDialog({ kind: "copy", entries: targets() });
        return true;
      case "N":
        if (writable && dir) setDialog({ kind: "mkdir" });
        return true;
      default:
        return false;
    }
  }, dialog === null);

  const t = targets();
  const viewProps = {
    rows,
    dirTotal: dir?.total_size ?? 0,
    cursor,
    selected,
    focusId,
    sort,
    order,
    selectable: writable,
    onSort: setSort,
    onCursor: setCursor,
    onOpen: open,
    onToggleSelect: toggleSelect,
  };

  return (
    <div className="browse">
      <div className="root-summary">
        <div className="root-title">
          <h1>{root.name}</h1>
          <code className="root-path">{root.path}</code>
          <CopyButton text={root.path} />
          {!root.allow_writes && (
            <span className="badge" title="File operations are disabled for this root">
              read-only
            </span>
          )}
        </div>
        <UsageBar usage={root.usage} indexed={root.total_size} />
        <ScanTimes root={root} />
      </div>
      <ScanBanner root={root} />

      {error ? (
        <div className="banner banner-error" role="alert">
          {error.message}{" "}
          {error.status === 404 && (
            <a href={`#/browse/${root.id}`} className="btn btn-small">
              Go to root
            </a>
          )}
        </div>
      ) : !data ? (
        <div className="muted pad">{loading ? "Loading…" : ""}</div>
      ) : !dir ? (
        <div className="empty pad">
          {root.scan.state !== "idle"
            ? "The first scan is running — directories appear here as they are indexed."
            : "No data yet for this root."}
        </div>
      ) : (
        <>
          <div className="toolbar">
            <div className="path-line">
              <span className="path-label">Path:</span>
              <Breadcrumbs rootId={root.id} rootName={root.name} crumbs={data.breadcrumbs} />
              <CopyButton text={data.path} />
            </div>
            <div className="toolbar-actions">
              <label className="inline">
                <span className="sr-only">Sort by</span>
                <select
                  value={sort}
                  aria-label="Sort by"
                  onChange={(e) => {
                    const k = e.target.value as SortKey;
                    actions.setSort(k, k === "name" || k === "type" ? "asc" : "desc");
                  }}
                >
                  {SORT_CYCLE.map((k) => (
                    <option key={k} value={k}>
                      {SORT_LABELS[k]}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="btn btn-small"
                onClick={() => actions.setSort(sort, order === "asc" ? "desc" : "asc")}
                title="Reverse order (o)"
                aria-label={order === "asc" ? "Ascending" : "Descending"}
              >
                {order === "asc" ? "▲ asc" : "▼ desc"}
              </button>
              <label className="check inline" title="Directories first (t)">
                <input
                  type="checkbox"
                  checked={dirsFirst}
                  onChange={(e) => void saveDirsFirst(e.target.checked)}
                />
                dirs first
              </label>
              <span className="toolbar-sep" />
              {writable && (
                <>
                  <button
                    type="button"
                    className="btn btn-small"
                    onClick={() => setDialog({ kind: "mkdir" })}
                    title="New folder (N)"
                  >
                    + Folder
                  </button>
                  <button
                    type="button"
                    className="btn btn-small"
                    disabled={!currentEntry}
                    onClick={() => currentEntry && setDialog({ kind: "rename", entry: currentEntry })}
                    title="Rename (F2)"
                  >
                    Rename
                  </button>
                  <button
                    type="button"
                    className="btn btn-small"
                    disabled={!t.length}
                    onClick={() => setDialog({ kind: "move", entries: t })}
                    title="Move (m)"
                  >
                    Move
                  </button>
                </>
              )}
              <button
                type="button"
                className="btn btn-small"
                disabled={!t.length}
                onClick={() => setDialog({ kind: "copy", entries: t })}
                title="Copy to a writable root (c)"
              >
                Copy
              </button>
              {settings?.downloads_enabled &&
                currentEntry &&
                (currentEntry.type === "file" || currentEntry.type === "dir") &&
                !currentEntry.error && (
                  <a
                    className="btn btn-small"
                    href={api.downloadUrl(currentEntry.id)}
                    download
                    title={currentEntry.type === "dir" ? "Download as .tar" : "Download"}
                  >
                    Download
                  </a>
                )}
              {writable && (
                <button
                  type="button"
                  className="btn btn-small btn-danger"
                  disabled={!t.length}
                  onClick={() => setDialog({ kind: "delete", entries: t })}
                  title="Delete (d)"
                >
                  Delete{selected.size ? ` (${selected.size})` : ""}
                </button>
              )}
              <button
                type="button"
                className="btn btn-small"
                onClick={() => setDialog({ kind: "help" })}
                aria-label="Keyboard shortcuts"
                title="Keyboard shortcuts (?)"
              >
                ?
              </button>
            </div>
          </div>

          {mode === "modern" ? <ModernGrid {...viewProps} /> : <NcduTable {...viewProps} />}

          <div className="statusbar">
            <span>
              Total: <strong>{dir.pending ? "…" : formatBytes(dir.total_size)}</strong>
            </span>
            <span>Files: {formatCount(dir.file_count)}</span>
            <span>Folders: {formatCount(dir.dir_count)}</span>
            <span>Items: {formatCount(data.total)}</span>
            {dir.error_count > 0 && (
              <span className="text-warn">Inaccessible: {formatCount(dir.error_count)}</span>
            )}
            {loading && <span className="muted">updating…</span>}
            <span className="pager">
              <button
                type="button"
                className="btn btn-small"
                disabled={!data.prev_cursor}
                onClick={() => page("prev")}
                aria-label="Previous page"
              >
                ◀ Prev
              </button>
              <span>
                {data.total === 0
                  ? "empty"
                  : `${formatCount(data.start_index + 1)}–${formatCount(data.start_index + data.items.length)} of ${formatCount(data.total)}`}
              </span>
              <button
                type="button"
                className="btn btn-small"
                disabled={!data.next_cursor}
                onClick={() => page("next")}
                aria-label="Next page"
              >
                Next ▶
              </button>
            </span>
          </div>
        </>
      )}

      {dialog?.kind === "delete" && data && (
        <DeleteDialog
          entries={dialog.entries}
          dirPath={data.path}
          onClose={() => setDialog(null)}
          onDone={() => setSelected(new Set())}
        />
      )}
      {dialog?.kind === "rename" && (
        <NameDialog
          title={`Rename “${dialog.entry.name}”`}
          label="New name"
          initial={dialog.entry.name}
          submitLabel="Rename"
          allowOverwrite={dialog.entry.type !== "dir"}
          onClose={() => setDialog(null)}
          onSubmit={async (name, overwrite) => {
            await api.rename(dialog.entry.id, name, overwrite);
            actions.toast(`Renamed to ${name}`, "success");
            reload();
          }}
        />
      )}
      {dialog?.kind === "mkdir" && dir && (
        <NameDialog
          title="New folder"
          label="Folder name"
          initial=""
          submitLabel="Create"
          onClose={() => setDialog(null)}
          onSubmit={async (name) => {
            await api.mkdir(dir.id, name);
            actions.toast(`Created ${name}/`, "success");
            reload();
          }}
        />
      )}
      {(dialog?.kind === "copy" || dialog?.kind === "move") && (
        <TransferDialog
          mode={dialog.kind}
          entries={dialog.entries}
          sourceRootId={root.id}
          initialDirId={dir?.id ?? null}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "info" && <InfoDialog entryId={dialog.id} onClose={() => setDialog(null)} />}
      {dialog?.kind === "help" && <HelpOverlay onClose={() => setDialog(null)} />}
    </div>
  );
}
