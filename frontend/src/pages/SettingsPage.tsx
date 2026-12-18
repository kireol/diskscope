import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api/client";
import { EntryName } from "../components/EntryName";
import { Icon } from "../components/Icon";
import { Meter } from "../components/UsageBar";
import { actions, useApp } from "../stores/appStore";
import type { Root, RootStats, ScanHistoryItem, SearchItem, Settings, User } from "../types/api";
import { formatAgo, formatBytes, formatCount, formatDateTime, formatDuration, formatIn, formatInterval, percent } from "../utils/format";
import { navigate } from "../utils/route";
import { CopyButton } from "../components/CopyButton";

const STATUS_LABEL: Record<string, string> = {
  never: "Not scanned",
  queued: "Queued",
  scanning: "Scanning",
  complete: "Complete",
  partial: "Partial (some entries unreadable)",
  error: "Error",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

function statusOf(r: Root): { label: string; tone: string } {
  if (r.scan.state === "scanning") return { label: "Scanning…", tone: "info" };
  if (r.scan.state === "queued") return { label: "Queued", tone: "info" };
  if (!r.enabled) return { label: "Disabled", tone: "muted" };
  const tone = r.scan_status === "error" ? "error" : r.scan_status === "partial" ? "warn" : r.scan_status === "complete" ? "ok" : "muted";
  return { label: STATUS_LABEL[r.scan_status] ?? r.scan_status, tone };
}

async function scan(root: Root | null, force = false) {
  try {
    const res = await api.startScan(root?.id ?? null, force);
    const values = Object.values(res.results);
    if (values.length && values.every((v) => v !== "queued")) actions.toast("Scan already in progress");
    else actions.toast(root ? `Scan of ${root.name} queued` : "Scan of all roots queued");
  } catch (err) {
    actions.error(err);
  }
}

function RootRow({ root }: { root: Root }) {
  const [name, setName] = useState(root.name);
  const [path, setPath] = useState(root.path);
  const dirty = name !== root.name || path !== root.path;
  const st = statusOf(root);

  const patch = async (body: Parameters<typeof api.updateRoot>[1], confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    try {
      await api.updateRoot(root.id, body);
      await actions.loadRoots();
    } catch (err) {
      actions.error(err);
    }
  };

  return (
    <tr>
      <td>
        <input aria-label="Root name" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
      </td>
      <td>
        <input aria-label="Root path" value={path} onChange={(e) => setPath(e.target.value)} className="mono" />
        <CopyButton text={path} />
      </td>
      <td className="center">
        <input
          type="checkbox"
          aria-label="Enabled"
          checked={root.enabled}
          onChange={(e) => void patch({ enabled: e.target.checked })}
        />
      </td>
      <td className="center">
        <input
          type="checkbox"
          aria-label="Allow file operations"
          checked={root.allow_writes}
          onChange={(e) =>
            void patch(
              { allow_writes: e.target.checked },
              e.target.checked
                ? `Allow delete/rename/move/copy under ${root.path}? The DiskScope process must also have write access to this path (e.g. a read-write Docker mount).`
                : undefined,
            )
          }
        />
      </td>
      <td>
        <span className={`status status-${st.tone}`} title={root.scan_error ?? ""}>
          {st.label}
        </span>
        <div className="muted small">
          {formatCount(root.file_count)} files · {formatBytes(root.total_size)} · last {formatAgo(root.last_scan_completed)}
          {root.next_scan_at !== null && root.scan.state === "idle" && <> · next {formatIn(root.next_scan_at)}</>}
        </div>
        {root.scan_error && <div className="text-error small">{root.scan_error}</div>}
      </td>
      <td className="actions">
        {dirty && (
          <button
            type="button"
            className="btn btn-small btn-primary"
            onClick={() =>
              void patch(
                { name: name !== root.name ? name : undefined, path: path !== root.path ? path : undefined },
                path !== root.path ? "Changing the path clears this root's cache and rescans it. Continue?" : undefined,
              )
            }
          >
            Save
          </button>
        )}
        {root.scan.state === "idle" ? (
          <button type="button" className="btn btn-small" disabled={!root.enabled} onClick={() => void scan(root)}>
            Scan
          </button>
        ) : (
          <button type="button" className="btn btn-small" onClick={() => api.cancelScan(root.id).catch(actions.error)}>
            Cancel scan
          </button>
        )}
        {root.scan_status === "error" && (
          <button
            type="button"
            className="btn btn-small"
            title="Accept an empty root (e.g. after intentionally emptying it)"
            onClick={() => window.confirm("Force a scan even if the root looks empty/unmounted?") && void scan(root, true)}
          >
            Force scan
          </button>
        )}
        <button
          type="button"
          className="btn btn-small btn-danger"
          onClick={async () => {
            if (!window.confirm(`Remove root "${root.name}" from DiskScope? Files on disk are NOT touched; only the index is removed.`)) return;
            try {
              await api.deleteRoot(root.id);
              await actions.loadRoots();
            } catch (err) {
              actions.error(err);
            }
          }}
        >
          Remove
        </button>
      </td>
    </tr>
  );
}

function RootsSection({ settings }: { settings: Settings }) {
  const roots = useApp((s) => s.roots);
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [writes, setWrites] = useState(false);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api.createRoot({ name, path, allow_writes: writes });
      setName("");
      setPath("");
      setWrites(false);
      await actions.loadRoots();
      actions.toast(`Added ${name}; initial scan started`, "success");
    } catch (err) {
      actions.error(err);
    }
  };

  return (
    <section className="panel" id="roots">
      <h2>Filesystem roots</h2>
      <p className="muted small">
        Paths are as seen by the DiskScope process (inside the container, e.g. <code>/roots/storage</code>).
        {settings.deployment.allowed_root_prefixes.length > 0 && (
          <> Allowed prefixes: {settings.deployment.allowed_root_prefixes.map((p) => <code key={p}>{p} </code>)}</>
        )}
      </p>
      <div className="table-wrap">
        <table className="grid">
          <thead>
            <tr>
              <th>Name</th>
              <th>Path</th>
              <th>Enabled</th>
              <th title="Allow delete, rename, move, copy, new folder">File ops</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {roots.map((r) => (
              <RootRow key={`${r.id}:${r.name}:${r.path}`} root={r} />
            ))}
            {roots.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  No roots configured yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <form className="inline-form" onSubmit={(e) => void add(e)}>
        <input placeholder="Display name" aria-label="New root name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
        <input placeholder="/roots/storage" aria-label="New root path" className="mono" value={path} onChange={(e) => setPath(e.target.value)} required />
        <label className="check">
          <input type="checkbox" checked={writes} onChange={(e) => setWrites(e.target.checked)} /> allow file operations
        </label>
        <button type="submit" className="btn btn-primary">
          Add root
        </button>
      </form>
    </section>
  );
}

