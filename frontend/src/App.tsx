import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, onUnauthorized } from "./api/client";
import { Header } from "./components/Header";
import { JobsPanel } from "./components/JobsPanel";
import { Toasts } from "./components/Toasts";
import { useHotkeys } from "./hooks/useHotkeys";
import { useRoute } from "./hooks/useRoute";
import { useServerEvents } from "./hooks/useServerEvents";
import { BrowsePage } from "./pages/BrowsePage";
import { LoginPage } from "./pages/LoginPage";
import { SearchPage } from "./pages/SearchPage";
import { SettingsPage } from "./pages/SettingsPage";
import { actions, useApp } from "./stores/appStore";
import { navigate } from "./utils/route";

export function App() {
  const route = useRoute();
  const info = useApp((s) => s.info);
  const needsLogin = useApp((s) => s.needsLogin);
  const roots = useApp((s) => s.roots);
  const rootsLoaded = useApp((s) => s.rootsLoaded);
  const settings = useApp((s) => s.settings);
  const scanner = useApp((s) => s.scanner);
  const [fatal, setFatal] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const ready = info !== null && !needsLogin;

  const boot = useCallback(async () => {
    try {
      const i = await api.info();
      actions.setInfo(i);
      if (i.auth.enabled && !i.auth.user) return;
      await Promise.all([actions.loadSettings(), actions.loadRoots(), actions.loadJobs()]);
      setFatal(null);
    } catch (err) {
      setFatal(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void boot();
    return onUnauthorized(() => actions.setNeedsLogin(true));
  }, [boot]);

  useServerEvents(ready);

  // Keep usage/scan status fresh even if SSE is blocked by a proxy.
  useEffect(() => {
    if (!ready) return;
    const t = window.setInterval(() => void actions.loadRoots().catch(() => undefined), 60_000);
    return () => window.clearInterval(t);
  }, [ready]);

  // "/" focuses search from anywhere.
  useHotkeys((e) => {
    if (e.key === "/") {
      searchRef.current?.focus();
      searchRef.current?.select();
      return true;
    }
    return false;
  }, ready);

  const enabled = useMemo(() => roots.filter((r) => r.enabled), [roots]);
  useEffect(() => {
    if (ready && rootsLoaded && route.page === "home") {
      const first = enabled[0];
      if (first) navigate({ page: "browse", rootId: first.id, dirId: null, focus: null }, true);
    }
  }, [ready, rootsLoaded, route.page, enabled]);

  if (fatal) {
    return (
      <main className="pad">
        <h1 className="brand">DISKSCOPE</h1>
        <p className="text-error">{fatal}</p>
        <button type="button" className="btn" onClick={() => void boot()}>
          Retry
        </button>
      </main>
    );
  }
  if (!info) return <main className="pad muted">Loading DiskScope…</main>;
  if (needsLogin) return <LoginPage onLoggedIn={() => void boot()} />;

  const currentRootId =
    route.page === "browse" ? route.rootId : route.page === "search" ? route.rootId : (enabled[0]?.id ?? null);
  const currentRoot = roots.find((r) => r.id === currentRootId) ?? (route.page !== "browse" ? enabled[0] : undefined);

  let page: React.ReactNode;
  if (route.page === "settings") {
    page = <SettingsPage />;
  } else if (route.page === "search") {
    page = <SearchPage q={route.q} rootId={route.rootId} cs={route.cs} />;
  } else if (route.page === "browse") {
    const root = roots.find((r) => r.id === route.rootId);
    if (!rootsLoaded || !settings) page = <div className="pad muted">Loading…</div>;
    else if (!root) page = <div className="pad">Root not found. <a href="#/">Go home</a></div>;
    else if (!root.enabled) page = <div className="pad">This root is disabled. Enable it in <a href="#/settings">Settings</a>.</div>;
    else page = <BrowsePage key={root.id} root={root} dirId={route.dirId} focus={route.focus} />;
  } else if (rootsLoaded && enabled.length === 0) {
    page = (
      <div className="pad empty">
        <h1>Welcome to DiskScope</h1>
        <p>No filesystem roots are configured yet.</p>
        <a className="btn btn-primary" href="#/settings">
          Add a root in Settings
        </a>
      </div>
    );
  } else {
    page = <div className="pad muted">Loading…</div>;
  }

  return (
    <div className={`app mode-${settings?.ui_mode ?? "ncdu"}`}>
      <Header route={route} currentRoot={currentRoot} searchRef={searchRef} />
      <main className="app-main">
        {scanner && !scanner.online && (
          <div className="banner banner-warn" role="alert">
            The scanner service is not running, so scans are waiting in the queue. Cached data is still shown.
          </div>
        )}
        {page}
      </main>
      <JobsPanel />
      <Toasts />
    </div>
  );
}
