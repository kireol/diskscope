/**
 * In-memory stand-in for the DiskScope REST API, used by component tests via
 * a stubbed `fetch`. It implements just enough of the real semantics
 * (sorting, cursor pagination, focus, search) to exercise the UI.
 */
import { vi } from "vitest";
import type { Entry, Root, Settings } from "../types/api";

export interface MockEntry {
  id: number;
  parent_id: number | null;
  root_id: number;
  name: string;
  type: Entry["type"];
  size: number;
  error?: string;
  link_target?: string;
  excluded?: boolean;
  linked_root?: { id: number; name: string };
}

export interface MockState {
  roots: Root[];
  entries: MockEntry[];
  settings: Settings;
  scanRunning: Set<number>;
  scannerOnline: boolean;
  requests: { method: string; path: string; params: URLSearchParams; body: unknown }[];
}

function root(id: number, name: string, topId: number): Root {
  return {
    id,
    name,
    path: `/roots/${name.toLowerCase()}`,
    enabled: true,
    allow_writes: id === 1,
    scan_status: "complete",
    scan_error: null,
    last_scan_started: 1,
    last_scan_completed: 2,
    next_scan_at: null,
    top_id: topId,
    total_size: 0,
    file_count: 0,
    dir_count: 0,
    error_count: 0,
    indexed: true,
    scan: { state: "idle", trigger: null, progress: null },
    usage: { total: 1000 * 2 ** 30, used: 600 * 2 ** 30, free: 400 * 2 ** 30, mounted: true },
  };
}

export function defaultState(): MockState {
  const entries: MockEntry[] = [
    { id: 1, parent_id: null, root_id: 1, name: "", type: "dir", size: 0 },
    { id: 2, parent_id: 1, root_id: 1, name: "Movies", type: "dir", size: 0 },
    { id: 3, parent_id: 2, root_id: 1, name: "Movie.mkv", type: "file", size: 14 * 2 ** 30 },
    { id: 4, parent_id: 2, root_id: 1, name: "old", type: "dir", size: 0 },
    { id: 5, parent_id: 4, root_id: 1, name: "movie3.mkv", type: "file", size: 2 ** 30 },
    { id: 6, parent_id: 1, root_id: 1, name: "giant.iso", type: "file", size: 20 * 2 ** 30 },
    { id: 7, parent_id: 1, root_id: 1, name: "private-data", type: "dir", size: 0, error: "Permission denied" },
    { id: 8, parent_id: 1, root_id: 1, name: "Some Link", type: "link", size: 12, link_target: "/elsewhere" },
    { id: 9, parent_id: 1, root_id: 1, name: "a.txt", type: "file", size: 100 },
    { id: 20, parent_id: null, root_id: 2, name: "", type: "dir", size: 0 },
    { id: 21, parent_id: 20, root_id: 2, name: "backup.tar", type: "file", size: 5 * 2 ** 30 },
  ];
  // "many" directory for pagination
  entries.push({ id: 100, parent_id: 1, root_id: 1, name: "many", type: "dir", size: 0 });
  for (let i = 0; i < 30; i++) {
    entries.push({ id: 1000 + i, parent_id: 100, root_id: 1, name: `f${String(i).padStart(2, "0")}`, type: "file", size: i + 1 });
  }
  return {
    roots: [root(1, "Main", 1), root(2, "Backups", 20)],
    entries,
    settings: {
      auto_scan_enabled: true,
      scan_interval_seconds: 3600,
      scan_threads: 4,
      exclude_patterns: [],
      case_sensitive_search: false,
      ui_mode: "ncdu",
      page_size: 100,
      dirs_first: false,
      downloads_enabled: true,
      deployment: { auth_enabled: false, allowed_root_prefixes: [], data_dir: "/data" },
    },
    scanRunning: new Set(),
    scannerOnline: true,
    requests: [],
  };
}

function totals(st: MockState, e: MockEntry): { size: number; files: number; dirs: number } {
  if (e.type !== "dir") return { size: e.type === "file" ? e.size : 0, files: e.type === "file" ? 1 : 0, dirs: 0 };
  if (e.error) return { size: 0, files: 0, dirs: 0 };
  let size = 0;
  let files = 0;
  let dirs = 0;
  for (const c of st.entries.filter((x) => x.parent_id === e.id)) {
    const t = totals(st, c);
    size += t.size;
    files += t.files;
    dirs += t.dirs + (c.type === "dir" ? 1 : 0);
  }
  return { size, files, dirs };
}

function out(st: MockState, e: MockEntry): Entry {
  const t = totals(st, e);
  return {
    id: e.id,
    parent_id: e.parent_id,
    name: e.name,
    type: e.type,
    ext: e.name.includes(".") ? e.name.split(".").pop()!.toLowerCase() : "",
    size: e.size,
    total_size: t.size,
    file_count: t.files,
    dir_count: t.dirs,
    child_count: st.entries.filter((x) => x.parent_id === e.id).length,
    error_count: 0,
    mtime: 1_700_000_000_000,
    link_target: e.link_target ?? null,
    error: e.error ?? null,
    pending: false,
    raw_name: false,
    excluded: e.excluded ?? false,
    ...(e.linked_root ? { linked_root: e.linked_root } : {}),
  };
}

