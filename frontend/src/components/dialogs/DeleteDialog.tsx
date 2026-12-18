import { useState } from "react";
import { api } from "../../api/client";
import { actions } from "../../stores/appStore";
import type { Entry } from "../../types/api";
import { formatBytes, formatCount } from "../../utils/format";
import { Modal } from "./Modal";
import { CopyButton } from "../CopyButton";

interface Props {
  entries: Entry[];
  dirPath: string;
  onClose: () => void;
  onDone: () => void;
}

/** Destructive action: shows exactly what will be removed and requires explicit confirmation. */
export function DeleteDialog({ entries, dirPath, onClose, onDone }: Props) {
  const dirs = entries.filter((e) => e.type === "dir");
  const nonEmptyDirs = dirs.filter((d) => d.child_count > 0);
  const totalFiles = entries.reduce((n, e) => n + e.file_count, 0);
  const totalSize = entries.reduce((n, e) => n + e.total_size, 0);
  const [confirmRecursive, setConfirmRecursive] = useState(false);
  const [busy, setBusy] = useState(false);
  const needsRecursive = nonEmptyDirs.length > 0;
  const base = dirPath === "/" ? "" : dirPath;

  const submit = async () => {
    setBusy(true);
    try {
      const res = await api.deleteEntries(
        entries.map((e) => e.id),
        needsRecursive && confirmRecursive,
      );
      if (res.errors.length) {
        res.errors.forEach((e) => actions.toast(`${e.name}: ${e.message}`, "error"));
      }
      if (res.deleted.length) actions.toast(`Deleted ${res.deleted.length} item(s)`, "success");
      onDone();
      onClose();
    } catch (err) {
      actions.error(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Delete permanently?"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose} data-autofocus>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={busy || (needsRecursive && !confirmRecursive)}
            onClick={() => void submit()}
          >
            {busy ? "Deleting…" : `Delete ${entries.length} item${entries.length === 1 ? "" : "s"}`}
          </button>
        </>
      }
    >
      <p>The following will be permanently removed from disk. This cannot be undone.</p>
      <ul className="path-list">
        {entries.slice(0, 20).map((e) => (
          <li key={e.id}>
            <code>
              {base}/{e.name}
              {e.type === "dir" ? "/" : ""}
            </code>
            <CopyButton text={`${base}/${e.name}`} />{" "}
            <span className="muted">
              {e.type === "dir"
                ? `${formatBytes(e.total_size)}, ${formatCount(e.file_count)} file${e.file_count === 1 ? "" : "s"}`
                : e.type === "link"
                  ? "symbolic link (target is not touched)"
                  : formatBytes(e.total_size)}
            </span>
          </li>
        ))}
        {entries.length > 20 && <li className="muted">…and {entries.length - 20} more</li>}
      </ul>
      <p>
        Total: <strong>{formatBytes(totalSize)}</strong> in <strong>{formatCount(totalFiles)}</strong> file{totalFiles === 1 ? "" : "s"}
      </p>
      {needsRecursive && (
        <label className="check check-danger">
          <input type="checkbox" checked={confirmRecursive} onChange={(e) => setConfirmRecursive(e.target.checked)} />
          Delete {nonEmptyDirs.length === 1 ? "this directory" : `these ${nonEmptyDirs.length} directories`} and{" "}
          <strong>everything inside</strong> ({formatCount(totalFiles)} file{totalFiles === 1 ? "" : "s"})
        </label>
      )}
    </Modal>
  );
}
