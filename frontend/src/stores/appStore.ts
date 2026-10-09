import { useSyncExternalStore } from "react";
import { ApiError, api } from "../api/client";
import type { Info, Job, Root, ScannerInfo, ScanProgress, Settings, SortKey, SortOrder } from "../types/api";

export interface Toast {
  id: number;
  kind: "info" | "success" | "error";
  message: string;
}

export interface AppState {
  info: Info | null;
  settings: Settings | null;
  roots: Root[];
  rootsLoaded: boolean;
  /** Status of the scanner process; null until roots are loaded. */
  scanner: ScannerInfo | null;
  jobs: Job[];
  toasts: Toast[];
  sort: SortKey;
  order: SortOrder;
  /** Incremented per root whenever cached data may have changed. */
  dataVersion: Record<number, number>;
  connected: boolean;
  needsLogin: boolean;
}

const SORT_KEY = "diskscope.sort";

function loadSort(): { sort: SortKey; order: SortOrder } {
  try {
    const raw = window.localStorage.getItem(SORT_KEY);
    if (raw) {
      const v = JSON.parse(raw) as { sort?: SortKey; order?: SortOrder };
      if (v.sort && v.order) return { sort: v.sort, order: v.order };
    }
  } catch {
    /* storage unavailable */
  }
  return { sort: "size", order: "desc" };
}

function initialState(): AppState {
  return {
    info: null,
    settings: null,
    roots: [],
    rootsLoaded: false,
    scanner: null,
    jobs: [],
    toasts: [],
    ...loadSort(),
    dataVersion: {},
    connected: false,
    needsLogin: false,
  };
}

let state: AppState = initialState();
const listeners = new Set<() => void>();

function set(patch: Partial<AppState> | ((s: AppState) => Partial<AppState>)): void {
  const next = typeof patch === "function" ? patch(state) : patch;
  state = { ...state, ...next };
  listeners.forEach((l) => l());
}

export function getState(): AppState {
  return state;
}

export function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useApp<T>(selector: (s: AppState) => T): T {
  return useSyncExternalStore(subscribe, () => selector(state));
}

/** Test helper. */
export function resetStore(): void {
  state = initialState();
  listeners.forEach((l) => l());
}

let toastSeq = 0;

export const actions = {
  toast(message: string, kind: Toast["kind"] = "info"): void {
    const id = ++toastSeq;
    set((s) => ({ toasts: [...s.toasts.slice(-4), { id, kind, message }] }));
    window.setTimeout(() => actions.dismissToast(id), kind === "error" ? 8000 : 4000);
  },
  dismissToast(id: number): void {
    set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
  },
  error(err: unknown): void {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (err instanceof ApiError && err.status === 401) return;
    actions.toast(err instanceof Error ? err.message : String(err), "error");
  },
  setInfo(info: Info): void {
    set({ info, needsLogin: info.auth.enabled && info.auth.user === null });
  },
  setNeedsLogin(needsLogin: boolean): void {
    set({ needsLogin });
  },
  async loadSettings(): Promise<void> {
    set({ settings: await api.settings() });
  },
  setSettings(settings: Settings): void {
    set({ settings });
  },
  async loadRoots(): Promise<void> {
    const { items, scanner } = await api.roots();
    set({ roots: items, rootsLoaded: true, scanner: scanner ?? null });
  },
  async loadJobs(): Promise<void> {
    const { items } = await api.jobs();
    set({ jobs: items });
  },
  setSort(sort: SortKey, order: SortOrder): void {
    set({ sort, order });
    try {
      window.localStorage.setItem(SORT_KEY, JSON.stringify({ sort, order }));
    } catch {
      /* ignore */
    }
  },
  bump(rootId: number | null): void {
    set((s) => {
      const dv = { ...s.dataVersion };
      if (rootId === null) {
        for (const r of s.roots) dv[r.id] = (dv[r.id] ?? 0) + 1;
      } else {
        dv[rootId] = (dv[rootId] ?? 0) + 1;
      }
      return { dataVersion: dv };
    });
  },
  patchRootScan(rootId: number, patch: Partial<Root["scan"]>): void {
    set((s) => ({
      roots: s.roots.map((r) => (r.id === rootId ? { ...r, scan: { ...r.scan, ...patch } } : r)),
    }));
  },
  setConnected(connected: boolean): void {
    if (state.connected !== connected) set({ connected });
  },
  upsertJob(job: Job): void {
    set((s) => {
      const others = s.jobs.filter((j) => j.id !== job.id);
      return { jobs: [job, ...others].slice(0, 50) };
    });
  },
};

/** Apply one Server-Sent Event to the store. */
export function handleServerEvent(type: string, data: unknown): void {
  const d = (data ?? {}) as Record<string, unknown>;
  const rootId = typeof d.root_id === "number" ? d.root_id : null;
  switch (type) {
    case "scan_queued":
      if (rootId !== null)
        actions.patchRootScan(rootId, {
          state: "queued",
          trigger: (d.trigger as string | undefined) ?? null,
        });
      break;
    case "scan_started":
      if (rootId !== null) {
        actions.patchRootScan(rootId, {
          state: "scanning",
          progress: null,
          trigger: (d.trigger as string | undefined) ?? null,
        });
      }
      break;
    case "scan_progress":
      if (rootId !== null)
        actions.patchRootScan(rootId, { state: "scanning", progress: data as ScanProgress });
      break;
    case "scan_finished": {
      if (rootId !== null) actions.patchRootScan(rootId, { state: "idle", progress: null });
      void actions.loadRoots().catch(() => undefined);
      actions.bump(rootId);
      const status = d.status as string | undefined;
      const root = state.roots.find((r) => r.id === rootId);
      if (status === "error" && root)
        actions.toast(`Scan of ${root.name} failed: ${String(d.message ?? "")}`, "error");
      break;
    }
    case "cache_changed":
      actions.bump(rootId);
      break;
    case "roots_changed":
      void actions.loadRoots().catch(() => undefined);
      break;
    case "settings_changed":
      void actions.loadSettings().catch(() => undefined);
      break;
    case "job": {
      const job = data as Job;
      const previous = state.jobs.find((j) => j.id === job.id);
      actions.upsertJob(job);
      if (previous && previous.status !== job.status) {
        if (job.status === "done") actions.toast(`${job.description}: done`, "success");
        if (job.status === "failed") actions.toast(`${job.description}: ${job.error ?? "failed"}`, "error");
      }
      break;
    }
    case "resync":
      void actions.loadRoots().catch(() => undefined);
      actions.bump(null);
      break;
    default:
      break;
  }
}