function chain(st: MockState, e: MockEntry): MockEntry[] {
  const c: MockEntry[] = [e];
  let cur = e;
  while (cur.parent_id !== null) {
    cur = st.entries.find((x) => x.id === cur.parent_id)!;
    c.unshift(cur);
  }
  return c;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function handle(st: MockState, method: string, url: string, body: unknown): Response {
  const u = new URL(url, "http://localhost");
  const path = u.pathname.replace(/^\/api\/v1/, "");
  const p = u.searchParams;
  st.requests.push({ method, path, params: p, body });
  if (path === "/info")
    return json(200, { name: "DiskScope", version: "test", auth: { enabled: false, provider: "none", supports_login: false, user: { username: "anonymous", anonymous: true } } });
  if (path === "/settings" && method === "GET") return json(200, st.settings);
  if (path === "/settings" && method === "PUT") {
    st.settings = { ...st.settings, ...(body as object) };
    return json(200, st.settings);
  }
  if (path === "/jobs") return json(200, { items: [] });
  if (path === "/roots") {
    return json(200, {
      items: st.roots.map((r) => {
        const top = st.entries.find((e) => e.id === r.top_id)!;
        const t = totals(st, top);
        return { ...r, total_size: t.size, file_count: t.files };
      }),
      scanner: { online: st.scannerOnline, scheduling: st.scannerOnline, last_seen: null, pid: null, host: null },
    });
  }
  if (path === "/scans" && method === "POST") {
    const rid = (body as { root_id: number }).root_id;
    if (st.scanRunning.has(rid)) return json(409, { error: { code: "scan_in_progress", message: "Scan already in progress" } });
    st.scanRunning.add(rid);
    return json(202, { results: { [rid]: "queued" } });
  }
  if (path === "/browse") {
    const rootId = Number(p.get("root_id"));
    const dirId = p.get("dir_id") ? Number(p.get("dir_id")) : st.roots.find((r) => r.id === rootId)!.top_id!;
    const dir = st.entries.find((e) => e.id === dirId && e.root_id === rootId);
    if (!dir) return json(404, { error: { code: "not_found", message: "Directory not found in cache" } });
    const sort = p.get("sort") ?? "size";
    const desc = p.get("order") === "desc";
    const limit = Number(p.get("limit") ?? 250);
    let items = st.entries.filter((e) => e.parent_id === dir.id).map((e) => out(st, e));
    items.sort((a, b) => {
      const va = sort === "name" ? a.name.toLowerCase() : a.total_size;
      const vb = sort === "name" ? b.name.toLowerCase() : b.total_size;
      const c = va < vb ? -1 : va > vb ? 1 : a.id - b.id;
      return desc ? -c : c;
    });
    const total = items.length;
    let start = p.get("cursor") ? Number(p.get("cursor")) : 0;
    if (p.get("direction") === "prev") start = Math.max(0, start - limit);
    const focus = p.get("focus");
    if (focus) {
      const idx = items.findIndex((e) => e.id === Number(focus));
      if (idx >= 0) start = Math.max(0, idx - Math.floor(limit / 2));
    }
    items = items.slice(start, start + limit);
    const c = chain(st, dir);
    return json(200, {
      root_id: rootId,
      writable: st.roots.find((r) => r.id === rootId)!.allow_writes,
      dir: out(st, dir),
      path: "/" + c.slice(1).map((e) => e.name).join("/"),
      breadcrumbs: c.map((e) => ({ id: e.id, name: e.name })),
      items,
      total,
      start_index: start,
      next_cursor: start + items.length < total ? String(start + items.length) : null,
      prev_cursor: start > 0 ? String(start) : null,
    });
  }
  if (path === "/search") {
    const q = (p.get("q") ?? "").trim();
    const cs = p.get("case_sensitive") === "true";
    const rid = p.get("root_id");
    const items = st.entries
      .filter((e) => e.parent_id !== null && (!rid || e.root_id === Number(rid)))
      .filter((e) => (cs ? e.name.includes(q) : e.name.toLowerCase().includes(q.toLowerCase())))
      .map((e) => {
        const c = chain(st, e);
        const dirPath = "/" + c.slice(1, -1).map((x) => x.name).join("/");
        return {
          ...out(st, e),
          root_id: e.root_id,
          root_name: st.roots.find((r) => r.id === e.root_id)!.name,
          dir_path: dirPath,
          path: (dirPath === "/" ? "" : dirPath) + "/" + e.name,
        };
      });
    return json(200, { items, total: items.length, total_capped: false, took_ms: 1, case_sensitive: cs });
  }
  const m = /^\/entries\/(\d+)$/.exec(path);
  if (m) {
    const e = st.entries.find((x) => x.id === Number(m[1]))!;
    return json(200, { ...out(st, e), root_id: e.root_id, path: "/" + e.name, breadcrumbs: [], writable: true, mode: 0o644, inode: 1 });
  }
  return json(404, { error: { code: "not_found", message: `mock: ${method} ${path}` } });
}

export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  removeEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, (this.listeners.get(type) ?? []).filter((f) => f !== fn));
  }
  close() {}
  emit(type: string, data: unknown) {
    for (const fn of this.listeners.get(type) ?? []) fn(new MessageEvent(type, { data: JSON.stringify(data) }));
  }
}

export function installMockServer(state: MockState = defaultState()): MockState {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      return handle(state, init?.method ?? "GET", input, body);
    }),
  );
  return state;
}
