export type EntryType = "file" | "dir" | "link" | "other";

export interface Entry {
  id: number;
  parent_id: number | null;
  name: string;
  type: EntryType;
  ext: string;
  size: number;
  total_size: number;
  file_count: number;
  dir_count: number;
  child_count: number;
  error_count: number;
  mtime: number | null;
  link_target: string | null;
  error: string | null;
  pending: boolean;
  raw_name: boolean;
  /** Matched by an exclude pattern: listed but never scanned, so it has no size. */
  excluded: boolean;
  /** For excluded entries: the root that indexes this path (or one below it), if any. */
  linked_root?: { id: number; name: string };
}

export interface Crumb {
  id: number;
  name: string;
}

export interface BrowseResult {
  root_id: number;
  writable: boolean;
  dir: Entry | null;
  path: string;
  breadcrumbs: Crumb[];
  items: Entry[];
  total: number;
  start_index: number;
  next_cursor: string | null;
  prev_cursor: string | null;
}

export interface EntryDetails extends Entry {
  root_id: number;
  path: string;
  breadcrumbs: Crumb[];
  writable: boolean;
  mode: number | null;
  inode: number | null;
}

export interface SearchItem extends Entry {
  root_id: number;
  root_name: string;
  path: string;
  dir_path: string;
}

export interface SearchResult {
  items: SearchItem[];
  total: number;
  total_capped: boolean;
  took_ms: number;
  case_sensitive: boolean;
}

export interface ScanProgress {
  root_id: number;
  started_at: number;
  elapsed: number;
  files: number;
  dirs: number;
  links: number;
  others: number;
  errors: number;
  bytes: number;
  changes: number;
  current_path: string;
  estimated_total: number | null;
  percent: number | null;
}

export type ScanState = "idle" | "queued" | "scanning";

export interface ScanRuntime {
  state: ScanState;
  trigger: string | null;
  progress: ScanProgress | null;
  /** Set when only this folder's subtree is being rescanned. */
  entry_id?: number | null;
}

export interface DiskUsage {
  total: number;
  used: number;
  free: number;
  mounted: boolean;
}

export type ScanStatus =
  "never" | "queued" | "scanning" | "complete" | "partial" | "error" | "cancelled" | "interrupted";

/** The process that runs scans (the web server itself, or a separate scanner service). */
export interface ScannerInfo {
  online: boolean;
  scheduling: boolean;
  last_seen: number | null;
  pid: number | null;
  host: string | null;
}

export interface Root {
  id: number;
  name: string;
  path: string;
  enabled: boolean;
  allow_writes: boolean;
  scan_status: ScanStatus;
  scan_error: string | null;
  last_scan_started: number | null;
  last_scan_completed: number | null;
  /** When the next automatic scan is due (epoch seconds); null when automatic scans are off. */
  next_scan_at: number | null;
  top_id: number | null;
  total_size: number;
  file_count: number;
  dir_count: number;
  error_count: number;
  indexed: boolean;
  scan: ScanRuntime;
  usage: DiskUsage | null;
}

export interface ScanHistoryItem {
  id: number;
  root_id: number;
  root_name: string;
  trigger: string;
  started_at: number;
  finished_at: number | null;
  status: string;
  files: number;
  dirs: number;
  errors: number;
  bytes: number;
  changes: number;
  message: string | null;
}

export type UiMode = "ncdu" | "modern";
export type PageSize = 100 | 250 | 500 | 1000;

export interface Settings {
  auto_scan_enabled: boolean;
  scan_interval_seconds: number;
  scan_threads: number;
  exclude_patterns: string[];
  case_sensitive_search: boolean;
  ui_mode: UiMode;
  page_size: PageSize;
  dirs_first: boolean;
  downloads_enabled: boolean;
  deployment: {
    auth_enabled: boolean;
    allowed_root_prefixes: string[];
    data_dir: string;
  };
}

export interface Info {
  name: string;
  version: string;
  auth: {
    enabled: boolean;
    provider: string;
    supports_login: boolean;
    user: { username: string; anonymous: boolean } | null;
  };
}

export interface RootStats {
  root_id: number;
  total_size: number;
  file_count: number;
  dir_count: number;
  error_count: number;
  usage: DiskUsage | null;
  extensions: { ext: string; files: number; size: number }[];
  largest_files: SearchItem[];
}

export interface Job {
  id: string;
  kind: "copy" | "move";
  description: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  created_at: number;
  finished_at: number | null;
  bytes_total: number;
  bytes_done: number;
  items_total: number;
  items_done: number;
  current: string;
  error: string | null;
  result: Record<string, unknown>;
}

export interface User {
  id: number;
  username: string;
  created_at: number;
  last_login: number | null;
}

export type SortKey = "name" | "size" | "files" | "items" | "mtime" | "type";
export type SortOrder = "asc" | "desc";
