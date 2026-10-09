const UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"];

/** Human-readable binary size, e.g. 1.82 TiB. */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return "--";
  if (bytes < 1024) return `${bytes} B`;
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${value.toFixed(digits)} ${UNITS[unit]}`;
}

const countFmt = new Intl.NumberFormat("en-US");

export function formatCount(n: number | null | undefined): string {
  if (n === null || n === undefined) return "--";
  return countFmt.format(n);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** ls-style date: "Sep 20 14:03" within ~6 months, otherwise "Sep 20 2025". */
export function formatDate(ms: number | null | undefined, now: number = Date.now()): string {
  if (!ms) return "--";
  const d = new Date(ms);
  const recent = Math.abs(now - ms) < 180 * 86400 * 1000;
  const day = `${MONTHS[d.getMonth()]} ${String(d.getDate()).padStart(2, " ")}`;
  if (recent) {
    return `${day} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  return `${day}  ${d.getFullYear()}`;
}

export function formatDateTime(seconds: number | null | undefined): string {
  if (!seconds) return "never";
  return new Date(seconds * 1000).toLocaleString();
}

export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m ${Math.round(seconds % 60)}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

export function formatAgo(seconds: number | null | undefined, now: number = Date.now() / 1000): string {
  if (!seconds) return "never";
  const diff = Math.max(0, now - seconds);
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return `${Math.floor(diff / 86400)} d ago`;
}

/** "in 35 min" style countdown to a future time (epoch seconds). */
export function formatIn(seconds: number | null | undefined, now: number = Date.now() / 1000): string {
  if (!seconds) return "--";
  const diff = seconds - now;
  if (diff < 60) return "any moment";
  if (diff < 3600) return `in ${Math.ceil(diff / 60)} min`;
  if (diff < 86400) {
    const h = Math.floor(diff / 3600);
    const m = Math.round((diff % 3600) / 60);
    return m ? `in ${h} h ${m} min` : `in ${h} h`;
  }
  return `in ${Math.round(diff / 86400)} d`;
}

export function percent(part: number, whole: number): number {
  if (!whole || whole <= 0) return 0;
  return Math.max(0, Math.min(100, (part / whole) * 100));
}

export function formatInterval(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400} day${seconds === 86400 ? "" : "s"}`;
  if (seconds % 3600 === 0) return `${seconds / 3600} hour${seconds === 3600 ? "" : "s"}`;
  return `${Math.round(seconds / 60)} minutes`;
}
