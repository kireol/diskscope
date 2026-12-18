import { useEffect, useState } from "react";
import { ApiError, api } from "../../api/client";
import { actions, useApp } from "../../stores/appStore";
import type { BrowseResult, Entry } from "../../types/api";
import { Icon } from "../Icon";
import { validateName } from "./NameDialog";
import { Modal } from "./Modal";
import { CopyButton } from "../CopyButton";

interface Props {
  mode: "copy" | "move";
  entries: Entry[];
  sourceRootId: number;
  /** Directory the picker opens in (the one being browsed). */
  initialDirId?: number | null;
  onClose: () => void;
}

/** Copy/move with a destination-directory picker (writable roots only). */
export function TransferDialog({ mode, entries, sourceRootId, initialDirId = null, onClose }: Props) {
  const roots = useApp((s) => s.roots);
  const writable = roots.filter((r) => r.enabled && r.allow_writes && r.indexed);
  const [rootId, setRootId] = useState<number | null>(
    writable.some((r) => r.id === sourceRootId) ? sourceRootId : (writable[0]?.id ?? null),
  );
  const [dirId, setDirId] = useState<number | null>(rootId === sourceRootId ? initialDirId : null);
  const [listing, setListing] = useState<BrowseResult | null>(null);
  const [newName, setNewName] = useState(entries.length === 1 ? (entries[0]?.name ?? "") : "");
  const [conflict, setConflict] = useState<string | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (rootId === null) return;
    const ctl = new AbortController();
    api
      .browse({ root_id: rootId, dir_id: dirId, sort: "name", order: "asc", only_dirs: true, limit: 1000 }, ctl.signal)
      .then(setListing)
      .catch(actions.error);
    return () => ctl.abort();
  }, [rootId, dirId]);

  const dest = listing?.dir ?? null;
  const renaming = mode === "copy" && entries.length === 1 && newName !== entries[0]?.name;
  const nameError = mode === "copy" && entries.length === 1 ? validateName(newName) : null;

  const submit = async () => {
    if (!dest) return;
    setBusy(true);
    try {
      const ids = entries.map((e) => e.id);
      const job =
        mode === "copy"
          ? await api.copy(ids, dest.id, overwrite, renaming ? newName : undefined)
          : await api.move(ids, dest.id, overwrite);
      actions.upsertJob(job);
      actions.toast(`${mode === "copy" ? "Copy" : "Move"} started`);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "exists") {
        setConflict(String(err.details.name ?? ""));
      } else {
        actions.error(err);
      }
    } finally {
      setBusy(false);
    }
  };

  const title = `${mode === "copy" ? "Copy" : "Move"} ${entries.length === 1 ? `“${entries[0]?.name}”` : `${entries.length} items`}`;
  const destPath = listing ? listing.path : "…";
  const rootName = writable.find((r) => r.id === rootId)?.name ?? "";

  return (
    <Modal
      title={title}
      onClose={onClose}
      wide
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !dest || !!nameError || (conflict !== null && !overwrite)}
            onClick={() => void submit()}
          >
            {mode === "copy" ? "Copy here" : "Move here"}
          </button>
        </>
      }
    >
      {writable.length === 0 ? (
        <p className="text-warn">No writable roots. Enable file operations for a root in Settings.</p>
      ) : (
        <div className="form-stack">
          <label>
            Destination root
            <select
              value={rootId ?? ""}
              onChange={(e) => {
                setRootId(Number(e.target.value));
                setDirId(null);
                setConflict(null);
              }}
            >
              {writable.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>
          <div className="picker">
            <div className="picker-path">
              <strong>{rootName}</strong> {destPath} {listing && <CopyButton text={listing.path} />}
            </div>
            <ul className="picker-list" role="listbox" aria-label="Destination folders">
              {listing?.dir?.parent_id !== null && listing?.dir && (
                <li>
                  <button type="button" className="linklike" onClick={() => setDirId(listing.dir?.parent_id ?? null)}>
                    ..
                  </button>
                </li>
              )}
              {listing?.items.map((d) => (
                <li key={d.id}>
                  <button
                    type="button"
                    className="linklike"
                    disabled={entries.some((e) => e.id === d.id)}
                    onClick={() => {
                      setDirId(d.id);
                      setConflict(null);
                    }}
                  >
                    <Icon name="dir" /> {d.name}/
                  </button>
                </li>
              ))}
              {listing && listing.items.length === 0 && <li className="muted">No subfolders</li>}
            </ul>
          </div>
          {mode === "copy" && entries.length === 1 && (
            <label>
              Name of the copy
              <input type="text" value={newName} onChange={(e) => setNewName(e.target.value)} spellCheck={false} />
            </label>
          )}
          {nameError && <p className="text-error">{nameError}</p>}
          {conflict !== null && (
            <label className="check check-danger">
              <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
              “{conflict}” already exists in the destination. Replace existing files? (Folders are never replaced.)
            </label>
          )}
        </div>
      )}
    </Modal>
  );
}
