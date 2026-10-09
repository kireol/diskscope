import type { Entry } from "../types/api";
import { Icon, type IconName } from "./Icon";

export function entryIcon(e: Pick<Entry, "type" | "error">): IconName {
  if (e.error) return "lock";
  switch (e.type) {
    case "dir":
      return "dir";
    case "link":
      return "link";
    case "other":
      return "other";
    default:
      return "file";
  }
}

export function excludedTitle(e: Entry): string {
  const base = "Excluded from scanning by an exclude pattern; its size is not counted";
  return e.linked_root ? `${base}. Indexed by root "${e.linked_root.name}" — open to go there.` : `${base}.`;
}

/** Whether opening the entry navigates somewhere (into a directory or to the root that covers it). */
export function isOpenable(e: Entry): boolean {
  if (e.excluded) return !!e.linked_root;
  return e.type === "dir" && !e.error;
}

export function entryTitle(e: Entry): string {
  if (e.excluded) return `${e.name} — ${excludedTitle(e)}`;
  if (e.error) return `${e.name} — ${e.error}`;
  if (e.type === "link") return `Symbolic link → ${e.link_target ?? "?"} (not followed)`;
  if (e.type === "other") return "Special file (device, socket or FIFO)";
  if (e.raw_name) return `${e.name} (name is not valid UTF-8)`;
  return e.name;
}

/** Name cell used by both UI modes. React escapes the text, so hostile filenames are inert. */
export function EntryName({ entry, showIcon = true }: { entry: Entry; showIcon?: boolean }) {
  const cls = [
    "entry-name",
    `t-${entry.type}`,
    entry.error ? "is-error" : "",
    entry.raw_name ? "is-raw" : "",
    entry.excluded ? "is-excluded" : "",
  ].join(" ");
  return (
    <span className={cls} title={entryTitle(entry)}>
      {showIcon && (
        <span className="entry-icon" aria-hidden="true">
          <Icon name={entryIcon(entry)} />
        </span>
      )}
      <span className="entry-label">
        {entry.name}
        {entry.type === "dir" ? "/" : ""}
      </span>
      {entry.type === "link" && entry.link_target !== null && (
        <span className="link-target"> → {entry.link_target}</span>
      )}
      {entry.excluded && (
        <span className="badge badge-excluded" title={excludedTitle(entry)}>
          {entry.linked_root ? `excluded · see ${entry.linked_root.name}` : "excluded"}
        </span>
      )}
      {entry.error && <span className="badge badge-error">{entry.error === "Permission denied" ? "Inaccessible" : entry.error}</span>}
      {!entry.error && entry.type === "dir" && entry.error_count > 0 && (
        <span className="badge badge-warn" title={`${entry.error_count} inaccessible entries inside`}>
          partial
        </span>
      )}
    </span>
  );
}
