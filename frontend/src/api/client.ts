import type {
  BrowseResult,
  EntryDetails,
  Info,
  Job,
  Root,
  RootStats,
  ScanHistoryItem,
  ScanRuntime,
  ScannerInfo,
  SearchItem,
  SearchResult,
  Settings,
  SortKey,
  SortOrder,
  User,
} from "../types/api";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();

/** Subscribe to 401 responses (session expired / logged out). */
export function onUnauthorized(fn: Listener): () => void {
  unauthorizedListeners.add(fn);
  return () => unauthorizedListeners.delete(fn);
}

type Query = Record<string, string | number | boolean | null | undefined>;

function qs(params: Query): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { "X-DiskScope-Request": "1", Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const init: RequestInit = { method, headers, credentials: "same-origin" };
  if (body !== undefined) init.body = JSON.stringify(body);
  if (signal) init.signal = signal;
  let resp: Response;
  try {
    resp = await fetch(`/api/v1${path}`, init);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(0, "network", "Cannot reach the DiskScope server");
  }
  const text = await resp.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!resp.ok) {
    const err = (
      data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } } | null
    )?.error;
    if (resp.status === 401) unauthorizedListeners.forEach((fn) => fn());
    throw new ApiError(
      resp.status,
      err?.code ?? "error",
      err?.message ?? `Request failed (${resp.status})`,
      err?.details,
    );
  }
  return data as T;
}

export interface BrowseParams {
  root_id: number;
  dir_id?: number | null;
  path?: string;
  sort?: SortKey;
  order?: SortOrder;
  dirs_first?: boolean;
  limit?: number;
  cursor?: string | null;
  direction?: "next" | "prev";
  focus?: number | null;
  only_dirs?: boolean;
}

export interface SearchParams {
  q: string;
  root_id?: number | null;
  case_sensitive?: boolean;
  sort?: "size" | "name" | "mtime";
  limit?: number;
  offset?: number;
}

export const api = {
  info: () => request<Info>("GET", "/info"),
  login: (username: string, password: string) =>
    request<{ username: string }>("POST", "/auth/login", { username, password }),
  logout: () => request<{ ok: boolean }>("POST", "/auth/logout"),

  roots: () => request<{ items: Root[]; scanner?: ScannerInfo }>("GET", "/roots"),
  createRoot: (body: { name: string; path: string; enabled?: boolean; allow_writes?: boolean }) =>
    request<Root>("POST", "/roots", body),
  updateRoot: (id: number, body: Partial<Pick<Root, "name" | "path" | "enabled" | "allow_writes">>) =>
    request<Root>("PATCH", `/roots/${id}`, body),
  deleteRoot: (id: number) => request<{ ok: boolean }>("DELETE", `/roots/${id}`),
  rootStats: (id: number) => request<RootStats>("GET", `/roots/${id}/stats`),
  rootErrors: (id: number, offset = 0) =>
    request<{ items: SearchItem[]; total: number }>("GET", `/roots/${id}/errors${qs({ offset })}`),

  browse: (p: BrowseParams, signal?: AbortSignal) =>
    request<BrowseResult>("GET", `/browse${qs({ ...p })}`, undefined, signal),
  entry: (id: number) => request<EntryDetails>("GET", `/entries/${id}`),
  search: (p: SearchParams, signal?: AbortSignal) =>
    request<SearchResult>("GET", `/search${qs({ ...p })}`, undefined, signal),

  scans: () =>
    request<{
      roots: (ScanRuntime & {
        root_id: number;
        name: string;
        scan_status: string;
        scan_error: string | null;
      })[];
      history: ScanHistoryItem[];
    }>("GET", "/scans"),
  startScan: (root_id?: number | null, force = false, entry_id: number | null = null) =>
    request<{ results: Record<string, string> }>("POST", "/scans", {
      root_id: root_id ?? null,
      force,
      entry_id,
    }),
  cancelScan: (root_id: number) => request<{ cancelled: boolean }>("DELETE", `/scans/${root_id}`),

  settings: () => request<Settings>("GET", "/settings"),
  saveSettings: (patch: Partial<Omit<Settings, "deployment">>) =>
    request<Settings>("PUT", "/settings", patch),

  deleteEntries: (entry_ids: number[], recursive: boolean) =>
    request<{ deleted: number[]; errors: { id: number; name: string; code: string; message: string }[] }>(
      "POST",
      "/files/delete",
      { entry_ids, recursive, confirm: true },
    ),
  rename: (entry_id: number, new_name: string, overwrite = false) =>
    request<{ id: number }>("POST", "/files/rename", { entry_id, new_name, overwrite }),
  move: (entry_ids: number[], dest_id: number, overwrite = false) =>
    request<Job>("POST", "/files/move", { entry_ids, dest_id, overwrite }),
  copy: (entry_ids: number[], dest_id: number, overwrite = false, new_name?: string) =>
    request<Job>("POST", "/files/copy", { entry_ids, dest_id, overwrite, new_name: new_name || null }),
  mkdir: (parent_id: number, name: string) =>
    request<{ id: number | null }>("POST", "/directories", { parent_id, name }),
  downloadUrl: (entry_id: number) => `/api/v1/files/download${qs({ entry_id })}`,
  jobs: () => request<{ items: Job[] }>("GET", "/jobs"),
  cancelJob: (id: string) => request<{ cancelled: boolean }>("DELETE", `/jobs/${id}`),

  users: () => request<{ items: User[] }>("GET", "/auth/users"),
  createUser: (username: string, password: string) =>
    request<{ id: number }>("POST", "/auth/users", { username, password }),
  setPassword: (id: number, password: string) =>
    request<{ ok: boolean }>("PUT", `/auth/users/${id}/password`, { password }),
  deleteUser: (id: number) => request<{ ok: boolean }>("DELETE", `/auth/users/${id}`),
};
