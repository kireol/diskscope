import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, api } from "../api/client";
import { actions, useApp } from "../stores/appStore";
import type { Root } from "../types/api";
import { Icon } from "./Icon";
import { navigate, routeHref, type Route } from "../utils/route";

export async function refreshRoot(root: Root | undefined): Promise<void> {
  if (!root) return;
  try {
    await api.startScan(root.id);
    actions.patchRootScan(root.id, { state: "queued" });
    actions.toast(`Refresh of ${root.name} started`);
  } catch (err) {
    if (err instanceof ApiError && err.code === "scan_in_progress") {
      actions.toast("Scan already in progress");
    } else {
      actions.error(err);
    }
  }
}

/** Rescan the subtree of one folder; the top folder (``dirId`` null) means the whole root. */
export async function refreshFolder(root: Root | undefined, dirId: number | null): Promise<void> {
  if (!root) return;
  if (dirId === null) return refreshRoot(root);
  try {
    await api.startScan(root.id, false, dirId);
    actions.patchRootScan(root.id, { state: "queued", trigger: "folder" });
    actions.toast("Folder rescan started");
  } catch (err) {
    if (err instanceof ApiError && err.code === "scan_in_progress") {
      actions.toast("Scan already in progress");
    } else {
      actions.error(err);
    }
  }
}

interface Props {
  route: Route;
  currentRoot: Root | undefined;
  searchRef: React.RefObject<HTMLInputElement | null>;
}

export function Header({ route, currentRoot, searchRef }: Props) {
  const roots = useApp((s) => s.roots);
  const settings = useApp((s) => s.settings);
  const info = useApp((s) => s.info);
  const connected = useApp((s) => s.connected);
  const initialQ = route.page === "search" ? route.q : "";
  const [q, setQ] = useState(initialQ);
  const lastRouteQ = useRef(initialQ);
  // The page shown before searching, so "x clear" can return to it.
  const beforeSearch = useRef<Route | null>(route.page === "search" ? null : route);
  useEffect(() => {
    if (route.page === "search" && route.q !== lastRouteQ.current) {
      lastRouteQ.current = route.q;
      setQ(route.q);
    }
    if (route.page !== "search") beforeSearch.current = route;
  }, [route]);

  const enabledRoots = roots.filter((r) => r.enabled);
  const scanning = currentRoot && currentRoot.scan.state !== "idle";

  const onSearch = (e: FormEvent) => {
    e.preventDefault();
    const query = q.trim();
    if (!query) return;
    const cs = route.page === "search" ? route.cs : null;
    navigate({ page: "search", q: query, rootId: currentRoot?.id ?? null, cs });
  };

  const clearSearch = () => {
    setQ("");
    lastRouteQ.current = "";
    const back = beforeSearch.current;
    if (back) navigate(back);
    else if (currentRoot) navigate({ page: "browse", rootId: currentRoot.id, dirId: null, focus: null });
    else navigate({ page: "home" });
  };

  const toggleMode = async () => {
    if (!settings) return;
    try {
      actions.setSettings(
        await api.saveSettings({ ui_mode: settings.ui_mode === "ncdu" ? "modern" : "ncdu" }),
      );
    } catch (err) {
      actions.error(err);
    }
  };

  const logout = async () => {
    await api.logout().catch(() => undefined);
    actions.setNeedsLogin(true);
  };

  return (
    <header className="app-header">
      <a className="brand" href="#/" title="DiskScope home">
        DISKSCOPE
      </a>
      <label className="root-select">
        <span className="sr-only">Filesystem</span>
        <span className="root-select-label" aria-hidden="true">
          Filesystem:
        </span>
        <select
          aria-label="Filesystem root"
          value={currentRoot?.id ?? ""}
          onChange={(e) =>
            navigate({ page: "browse", rootId: Number(e.target.value), dirId: null, focus: null })
          }
        >
          {!currentRoot && <option value="">Select…</option>}
          {enabledRoots.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </label>
      <form className="search-form" role="search" onSubmit={onSearch}>
        <input
          ref={searchRef}
          type="search"
          placeholder="Search files and folders…  (press /)"
          aria-label="Search files and folders"
          value={q}
          maxLength={500}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") (e.target as HTMLInputElement).blur();
          }}
        />
        {route.page === "search" && (
          <button
            type="button"
            className="btn search-clear"
            onClick={clearSearch}
            title="Clear the search and go back"
          >
            x clear
          </button>
        )}
      </form>
      <div className="header-actions">
        <button
          type="button"
          className="btn"
          disabled={!currentRoot}
          onClick={() => void refreshRoot(currentRoot)}
          title={scanning ? "Scan already in progress" : "Rescan this root now (r)"}
          aria-label="Refresh Now"
        >
          <Icon name="refresh" className={scanning ? "spin" : ""} />
          <span className="hide-narrow">{scanning ? "Scanning…" : "Refresh Now"}</span>
        </button>
        {route.page === "browse" && (
          <button
            type="button"
            className="btn"
            disabled={!currentRoot}
            onClick={() => void refreshFolder(currentRoot, route.dirId)}
            title={
              scanning
                ? "Scan already in progress"
                : "Rescan only the folder shown, including its subfolders (R)"
            }
            aria-label="Rescan Folder"
          >
            <Icon name="refresh" />
            <span className="hide-narrow">Rescan Folder</span>
          </button>
        )}
        <button
          type="button"
          className="btn"
          onClick={() => void toggleMode()}
          title="Switch between ncdu and modern UI"
        >
          {settings?.ui_mode === "modern" ? "ncdu view" : "Modern view"}
        </button>
        <a
          className={`btn ${route.page === "settings" ? "btn-active" : ""}`}
          href={routeHref({ page: "settings", section: null })}
          title="Settings"
        >
          <Icon name="gear" /> <span className="hide-narrow">Settings</span>
        </a>
        {info?.auth.enabled && info.auth.user && (
          <button
            type="button"
            className="btn"
            onClick={() => void logout()}
            title={`Signed in as ${info.auth.user.username}`}
          >
            Logout
          </button>
        )}
        <span
          className={`conn-dot ${connected ? "on" : "off"}`}
          title={connected ? "Live updates connected" : "Live updates disconnected"}
          aria-label={connected ? "Live updates connected" : "Live updates disconnected"}
          role="img"
        />
      </div>
    </header>
  );
}