const INTERVALS = [900, 1800, 3600, 7200, 6 * 3600, 12 * 3600, 86400, 7 * 86400];

function ScanningSection({ settings, save }: { settings: Settings; save: (p: Partial<Settings>) => void }) {
  const [excludes, setExcludes] = useState(settings.exclude_patterns.join("\n"));
  const options = INTERVALS.includes(settings.scan_interval_seconds)
    ? INTERVALS
    : [...INTERVALS, settings.scan_interval_seconds].sort((a, b) => a - b);
  return (
    <section className="panel" id="scanning">
      <h2>Scanning</h2>
      <div className="form-grid">
        <label className="check">
          <input
            type="checkbox"
            checked={settings.auto_scan_enabled}
            onChange={(e) => save({ auto_scan_enabled: e.target.checked })}
          />
          Automatic scan
        </label>
        <label>
          Interval
          <select
            value={settings.scan_interval_seconds}
            disabled={!settings.auto_scan_enabled}
            onChange={(e) => save({ scan_interval_seconds: Number(e.target.value) })}
          >
            {options.map((s) => (
              <option key={s} value={s}>
                every {formatInterval(s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Parallel directory reads per scan
          <input
            type="number"
            min={1}
            max={32}
            value={settings.scan_threads}
            onChange={(e) => {
              const v = Number(e.target.value);
              if (v >= 1 && v <= 32) save({ scan_threads: v });
            }}
          />
        </label>
      </div>
      <label className="block">
        <span>
          Exclude patterns (one per line; <code>.snapshot</code> matches names, <code>/backups/tmp</code> matches paths)
        </span>
        <textarea rows={3} className="mono" value={excludes} onChange={(e) => setExcludes(e.target.value)} />
      </label>
      <div className="row-actions">
        {excludes !== settings.exclude_patterns.join("\n") && (
          <button
            type="button"
            className="btn btn-small btn-primary"
            onClick={() => save({ exclude_patterns: excludes.split("\n").map((s) => s.trim()).filter(Boolean) })}
          >
            Save patterns
          </button>
        )}
        <button type="button" className="btn" onClick={() => void scan(null)}>
          <Icon name="refresh" /> Refresh Now (all roots)
        </button>
      </div>
    </section>
  );
}

function InterfaceSection({ settings, save }: { settings: Settings; save: (p: Partial<Settings>) => void }) {
  return (
    <section className="panel" id="interface">
      <h2>Search & interface</h2>
      <div className="form-grid">
        <label className="check">
          <input
            type="checkbox"
            checked={settings.case_sensitive_search}
            onChange={(e) => save({ case_sensitive_search: e.target.checked })}
          />
          Case-sensitive search by default
        </label>
        <label>
          UI mode
          <select value={settings.ui_mode} onChange={(e) => save({ ui_mode: e.target.value as Settings["ui_mode"] })}>
            <option value="ncdu">ncdu (dense, keyboard-first)</option>
            <option value="modern">Modern (cards, treemap)</option>
          </select>
        </label>
        <label>
          Page size
          <select value={settings.page_size} onChange={(e) => save({ page_size: Number(e.target.value) as Settings["page_size"] })}>
            {[100, 250, 500, 1000].map((n) => (
              <option key={n} value={n}>
                {n} entries
              </option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={settings.dirs_first} onChange={(e) => save({ dirs_first: e.target.checked })} />
          List directories first
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={settings.downloads_enabled}
            onChange={(e) => save({ downloads_enabled: e.target.checked })}
          />
          Allow downloads
        </label>
      </div>
    </section>
  );
}

function AuthSection({ settings }: { settings: Settings }) {
  const info = useApp((s) => s.info);
  const [users, setUsers] = useState<User[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const enabled = settings.deployment.auth_enabled;
  const load = () => {
    if (enabled) api.users().then((r) => setUsers(r.items)).catch(actions.error);
  };
  useEffect(load, [enabled]);

  return (
    <section className="panel" id="auth">
      <h2>Authentication</h2>
      {!enabled ? (
        <p>
          Authentication: <strong>Disabled</strong>. Anyone who can reach DiskScope can browse
          {" "}and, on writable roots, modify files. Set <code>DISKSCOPE_AUTH_ENABLED=true</code> (plus{" "}
          <code>DISKSCOPE_ADMIN_USERNAME</code>/<code>DISKSCOPE_ADMIN_PASSWORD</code>) and restart to require login.
          Never expose DiskScope to the Internet without authentication.
        </p>
      ) : (
        <>
          <p>
            Authentication: <strong>Enabled</strong> (local users). Signed in as{" "}
            <strong>{info?.auth.user?.username}</strong>.
          </p>
          <table className="grid">
            <thead>
              <tr>
                <th>User</th>
                <th>Last login</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id}>
                  <td>{u.username}</td>
                  <td>{formatDateTime(u.last_login)}</td>
                  <td className="actions">
                    <button
                      type="button"
                      className="btn btn-small"
                      onClick={async () => {
                        const pw = window.prompt(`New password for ${u.username} (min. 8 characters)`);
                        if (!pw) return;
                        try {
                          await api.setPassword(u.id, pw);
                          actions.toast("Password changed", "success");
                        } catch (err) {
                          actions.error(err);
                        }
                      }}
                    >
                      Change password
                    </button>
                    <button
                      type="button"
                      className="btn btn-small btn-danger"
                      disabled={u.username === info?.auth.user?.username}
                      onClick={async () => {
                        if (!window.confirm(`Delete user ${u.username}?`)) return;
                        try {
                          await api.deleteUser(u.id);
                          load();
                        } catch (err) {
                          actions.error(err);
                        }
                      }}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <form
            className="inline-form"
            onSubmit={async (e) => {
              e.preventDefault();
              try {
                await api.createUser(username, password);
                setUsername("");
                setPassword("");
                load();
                actions.toast("User created", "success");
              } catch (err) {
                actions.error(err);
              }
            }}
          >
            <input placeholder="Username" aria-label="New username" value={username} onChange={(e) => setUsername(e.target.value)} required />
            <input
              placeholder="Password (min. 8)"
              aria-label="New user password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={8}
            />
            <button type="submit" className="btn btn-primary">
              Add user
            </button>
          </form>
        </>
      )}
    </section>
  );
}

function HistorySection() {
  const [history, setHistory] = useState<ScanHistoryItem[]>([]);
  const version = useApp((s) => Object.values(s.dataVersion).reduce((a, b) => a + b, 0));
  useEffect(() => {
    api.scans().then((r) => setHistory(r.history)).catch(actions.error);
  }, [version]);
  return (
    <section className="panel" id="history">
      <h2>Scan history</h2>
      <div className="table-wrap">
        <table className="grid">
          <thead>
            <tr>
              <th>Root</th>
              <th>Started</th>
              <th>Duration</th>
              <th>Trigger</th>
              <th>Status</th>
              <th className="num">Files</th>
              <th className="num">Dirs</th>
              <th className="num">Errors</th>
              <th className="num">Changes</th>
            </tr>
          </thead>
          <tbody>
            {history.map((h) => (
              <tr key={h.id}>
                <td>{h.root_name}</td>
                <td>{formatDateTime(h.started_at)}</td>
                <td>{h.finished_at ? formatDuration(h.finished_at - h.started_at) : "running"}</td>
                <td>{h.trigger}</td>
                <td title={h.message ?? ""}>
                  <span className={`status status-${h.status === "complete" ? "ok" : h.status === "partial" ? "warn" : h.status === "running" ? "info" : "error"}`}>
                    {h.status}
                  </span>
                </td>
                <td className="num">{formatCount(h.files)}</td>
                <td className="num">{formatCount(h.dirs)}</td>
                <td className="num">{formatCount(h.errors)}</td>
                <td className="num">{formatCount(h.changes)}</td>
              </tr>
            ))}
            {history.length === 0 && (
              <tr>
                <td colSpan={9} className="muted">
                  No scans yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function RootInsights() {
  const roots = useApp((s) => s.roots);
  const indexed = roots.filter((r) => r.enabled && r.indexed);
  const [rootId, setRootId] = useState<number | null>(indexed[0]?.id ?? null);
  const [stats, setStats] = useState<RootStats | null>(null);
  const [errors, setErrors] = useState<{ items: SearchItem[]; total: number } | null>(null);
  useEffect(() => {
    if (rootId === null) return;
    api.rootStats(rootId).then(setStats).catch(actions.error);
    api.rootErrors(rootId).then(setErrors).catch(actions.error);
  }, [rootId]);
  if (indexed.length === 0) return null;
  const maxExt = Math.max(1, ...(stats?.extensions.map((e) => e.size) ?? [1]));
  return (
    <section className="panel" id="insights">
      <h2>
        Usage breakdown{" "}
        <select value={rootId ?? ""} onChange={(e) => setRootId(Number(e.target.value))} aria-label="Root for breakdown">
          {indexed.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </h2>
      {stats && (
        <div className="insights">
          <div>
            <h3>By file type</h3>
            <table className="grid compact">
              <tbody>
                {stats.extensions.slice(0, 15).map((e) => (
                  <tr key={e.ext}>
                    <td className="mono">{e.ext.startsWith("(") ? e.ext : `.${e.ext}`}</td>
                    <td className="bar-cell">
                      <Meter value={percent(e.size, maxExt)} label={`${e.ext} size`} />
                    </td>
                    <td className="num">{formatBytes(e.size)}</td>
                    <td className="num muted">{formatCount(e.files)} files</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div>
            <h3>Largest files</h3>
            <table className="grid compact">
              <tbody>
                {stats.largest_files.map((f) => (
                  <tr key={f.id}>
                    <td>
                      <a
                        href="#"
                        onClick={(ev) => {
                          ev.preventDefault();
                          navigate({ page: "browse", rootId: stats.root_id, dirId: f.parent_id, focus: f.id });
                        }}
                        title={f.path}
                      >
                        {f.path}
                      </a>{" "}
                      <CopyButton text={f.path} />
                    </td>
                    <td className="num">{formatBytes(f.total_size)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {errors && errors.total > 0 && (
        <>
          <h3>Inaccessible entries ({formatCount(errors.total)})</h3>
          <ul className="error-list">
            {errors.items.map((e) => (
              <li key={e.id}>
                <EntryName entry={e} /> <code className="muted">{e.path}</code> <CopyButton text={e.path} />
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function SettingsPage() {
  const settings = useApp((s) => s.settings);
  const info = useApp((s) => s.info);
  if (!settings) return <div className="pad muted">Loading…</div>;
  const save = (patch: Partial<Settings>) => {
    api
      .saveSettings(patch)
      .then((s) => {
        actions.setSettings(s);
        actions.toast("Settings saved", "success");
      })
      .catch(actions.error);
  };
  return (
    <div className="settings">
      <h1>Settings</h1>
      <RootsSection settings={settings} />
      <ScanningSection key={settings.exclude_patterns.join("\n")} settings={settings} save={save} />
      <InterfaceSection settings={settings} save={save} />
      <AuthSection settings={settings} />
      <RootInsights />
      <HistorySection />
      <p className="muted small">
        DiskScope {info?.version} · data directory <code>{settings.deployment.data_dir}</code>
      </p>
    </div>
  );
}
