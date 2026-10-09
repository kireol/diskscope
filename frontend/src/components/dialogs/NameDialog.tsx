import { useState, type FormEvent } from "react";
import { ApiError } from "../../api/client";
import { actions } from "../../stores/appStore";
import { Modal } from "./Modal";

interface Props {
  title: string;
  label: string;
  initial: string;
  submitLabel: string;
  /** Called with the name and whether overwriting was confirmed. */
  onSubmit: (name: string, overwrite: boolean) => Promise<void>;
  onClose: () => void;
  allowOverwrite?: boolean;
}

export function validateName(name: string): string | null {
  if (!name.trim()) return "Name is required";
  if (name === "." || name === "..") return "That name is reserved";
  if (name.includes("/")) return "Name must not contain '/'";
  if (new TextEncoder().encode(name).length > 255) return "Name is too long";
  return null;
}

/** Single-name prompt used for rename and new folder. */
export function NameDialog({ title, label, initial, submitLabel, onSubmit, onClose, allowOverwrite }: Props) {
  const [name, setName] = useState(initial);
  const [conflict, setConflict] = useState(false);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const error = validateName(name);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (error) return;
    setBusy(true);
    try {
      await onSubmit(name, overwrite);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.code === "exists" && allowOverwrite) {
        setConflict(true);
      } else {
        actions.error(err);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={title} onClose={onClose}>
      <form onSubmit={(e) => void submit(e)} className="form-stack">
        <label>
          {label}
          <input
            type="text"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setConflict(false);
              setOverwrite(false);
            }}
            onFocus={(e) => {
              const dot = e.target.value.lastIndexOf(".");
              e.target.setSelectionRange(0, dot > 0 ? dot : e.target.value.length);
            }}
            autoComplete="off"
            spellCheck={false}
          />
        </label>
        {name && error && <p className="text-error">{error}</p>}
        {conflict && (
          <label className="check check-danger">
            <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
            “{name}” already exists. Replace it?
          </label>
        )}
        <div className="modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy || !!error || (conflict && !overwrite)}>
            {submitLabel}
          </button>
        </div>
      </form>
    </Modal>
  );
}
